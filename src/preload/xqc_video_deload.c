#include "xqc_video_deload.h"

#include "config.h"
#include "xplayer_ctx.h"
#include "xplayer_log.h"
#include "xplayer_util.h"
#include "xqc_request_queue.h"
#include "xqc_video_ctx.h"
#include "xqc_video_switch_model.h"

#include <math.h>
#include <stdatomic.h>
#include <string.h>

#define XQC_DELOAD_EPS 1e-9
#define XQC_DELOAD_BMAX_S 10.0

typedef struct xqc_deload_video_s {
    int video_index;
    int next_chunk;
    double cached_end_s;
    double play_pos_s;
    double demand;
    int active;
} xqc_deload_video_t;

static void
deload_queue_clear(xqc_request_queue_t *q)
{
    if (!q) return;
    q->head = 0;
    q->tail = 0;
    q->size = 0;
}

static double
deload_chunk_duration_s(const xqc_player_ctx_t *player)
{
    double dur = player ? player->duration : 0.0;
    if (!(dur > XQC_DELOAD_EPS)) dur = XPLAYER_DURATION;
    if (!(dur > XQC_DELOAD_EPS)) dur = 1.0;
    return dur;
}

static double
deload_video_duration_s(const xqc_video_ctx_t *video, double chunk_dur)
{
    if (!video || video->chunk_count <= 0) return 0.0;
    return (double)video->chunk_count * chunk_dur;
}

static double
deload_survival(const xqc_video_ctx_t *video, double t, double video_duration_s)
{
    if (t <= 0.0) return 1.0;
    if (video_duration_s > XQC_DELOAD_EPS && t >= video_duration_s) {
        return 0.0;
    }
    if (!video || !video->switch_model) {
        return video_duration_s <= XQC_DELOAD_EPS || t < video_duration_s
                   ? 1.0 : 0.0;
    }

    return clamp01(1.0 - xqc_switch_model_cdf(video->switch_model, t));
}

static double
deload_cond_survival(const xqc_video_ctx_t *video,
                     double tau,
                     double t0,
                     double video_duration_s)
{
    if (tau <= t0 + XQC_DELOAD_EPS) return 1.0;

    double s0 = deload_survival(video, t0, video_duration_s);
    if (s0 <= XQC_DELOAD_EPS) return 0.0;

    return clamp01(deload_survival(video, tau, video_duration_s) / s0);
}

static int
deload_first_not_downloaded_chunk(const xqc_video_ctx_t *video)
{
    if (!video) return 0;

    int next = xqc_video_next_pending_chunk_index(video);
    if (next < 0) next = 0;

    for (int chunk = 0; chunk < next; ++chunk) {
        if (!xqc_chunk_state_is_downloaded(
                xqc_video_get_chunk_state(video, chunk)))
        {
            return chunk;
        }
    }

    return next;
}

static void
deload_fill_inflight_state(const xqc_video_ctx_t *video,
                           int chunk_index,
                           xqc_request_state_t *req)
{
    if (!video || !req) return;

    req->is_inflight = 0;
    req->request_size = 0;

    if (!xqc_chunk_state_is_inflight(
            xqc_video_get_chunk_state(video, chunk_index)))
    {
        return;
    }

    req->is_inflight = 1;
    if (video->bitrates) {
        req->rep_index = video->bitrates[chunk_index];
    }

    if (video->chunks && video->chunks[chunk_index]) {
        xqc_chunk_t *chunk = video->chunks[chunk_index];
        if (chunk->request_size > chunk->recv_size) {
            req->request_size = chunk->request_size - chunk->recv_size;
        }
    }
}

static int
deload_init_states(xqc_player_ctx_t *player,
                   xqc_deload_video_t *states,
                   int state_cap)
{
    if (!player || !states || state_cap <= 0) return 0;

    int curr = atomic_load_explicit(&player->curr_index, memory_order_acquire);
    if (curr < 0) curr = 0;
    int limit = xqc_player_download_video_count(player);
    if (curr >= limit) return 0;

    int end = curr + HORIZON;
    if (end > limit) end = limit;

    int n = 0;
    for (int video_index = curr;
         video_index < end && n < state_cap;
         ++video_index)
    {
        xqc_video_ctx_t *video = player->videos[video_index];
        if (!video) continue;

        xqc_video_state_t state =
            atomic_load_explicit(&video->state, memory_order_acquire);
        if (state == XQC_VIDEO_FINISH) continue;

        int next_chunk = deload_first_not_downloaded_chunk(video);
        if (next_chunk < 0) next_chunk = 0;
        if (next_chunk >= video->chunk_count) continue;

        xqc_deload_video_t *dv = &states[n++];
        memset(dv, 0, sizeof(*dv));
        dv->video_index = video_index;
        dv->next_chunk = next_chunk;
        dv->cached_end_s = video->video_ts;
        dv->play_pos_s = video_index == curr
                       ? fmax(video->wall_ts, 0.0) : 0.0;
        dv->active = 1;
    }

    return n;
}

static void
deload_update_demands(xqc_player_ctx_t *player,
                      xqc_deload_video_t *states,
                      int n)
{
    if (!player || !states || n <= 0) return;

    double chunk_dur = deload_chunk_duration_s(player);
    double prefix_satisfied = 1.0;
    int curr = atomic_load_explicit(&player->curr_index, memory_order_acquire);

    for (int i = 0; i < n; ++i) {
        xqc_deload_video_t *dv = &states[i];
        dv->demand = 0.0;
        if (!dv->active) continue;

        xqc_video_ctx_t *video = player->videos[dv->video_index];
        if (!video || dv->next_chunk >= video->chunk_count) {
            dv->active = 0;
            continue;
        }

        double video_dur = deload_video_duration_s(video, chunk_dur);
        double p_uncovered = dv->video_index == curr
            ? deload_cond_survival(
                  video, dv->cached_end_s, dv->play_pos_s, video_dur)
            : deload_survival(video, dv->cached_end_s, video_dur);

        dv->demand = prefix_satisfied * p_uncovered;
        prefix_satisfied *= clamp01(1.0 - p_uncovered);
    }
}

static double
deload_sum_demands(const xqc_deload_video_t *states, int n)
{
    if (!states || n <= 0) return 0.0;

    double sum = 0.0;
    for (int i = 0; i < n; ++i) {
        if (!states[i].active) continue;
        double demand = states[i].demand;
        if (isfinite(demand) && demand > 0.0) sum += demand;
    }
    return sum;
}

static void
deload_log_demands(const xqc_deload_video_t *states,
                   int n,
                   int selected,
                   double total_demand)
{
    if (!states || n <= 0) return;

    LOGI("DeLoad", "demand candidates n=%d selected_slot=%d sum=%.6f",
         n, selected, total_demand);
    for (int i = 0; i < n; ++i) {
        const xqc_deload_video_t *dv = &states[i];
        double buffer_s = dv->cached_end_s - dv->play_pos_s;
        if (!isfinite(buffer_s) || buffer_s < 0.0) buffer_s = 0.0;
        int eligible = dv->active && buffer_s < XQC_DELOAD_BMAX_S;

        LOGD("DeLoad",
             "demand video=%d chunk=%d demand=%.6f cached=%.3fs play=%.3fs buffer=%.3fs active=%d eligible=%d selected=%d",
             dv->video_index, dv->next_chunk, dv->demand,
             dv->cached_end_s, dv->play_pos_s, buffer_s,
             dv->active, eligible, i == selected);
    }
}

static int
deload_select_state(const xqc_deload_video_t *states, int n)
{
    int best = -1;
    double best_demand = 0.0;

    for (int i = 0; i < n; ++i) {
        const xqc_deload_video_t *dv = &states[i];
        if (!dv->active) continue;
        if (dv->cached_end_s - dv->play_pos_s >= XQC_DELOAD_BMAX_S) continue;

        if (dv->demand > best_demand + XQC_DELOAD_EPS) {
            best = i;
            best_demand = dv->demand;
            continue;
        }

        if (best >= 0 && fabs(dv->demand - best_demand) <= XQC_DELOAD_EPS) {
            const xqc_deload_video_t *current = &states[best];
            if (dv->video_index < current->video_index
                || (dv->video_index == current->video_index
                    && dv->next_chunk < current->next_chunk))
            {
                best = i;
            }
        }
    }

    return best;
}

static double
deload_chunk_play_prob(const xqc_player_ctx_t *player,
                       int video_index,
                       int chunk_index,
                       double chunk_dur)
{
    if (!player || video_index < 0 || video_index >= VIDEO_SIZE) return 1.0;
    if (chunk_index < 0) return 1.0;
    if (!(chunk_dur > XQC_DELOAD_EPS)) chunk_dur = 1.0;

    xqc_video_ctx_t *video = player->videos[video_index];
    if (!video) return 1.0;

    double chunk_start_s = (double)chunk_index * chunk_dur;
    double video_dur = deload_video_duration_s(video, chunk_dur);
    int curr = atomic_load_explicit(&player->curr_index, memory_order_acquire);

    if (video_index == curr) {
        double play_pos_s = video->wall_ts;
        if (!isfinite(play_pos_s) || play_pos_s < 0.0) play_pos_s = 0.0;
        return deload_cond_survival(
            video, chunk_start_s, play_pos_s, video_dur);
    }

    return deload_cond_survival(video, chunk_start_s, 0.0, video_dur);
}

int
xqc_deload_pick_video(xqc_player_ctx_t *player,
                      int *video_index,
                      int *chunk_index,
                      double *video_demand,
                      double *sum_demand)
{
    if (video_index) *video_index = -1;
    if (chunk_index) *chunk_index = -1;
    if (video_demand) *video_demand = 0.0;
    if (sum_demand) *sum_demand = 0.0;
    if (!player) return -1;

    xqc_deload_video_t states[HORIZON];
    int n = deload_init_states(player, states, HORIZON);
    if (n <= 0) return 0;

    deload_update_demands(player, states, n);
    double total_demand = deload_sum_demands(states, n);
    int selected = deload_select_state(states, n);
    deload_log_demands(states, n, selected, total_demand);
    if (selected < 0) {
        if (sum_demand) *sum_demand = total_demand;
        return 0;
    }

    xqc_deload_video_t *dv = &states[selected];
    if (video_index) *video_index = dv->video_index;
    if (chunk_index) *chunk_index = dv->next_chunk;
    if (video_demand) *video_demand = dv->demand;
    if (sum_demand) *sum_demand = total_demand;
    return 1;
}

static int
deload_build_selected_video_queue(xqc_player_ctx_t *player,
                                  int video_index,
                                  int start_chunk)
{
    if (!player || video_index < 0 || video_index >= VIDEO_SIZE) return -1;

    xqc_request_queue_t *queue = &player->request_queue;
    if (!queue->data || queue->capacity == 0) return -1;

    xqc_video_ctx_t *video = player->videos[video_index];
    if (!video || start_chunk < 0 || start_chunk >= video->chunk_count) {
        return 0;
    }

    deload_queue_clear(queue);
    double chunk_dur = deload_chunk_duration_s(player);
    for (int chunk_index = start_chunk;
         chunk_index < video->chunk_count
         && queue->size < queue->capacity
         && queue->size < (size_t)HORIZON;
         ++chunk_index)
    {
        if (xqc_chunk_state_is_downloaded(
                xqc_video_get_chunk_state(video, chunk_index)))
        {
            continue;
        }

        xqc_request_state_t request;
        memset(&request, 0, sizeof(request));
        request.video_index = video_index;
        request.chunk_index = chunk_index;
        request.rep_index = -1;
        request.duration = chunk_dur;
        request.play_prob = deload_chunk_play_prob(
            player, video_index, chunk_index, chunk_dur);
        deload_fill_inflight_state(video, chunk_index, &request);

        if (xqc_request_queue_enqueue(queue, &request) != 0) break;
    }

    LOGI("DeLoad",
         "single_video_queue video=%d start_chunk=%d horizon=%d requests=%zu",
         video_index, start_chunk, HORIZON, queue->size);
    return (int)queue->size;
}

int
xqc_deload_rebuild_request_queue(xqc_player_ctx_t *player)
{
    if (!player) return -1;

    xqc_request_queue_t *queue = &player->request_queue;
    if (!queue->data || queue->capacity == 0) return -1;
    deload_queue_clear(queue);

    int video_index = -1;
    int chunk_index = -1;
    double demand = 0.0;
    double sum = 0.0;
    int picked = xqc_deload_pick_video(
        player, &video_index, &chunk_index, &demand, &sum);
    if (picked <= 0) return picked;

    int queued = deload_build_selected_video_queue(
        player, video_index, chunk_index);
    if (queued < 0) return queued;

    LOGD("DeLoad",
         "selected video=%d chunk=%d demand=%.6f sum=%.6f queued=%d",
         video_index, chunk_index, demand, sum, queued);
    return queued;
}

int
xqc_preload_select_deload(xqc_player_ctx_t *player)
{
    if (!player) return -1;

    int n = xqc_deload_rebuild_request_queue(player);
    if (n < 0) return n;

    LOGD("DeLoad", "selected request size=%zu", player->request_queue.size);
    return n;
}
