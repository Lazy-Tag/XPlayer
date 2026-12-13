#include "xqc_abr_deload_mpc.h"

#include "config.h"
#include "xqc_abr_common.h"
#include "xqc_abr_util.h"
#include "xqc_request_queue.h"
#include "xqc_video_ctx.h"
#include "xplayer_ctx.h"
#include "xplayer_log.h"
#include "xplayer_util.h"

#include <float.h>
#include <math.h>
#include <string.h>

#define DELOAD_MPC_EPS 1e-9

typedef struct xqc_deload_mpc_state_s {
    double buffer_s;
    double stall_threshold_s;
    int last_rep_index;
} xqc_deload_mpc_state_t;

static const xqc_request_state_t *
deload_mpc_q_peek_nth(const xqc_request_queue_t *queue, int n)
{
    if (!queue || !queue->data || queue->capacity == 0) return NULL;
    if (n < 0 || (size_t)n >= queue->size) return NULL;
    size_t index = (queue->head + (size_t)n) % queue->capacity;
    return &queue->data[index];
}

static double
deload_mpc_chunk_duration_s(const xqc_player_ctx_t *player)
{
    double dur = player ? player->duration : 0.0;
    if (!(dur > DELOAD_MPC_EPS) || !isfinite(dur)) dur = XPLAYER_DURATION;
    if (!(dur > DELOAD_MPC_EPS) || !isfinite(dur)) dur = 1.0;
    return dur;
}

static int
deload_mpc_decision_count(const xqc_request_queue_t *queue, int sim_len)
{
    if (!queue || sim_len <= 0) return 0;

    int count = 0;
    for (int i = 0; i < sim_len; ++i) {
        const xqc_request_state_t *request =
            deload_mpc_q_peek_nth(queue, i);
        if (request && !request->is_inflight) count++;
    }
    return count;
}

static double
deload_mpc_rebuf_delta(xqc_deload_mpc_state_t *state, double threshold_s)
{
    if (!state) return 0.0;
    if (!isfinite(threshold_s) || threshold_s < 0.0) threshold_s = 0.0;

    double old_threshold = state->stall_threshold_s;
    if (!isfinite(old_threshold) || old_threshold < 0.0) old_threshold = 0.0;
    if (threshold_s <= old_threshold + 1e-12) return 0.0;

    double delta = threshold_s - old_threshold;
    if (!isfinite(delta) || delta < 0.0) delta = 0.0;
    state->stall_threshold_s = threshold_s;
    return delta;
}

static void
deload_mpc_apply_download(const xqc_request_state_t *request,
                          xqc_deload_mpc_state_t *state,
                          double duration_s,
                          double qoe_media_s,
                          double bitrate_mbps,
                          double remaining_mbit,
                          double bandwidth_mbps,
                          double *elapsed_s,
                          double *stall_delta_out,
                          double *startup_delta_out)
{
    if (!request || !state || !elapsed_s) return;
    if (!(duration_s > DELOAD_MPC_EPS)
        || !(qoe_media_s > DELOAD_MPC_EPS))
    {
        return;
    }
    if (qoe_media_s > duration_s) qoe_media_s = duration_s;
    if (!(bandwidth_mbps > DELOAD_MPC_EPS)) bandwidth_mbps = DELOAD_MPC_EPS;
    if (!(remaining_mbit > 0.0)) remaining_mbit = 0.0;

    double start_s = *elapsed_s;
    double download_s = remaining_mbit / bandwidth_mbps;
    if (!isfinite(download_s) || download_s < 0.0) download_s = 0.0;
    double end_s = start_s + download_s;

    double total_bits = bitrate_mbps * duration_s * 1000000.0;
    double remaining_bits = remaining_mbit * 1000000.0;
    if (!(total_bits > remaining_bits)) total_bits = remaining_bits;
    if (!(total_bits > DELOAD_MPC_EPS)) {
        *elapsed_s = end_s;
        return;
    }

    double playable_s = state->buffer_s;
    if (!isfinite(playable_s) || playable_s < 0.0) playable_s = 0.0;

    double done_bits = request->is_inflight
        ? total_bits - remaining_bits : 0.0;
    if (!isfinite(done_bits) || done_bits < 0.0) done_bits = 0.0;
    if (done_bits > total_bits) done_bits = total_bits;

    double visible_s = xqc_abr_chunk_visible_duration_s(
        done_bits, total_bits, duration_s);
    if (visible_s > duration_s) visible_s = duration_s;

    int startup_pending = request->chunk_index == 0
                          && !request->first_frame_ready
                          && visible_s <= DELOAD_MPC_EPS;
    if (startup_pending && remaining_bits > DELOAD_MPC_EPS) {
        double first_frame_bits = request->first_frame_request_size > 0
            ? done_bits + 8.0 * (double)request->first_frame_request_size
            : xqc_abr_first_frame_bits(total_bits, duration_s);
        if (first_frame_bits > total_bits) first_frame_bits = total_bits;

        if (first_frame_bits > done_bits + DELOAD_MPC_EPS) {
            double first_arrival_s = start_s
                + (first_frame_bits - done_bits)
                  / (bandwidth_mbps * 1000000.0);
            if (first_arrival_s > end_s) first_arrival_s = end_s;

            double startup_delta = deload_mpc_rebuf_delta(
                state, first_arrival_s - playable_s);
            if (stall_delta_out) *stall_delta_out += startup_delta;
            if (startup_delta_out) *startup_delta_out += startup_delta;
        }
    }

    double downloaded_media_s = visible_s;
    double simulated_end_s = start_s;
    while (downloaded_media_s < duration_s - DELOAD_MPC_EPS
           && downloaded_media_s < qoe_media_s - DELOAD_MPC_EPS)
    {
        double committed_buffer_s = 0.0;
        double committed_media_s = xqc_abr_mpc_next_buffer_checkpoint_s(
            downloaded_media_s, duration_s, &committed_buffer_s);
        if (!(committed_media_s > downloaded_media_s + DELOAD_MPC_EPS)) break;

        double committed_bits = committed_media_s >= duration_s - DELOAD_MPC_EPS
            ? total_bits : total_bits * committed_media_s / duration_s;
        if (committed_bits < done_bits) committed_bits = done_bits;

        double committed_at_s = start_s
            + (committed_bits - done_bits)
              / (bandwidth_mbps * 1000000.0);
        if (committed_media_s >= duration_s - DELOAD_MPC_EPS) {
            committed_at_s = end_s;
        }

        double stall_delta = deload_mpc_rebuf_delta(
            state, committed_at_s - playable_s);
        if (stall_delta_out) *stall_delta_out += stall_delta;

        playable_s += committed_buffer_s;
        downloaded_media_s = committed_media_s;
        simulated_end_s = committed_at_s;
    }

    state->buffer_s = playable_s;
    *elapsed_s = simulated_end_s;
}

static double
deload_mpc_eval_qoe(const int *sequence,
                    int decision_count,
                    const double *bitrates_kbps,
                    int rates_count,
                    int selected_video,
                    const xqc_deload_mpc_state_t *initial_state,
                    const xqc_request_queue_t *queue,
                    int sim_len,
                    double bandwidth_mbps,
                    double rebuf_penalty,
                    double smooth_penalty,
                    double chunk_duration_s)
{
    if (!bitrates_kbps || rates_count <= 0 || !initial_state) {
        return -DBL_MAX / 4.0;
    }
    if (!queue || !queue->data || sim_len <= 0) return -DBL_MAX / 4.0;
    if (!(bandwidth_mbps > DELOAD_MPC_EPS)) bandwidth_mbps = DELOAD_MPC_EPS;

    xqc_deload_mpc_state_t state = *initial_state;
    double elapsed_s = 0.0;
    double stall_s = 0.0;
    double startup_s = 0.0;
    double bitrate_reward = 0.0;
    double switch_penalty = 0.0;
    double evaluated_media_s = 0.0;
    int sequence_pos = 0;

    for (int i = 0; i < sim_len; ++i) {
        const xqc_request_state_t *request =
            deload_mpc_q_peek_nth(queue, i);
        if (!request) continue;
        if (request->video_index != selected_video) return -DBL_MAX / 4.0;

        double duration_s = request->duration > DELOAD_MPC_EPS
            ? request->duration : chunk_duration_s;
        double qoe_media_s = request->is_inflight
            ? duration_s
            : xqc_abr_mpc_qoe_media_duration_s(
                  evaluated_media_s, duration_s);
        if (!(qoe_media_s > DELOAD_MPC_EPS)) break;

        int rep_index;
        double size_mbit;
        if (request->is_inflight) {
            rep_index = xqc_abr_clamp_rep_index(
                request->rep_index, rates_count);
            size_mbit = (double)request->request_size * 8.0 / 1000000.0;
        } else {
            if (!sequence || sequence_pos >= decision_count) {
                return -DBL_MAX / 4.0;
            }
            rep_index = xqc_abr_clamp_rep_index(
                sequence[sequence_pos++], rates_count);
            size_mbit = bitrates_kbps[rep_index] / 1000.0 * duration_s;
        }

        double bitrate_mbps = bitrates_kbps[rep_index] / 1000.0;
        double stall_delta = 0.0;
        double startup_delta = 0.0;
        deload_mpc_apply_download(
            request, &state, duration_s, qoe_media_s,
            bitrate_mbps, size_mbit, bandwidth_mbps,
            &elapsed_s, &stall_delta, &startup_delta);

        double p = xqc_abr_mpc_request_play_prob(request);
        stall_s += p * stall_delta;
        startup_s += p * startup_delta;
        bitrate_reward += xqc_abr_bitrate_reward_mbps(
            bitrate_mbps, p * qoe_media_s);

        int previous_rep = state.last_rep_index;
        if (previous_rep >= 0 && previous_rep < rates_count) {
            double previous_mbps = bitrates_kbps[previous_rep] / 1000.0;
            switch_penalty += p * xqc_abr_switch_penalty_mbps(
                bitrate_mbps - previous_mbps);
        }
        state.last_rep_index = rep_index;
        if (!request->is_inflight) evaluated_media_s += qoe_media_s;
    }

    return bitrate_reward
           - rebuf_penalty * (stall_s + startup_s)
           - smooth_penalty * switch_penalty;
}

static void
deload_mpc_argmax_sequence(int sim_len,
                           int decision_count,
                           const double *bitrates_kbps,
                           int rates_count,
                           int selected_video,
                           const xqc_deload_mpc_state_t *initial_state,
                           const xqc_request_queue_t *queue,
                           double bandwidth_mbps,
                           double rebuf_penalty,
                           double smooth_penalty,
                           double chunk_duration_s,
                           int best_sequence_out[HORIZON],
                           double *best_qoe_out,
                           long long *sequence_count_out)
{
    memset(best_sequence_out, 0, sizeof(int) * HORIZON);
    if (decision_count <= 0) {
        if (best_qoe_out) *best_qoe_out = 0.0;
        if (sequence_count_out) *sequence_count_out = 0;
        return;
    }
    if (decision_count > HORIZON) decision_count = HORIZON;

    int sequence[HORIZON] = {0};
    int best_sequence[HORIZON] = {0};
    double best_qoe = -DBL_MAX;
    long long sequence_count = 0;
    int done = 0;

    while (!done) {
        sequence_count++;
        double qoe = deload_mpc_eval_qoe(
            sequence, decision_count, bitrates_kbps, rates_count,
            selected_video, initial_state, queue, sim_len,
            bandwidth_mbps, rebuf_penalty, smooth_penalty,
            chunk_duration_s);
        if (qoe > best_qoe) {
            best_qoe = qoe;
            memcpy(best_sequence, sequence,
                   sizeof(int) * (size_t)decision_count);
        }

        int pos = decision_count - 1;
        while (pos >= 0) {
            sequence[pos]++;
            if (sequence[pos] < rates_count) break;
            sequence[pos] = 0;
            pos--;
        }
        if (pos < 0) done = 1;
    }

    memcpy(best_sequence_out, best_sequence,
           sizeof(int) * (size_t)decision_count);
    if (best_qoe_out) *best_qoe_out = best_qoe;
    if (sequence_count_out) *sequence_count_out = sequence_count;
}

static void
deload_mpc_fill_queue(const xqc_player_ctx_t *player,
                      xqc_request_queue_t *queue,
                      const int best_sequence[HORIZON],
                      int sim_len,
                      const double *bitrates_kbps,
                      int rates_count,
                      double chunk_duration_s)
{
    if (!queue || !queue->data || !best_sequence || !bitrates_kbps) return;
    if (rates_count <= 0 || sim_len <= 0) return;
    if ((size_t)sim_len > queue->size) sim_len = (int)queue->size;

    int sequence_pos = 0;
    for (int i = 0; i < sim_len; ++i) {
        size_t index = (queue->head + (size_t)i) % queue->capacity;
        xqc_request_state_t *request = &queue->data[index];
        request->duration = chunk_duration_s;
        if (request->is_inflight) continue;

        int rep_index = xqc_abr_clamp_rep_index(
            best_sequence[sequence_pos++], rates_count);
        request->rep_index = rep_index;
        request->request_size = xqc_abr_estimate_chunk_bytes(
            bitrates_kbps[rep_index], chunk_duration_s);
        xqc_abr_prepare_request_first_frame(player, request);
    }
}

int
xqc_abr_select_deload_mpc(xqc_player_ctx_t *player)
{
    if (!player || !player->abr) return 0;

    xqc_abr_ctx_t *abr = player->abr;
    int rates_count = abr->bitrate_nums;
    if (rates_count <= 0) return 0;
    if (rates_count > MAX_BITRATES) rates_count = MAX_BITRATES;

    xqc_request_queue_t *queue = &player->request_queue;
    if (!queue->data || queue->capacity == 0 || queue->size == 0) {
        LOGD("DeLoadMPC", "empty request queue");
        return 0;
    }

    const xqc_request_state_t *head = deload_mpc_q_peek_nth(queue, 0);
    if (!head || head->video_index < 0 || head->video_index >= VIDEO_SIZE) {
        return 0;
    }
    int selected_video = head->video_index;
    xqc_video_ctx_t *video = player->videos[selected_video];
    if (!video) return 0;

    double chunk_duration_s = deload_mpc_chunk_duration_s(player);
    int sim_len = xqc_abr_mpc_queue_sim_len(
        queue, chunk_duration_s, HORIZON);
    if (sim_len <= 0) return 0;

    for (int i = 0; i < sim_len; ++i) {
        const xqc_request_state_t *request =
            deload_mpc_q_peek_nth(queue, i);
        if (!request || request->video_index != selected_video) {
            LOGE("DeLoadMPC",
                 "mixed-video queue: selected=%d slot=%d video=%d",
                 selected_video, i, request ? request->video_index : -1);
            return 0;
        }
    }

    xqc_abr_prepare_request_queue_first_frame(player, queue);

    double bandwidth_mbps = xqc_abr_bw_estimate(
        &abr->bw_estimator, MIN_BW_Mbps, 0, NULL, NULL);

    xqc_deload_mpc_state_t initial_state;
    memset(&initial_state, 0, sizeof(initial_state));
    initial_state.buffer_s = video->buffered_time;
    if (!isfinite(initial_state.buffer_s) || initial_state.buffer_s < 0.0) {
        initial_state.buffer_s = 0.0;
    }
    initial_state.last_rep_index = video->last_rep_index;

    int decision_count = deload_mpc_decision_count(queue, sim_len);
    int best_sequence[HORIZON];
    double best_qoe = 0.0;
    long long sequence_count = 0;
    double rebuf_penalty = xqc_abr_max_bitrate_mbps(
        abr->bitrates, rates_count, 1.0);
    xqc_usec_t start_ts = xqc_now();

    deload_mpc_argmax_sequence(
        sim_len, decision_count, abr->bitrates, rates_count,
        selected_video, &initial_state, queue, bandwidth_mbps,
        rebuf_penalty, SMOOTH_PEN, chunk_duration_s,
        best_sequence, &best_qoe, &sequence_count);
    deload_mpc_fill_queue(
        player, queue, best_sequence, sim_len,
        abr->bitrates, rates_count, chunk_duration_s);

    int choice = xqc_abr_clamp_rep_index(
        xqc_abr_request_queue_head_rep_index(queue), rates_count);
    LOGI("DeLoadMPC",
         "video=%d horizon=%d decisions=%d enum=%lld bw=%.3fMbps buffer=%.3fs rep=%d bitrate=%.3fMbps qoe=%.3f cost=%.3fms",
         selected_video, sim_len, decision_count, sequence_count,
         bandwidth_mbps, initial_state.buffer_s, choice,
         abr->bitrates[choice] / 1000.0, best_qoe,
         (double)(xqc_now() - start_ts) / 1000.0);

    return choice;
}
