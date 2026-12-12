#include "xqc_smdp_state.h"

#include "xplayer_ctx.h"
#include "xqc_abr_amphi.h"
#include "xqc_abr_common.h"
#include "xqc_abr_throughput.h"
#include "xqc_abr_util.h"
#include "xqc_mpd.h"
#include "xqc_mp4_frag.h"
#include "xqc_video_ctx.h"
#include "xqc_video_switch_model.h"
#include "xqc_smdp_abr.h"
#include "xqc_smdp_abr_cache.h"

/* ========================= accessors (adapt to your project) ========================= */

int
xqc_get_curr_video_index(const xqc_player_ctx_t *player)
{
    return atomic_load_explicit(&player->curr_index, memory_order_relaxed);
}

const xqc_switch_model_t*
xqc_get_switch_model(const xqc_player_ctx_t *player, int vidx)
{
    if (!player || vidx < 0 || vidx >= VIDEO_SIZE) return NULL;
    xqc_video_ctx_t *vc = player->videos[vidx];
    if (!vc) return NULL;
    return vc->smdp_switch_model ? vc->smdp_switch_model : vc->switch_model;
}

double
xqc_get_buffer_remain_s_raw(const xqc_player_ctx_t *player, int vidx)
{
    if (!player || vidx < 0 || vidx >= VIDEO_SIZE) return 0.0;
    xqc_video_ctx_t *vc = player->videos[vidx];
    if (!vc) return 0.0;
    double rem = vc->video_ts - vc->played_ts;
    return rem > 0.0 ? rem : 0.0;
}

double
xqc_get_buffer_remain_s(const xqc_player_ctx_t *player, int vidx)
{
    return xqc_get_buffer_remain_s_raw(player, vidx);
}

double
xqc_get_wall_ts_raw(const xqc_player_ctx_t *player, int vidx)
{
    if (!player || vidx < 0 || vidx >= VIDEO_SIZE) return 0.0;
    xqc_video_ctx_t *vc = player->videos[vidx];
    if (!vc) return 0.0;
    return (vc->wall_ts > 0.0 ? vc->wall_ts : 0.0);
}

double
xqc_get_played_ts_raw(const xqc_player_ctx_t *player, int vidx)
{
    if (!player || vidx < 0 || vidx >= VIDEO_SIZE) return 0.0;
    xqc_video_ctx_t *vc = player->videos[vidx];
    if (!vc) return 0.0;
    return (vc->played_ts > 0.0 ? vc->played_ts : 0.0);
}

int
xqc_get_last_rep_index(const xqc_player_ctx_t *player, int vidx)
{
    if (!player || vidx < 0 || vidx >= VIDEO_SIZE) return -1;
    xqc_video_ctx_t *vc = player->videos[vidx];
    if (!vc) return -1;
    return vc->last_rep_index;
}

double
xqc_get_inflight_remain_bits(const xqc_player_ctx_t *player, const xqc_video_ctx_t *vc)
{
    (void)player;
    if (!vc) return 0.0;
    int chunk_idx = xqc_video_get_inflight_chunk_index(vc);
    if (chunk_idx < 0) return 0.0;
    xqc_chunk_t* chunk = vc->chunks[chunk_idx];
    if (!chunk) return 0.0;
    if (chunk->request_size < chunk->recv_size) return 0.0;
    return 8.0 * (double)(chunk->request_size - chunk->recv_size);
}

double
xqc_get_inflight_total_bits(const xqc_player_ctx_t *player, const xqc_video_ctx_t *vc)
{
    (void)player;
    if (!vc) return 0.0;
    int chunk_idx = xqc_video_get_inflight_chunk_index(vc);
    if (chunk_idx < 0) return 0.0;
    xqc_chunk_t* chunk = vc->chunks[chunk_idx];
    if (!chunk) return 0.0;
    return 8.0 * (double)(chunk->request_size);
}

double
xqc_get_inflight_chunk_duration_s(const xqc_player_ctx_t *player, const xqc_video_ctx_t *vc)
{
    (void)vc;
    return player->duration;
}

double
xqc_get_inflight_chunk_bitrate_mbps(const xqc_player_ctx_t *player, const xqc_video_ctx_t *vc)
{
    if (!player || !vc) return 0.0;
    int chunk_idx = xqc_video_get_inflight_chunk_index(vc);
    if (chunk_idx < 0) return 0.0;
    double dur = xqc_get_inflight_chunk_duration_s(player, vc);
    if (dur <= 1e-9) dur = 1.0;
    xqc_chunk_t* chunk = vc->chunks[chunk_idx];
    if (!chunk) return 0.0;
    double size_bits = 8.0 * (double)(chunk->request_size);
    double bps = size_bits / dur;
    return bps * XQC_BPS_TO_Mbps;
}

static void
xqc_smdp_set_first_frame_model_from_values(xqc_inflight_t *a,
                                           double frame_rate)
{
    if (!a) return;

    a->frame_duration_s =
        xqc_abr_first_frame_duration_with_fps_s(a->duration_s, frame_rate);
    a->buffered_media_s = 0.0;
    a->first_frame_bits = 0.0;
    a->first_frame_duration_s = 0.0;
    a->first_frame_ready_prob = 0.0;
    a->first_frame_pending_bits = 0.0;

    if (!(a->duration_s > 1e-9) || !(a->total_bits > 0.0))
    {
        return;
    }

    if (a->chunk_index == 0) {
        a->first_frame_duration_s = a->frame_duration_s;
        a->first_frame_bits =
            xqc_abr_first_frame_bits_with_fps(
                a->total_bits, a->duration_s, frame_rate);
        if (a->first_frame_bits > a->total_bits) {
            a->first_frame_bits = a->total_bits;
        }
    }

    double done = a->total_bits - a->remain_bits;
    a->buffered_media_s = xqc_abr_chunk_visible_duration_s(
        done, a->total_bits, a->duration_s);
    if (a->chunk_index == 0 && a->first_frame_bits > XQC_EPS) {
        a->first_frame_pending_bits = xqc_pos(a->first_frame_bits - done);
        if (a->first_frame_pending_bits <= XQC_EPS) {
            a->first_frame_pending_bits = 0.0;
            a->first_frame_ready_prob = 1.0;
        }
    }
}

static void
xqc_smdp_set_first_frame_model_from_chunk(const xqc_player_ctx_t *player,
                                          const xqc_video_ctx_t *vc,
                                          xqc_inflight_t *a)
{
    if (!a) return;
    double frame_rate = xqc_abr_frame_rate_for_rep(
        player, a->rep_index);

    if (!player || !vc || a->chunk_index != 0) {
        xqc_smdp_set_first_frame_model_from_values(a, frame_rate);
        return;
    }
    if (!vc->chunks || a->chunk_index < 0
        || a->chunk_index >= vc->chunk_count)
    {
        xqc_smdp_set_first_frame_model_from_values(a, frame_rate);
        return;
    }

    xqc_chunk_t *chunk = vc->chunks[a->chunk_index];
    if (chunk && chunk->rep
        && chunk->rep->frame_rate > 1e-9
        && isfinite(chunk->rep->frame_rate))
    {
        frame_rate = chunk->rep->frame_rate;
    }
    xqc_smdp_set_first_frame_model_from_values(a, frame_rate);
    if (!chunk) return;

    if (chunk->chunk_info && chunk->chunk_info->frame_count > 0) {
        double ff_dur = chunk->chunk_info->frames[0].dur;
        if (ff_dur > 1e-9 && isfinite(ff_dur)) {
            a->first_frame_duration_s = ff_dur;
            a->frame_duration_s = ff_dur;
        }

        size_t first_end = chunk->chunk_info->first_frame_end;
        if (first_end > chunk->request_size) first_end = chunk->request_size;
        if (first_end > 0) {
            a->first_frame_bits = 8.0 * (double)first_end;
        }
    }

    if (a->first_frame_bits > a->total_bits) {
        a->first_frame_bits = a->total_bits;
    }

    double done = a->total_bits - a->remain_bits;
    a->buffered_media_s = xqc_abr_chunk_visible_duration_s(
        done, a->total_bits, a->duration_s);

    if (xqc_video_chunk_first_frame_ready(vc, a->chunk_index)
        && a->first_frame_duration_s > 1e-9
        && a->buffered_media_s < a->first_frame_duration_s)
    {
        a->buffered_media_s = a->first_frame_duration_s;
    }

    if (a->chunk_index == 0 && a->first_frame_bits > XQC_EPS) {
        a->first_frame_pending_bits = xqc_pos(a->first_frame_bits - done);
        if (xqc_video_chunk_first_frame_ready(vc, a->chunk_index)
            || a->first_frame_pending_bits <= XQC_EPS)
        {
            a->first_frame_pending_bits = 0.0;
            a->first_frame_ready_prob = 1.0;
        }
    }
}

double
xqc_smdp_first_frame_ready_probability(const xqc_inflight_t *a)
{
    if (!a || a->chunk_index != 0) return 0.0;
    double p = a->first_frame_ready_prob;
    if (!isfinite(p) || p < 0.0) p = 0.0;
    if (p > 1.0) p = 1.0;
    return p;
}

void
xqc_smdp_advance_first_frame(xqc_inflight_t *a, double progress_bits)
{
    if (!a || a->chunk_index != 0 || !(a->first_frame_bits > XQC_EPS)) {
        return;
    }

    double p_ready = xqc_smdp_first_frame_ready_probability(a);
    if (p_ready >= 1.0 - XQC_EPS) {
        a->first_frame_ready_prob = 1.0;
        a->first_frame_pending_bits = 0.0;
        return;
    }

    double pending = a->first_frame_pending_bits;
    if (!isfinite(pending) || pending <= XQC_EPS) {
        double done = a->total_bits - a->remain_bits;
        if (!isfinite(done) || done < 0.0) done = 0.0;
        pending = xqc_pos(a->first_frame_bits - done);
    }

    if (!isfinite(progress_bits) || progress_bits < 0.0) {
        progress_bits = 0.0;
    }
    pending = xqc_pos(pending - progress_bits);
    if (pending <= XQC_EPS) {
        a->first_frame_ready_prob = 1.0;
        a->first_frame_pending_bits = 0.0;
    } else {
        a->first_frame_ready_prob = p_ready;
        a->first_frame_pending_bits = pending;
    }
}

int
xqc_smdp_clamp_k(int k)
{
    if (k < XQC_SMDP_MIN_K) return XQC_SMDP_MIN_K;
    if (k > XQC_SMDP_MAX_K) return XQC_SMDP_MAX_K;
    return k;
}

#if XQC_SMDP_ENABLE_STEP_POSITION_BW_SAMPLE
static void
xqc_smdp_recompute_position_bw(xqc_smdp_position_bw_t *position_bw)
{
    if (!position_bw) return;

    int n = position_bw->len;
    if (n < 0) n = 0;
    if (n > XQC_ABR_TP_WIN_LEN) n = XQC_ABR_TP_WIN_LEN;
    position_bw->len = n;

    double weight_sum = 0.0;
    for (int w = 0; w < n; ++w) {
        double weight = position_bw->sample_duration_s[w];
        if (isfinite(weight) && weight > XQC_EPS) weight_sum += weight;
    }

    for (int pos = 0; pos < XQC_FIXED_K; ++pos) {
        double weighted_ratio = 0.0;
        for (int w = 0; w < n; ++w) {
            double weight = position_bw->sample_duration_s[w];
            double ratio = position_bw->ratio_hist[w][pos];
            if (!isfinite(weight) || weight <= XQC_EPS) continue;
            if (!isfinite(ratio) || ratio < 0.0) ratio = 0.0;
            if (ratio > 1.0) ratio = 1.0;
            weighted_ratio += weight * ratio;
        }

        double avg = weight_sum > XQC_EPS
                   ? weighted_ratio / weight_sum : 0.0;
        if (!isfinite(avg) || avg < 0.0) avg = 0.0;
        if (avg > 1.0) avg = 1.0;
        position_bw->ratio_avg[pos] = avg;
        position_bw->ratio_valid[pos] = avg > XQC_EPS;
    }
}

static void
xqc_smdp_init_position_bw_from_player(xqc_smdp_state_t *s,
                                      const xqc_player_ctx_t *player)
{
    if (!s || !player) return;

    int n = player->amphi_abr_pos_ratio_len;
    if (n < 0) n = 0;
    if (n > XQC_ABR_TP_WIN_LEN) n = XQC_ABR_TP_WIN_LEN;

    s->position_bw.len = n;
    for (int w = 0; w < n; ++w) {
        /* Live samples currently retain equal observation weight but not their
         * elapsed duration.  Preserve that history with unit weights; newly
         * simulated samples below use their actual branch duration. */
        s->position_bw.sample_duration_s[w] = 1.0;
        for (int pos = 0; pos < XQC_FIXED_K; ++pos) {
            double ratio = player->amphi_abr_pos_ratio_hist[w][pos];
            if (!isfinite(ratio) || ratio < 0.0) ratio = 0.0;
            if (ratio > 1.0) ratio = 1.0;
            s->position_bw.ratio_hist[w][pos] = ratio;
        }
    }
    xqc_smdp_recompute_position_bw(&s->position_bw);
}
#endif

void
xqc_smdp_record_position_bw_sample(
    xqc_smdp_state_t *s,
    const double B_slot_bps[XQC_FIXED_K],
    double B_total_bps,
    double step_duration_s)
{
#if XQC_SMDP_ENABLE_STEP_POSITION_BW_SAMPLE
    if (!s || !B_slot_bps) return;
    if (!isfinite(B_total_bps) || B_total_bps <= XQC_EPS) return;
    if (!isfinite(step_duration_s) || step_duration_s <= XQC_EPS) return;

    int k = xqc_smdp_clamp_k(s->k);
    int valid_count = 0;
    double allocated_bps = 0.0;
    for (int slot = 0; slot < k; ++slot) {
        if (!s->a[slot].valid) continue;
        valid_count++;
        double bw = B_slot_bps[slot];
        if (isfinite(bw) && bw > 0.0) allocated_bps += bw;
    }
    if (valid_count <= 0) return;

    double ratios[XQC_FIXED_K] = {0.0};
    for (int slot = 0; slot < k; ++slot) {
        const xqc_inflight_t *a = &s->a[slot];
        if (!a->valid) continue;

        int pos = a->video_index - s->curr_vidx;
        if (pos < 0 || pos >= XQC_FIXED_K) continue;

        double ratio = 0.0;
        if (allocated_bps > XQC_EPS) {
            double bw = B_slot_bps[slot];
            if (isfinite(bw) && bw > 0.0) ratio = bw / allocated_bps;
        } else {
            ratio = 1.0 / (double)valid_count;
        }
        ratios[pos] += ratio;
    }

    xqc_smdp_position_bw_t *position_bw = &s->position_bw;
    int idx = position_bw->len;
    if (idx < XQC_ABR_TP_WIN_LEN) {
        position_bw->len++;
    } else {
        memmove(position_bw->ratio_hist, position_bw->ratio_hist + 1,
                sizeof(position_bw->ratio_hist[0])
                    * (size_t)(XQC_ABR_TP_WIN_LEN - 1));
        memmove(position_bw->sample_duration_s,
                position_bw->sample_duration_s + 1,
                sizeof(position_bw->sample_duration_s[0])
                    * (size_t)(XQC_ABR_TP_WIN_LEN - 1));
        idx = XQC_ABR_TP_WIN_LEN - 1;
    }

    memcpy(position_bw->ratio_hist[idx], ratios, sizeof(ratios));
    position_bw->sample_duration_s[idx] = step_duration_s;
    xqc_smdp_recompute_position_bw(position_bw);
#else
    (void)s;
    (void)B_slot_bps;
    (void)B_total_bps;
    (void)step_duration_s;
#endif
}

int
xqc_smdp_position_bw_sample_count(const xqc_smdp_state_t *s)
{
#if XQC_SMDP_ENABLE_STEP_POSITION_BW_SAMPLE
    return s ? s->position_bw.len : 0;
#else
    (void)s;
    return 0;
#endif
}

double
xqc_smdp_position_ratio_for_video(const xqc_smdp_state_t *s,
                                  int video_index)
{
#if XQC_SMDP_ENABLE_STEP_POSITION_BW_SAMPLE
    if (!s || video_index < 0 || video_index >= VIDEO_SIZE) return 0.0;
    int pos = video_index - s->curr_vidx;
    if (pos < 0 || pos >= XQC_FIXED_K) return 0.0;
    if (!s->position_bw.ratio_valid[pos]) return 0.0;

    double ratio = s->position_bw.ratio_avg[pos];
    if (!isfinite(ratio) || ratio <= 0.0) return 0.0;
    return ratio > 1.0 ? 1.0 : ratio;
#else
    (void)s;
    (void)video_index;
    return 0.0;
#endif
}

/* ========================= delta helpers ========================= */

void
xqc_delta_init(xqc_smdp_delta_t *d)
{
    memset(d, 0, sizeof(*d));
    d->old_curr_vidx = -1;
}

static inline int
xqc_delta_has_vid(const xqc_smdp_delta_t *d, int vid)
{
    for (int i = 0; i < d->n_vid; ++i) if (d->vid[i] == vid) return 1;
    return 0;
}

void
xqc_delta_save_vid(xqc_smdp_delta_t *d, const xqc_smdp_state_t *s, int vid)
{
    if (!d || !s) return;
    if (vid < 0 || vid >= VIDEO_SIZE) return;
    if (d->n_vid >= (int)(sizeof(d->vid)/sizeof(d->vid[0]))) return;
    if (xqc_delta_has_vid(d, vid)) return;

    int k = d->n_vid++;
    d->vid[k] = vid;
    d->old_wall[k] = s->wall_ts[vid];
    d->old_played[k] = s->played_ts[vid];
    d->old_buf[k] = s->buffer_s[vid];
    d->old_last_rep[k] = s->last_rep_index[vid];
    d->old_layout_next[k] = s->layout_next_chunk[vid];
}

void
xqc_delta_save_slots(xqc_smdp_delta_t *d, const xqc_smdp_state_t *s)
{
    if (!d || !s) return;
    for (int i = 0; i < XQC_FIXED_K; ++i) {
        d->old_a[i] = s->a[i];
    }
#if XQC_SMDP_ENABLE_STEP_POSITION_BW_SAMPLE
    d->old_position_bw = s->position_bw;
    d->old_position_bw_saved = 1;
#endif
}

void
xqc_smdp_undo_delta(xqc_smdp_state_t *s, xqc_smdp_delta_t *d)
{
    if (!s || !d) return;

    s->curr_vidx = d->old_curr_vidx;

    for (int i = 0; i < d->n_vid; ++i) {
        int vid = d->vid[i];
        if (vid < 0 || vid >= VIDEO_SIZE) continue;
        s->wall_ts[vid] = d->old_wall[i];
        s->played_ts[vid] = d->old_played[i];
        s->buffer_s[vid] = d->old_buf[i];
        s->last_rep_index[vid] = d->old_last_rep[i];
        s->layout_next_chunk[vid] = d->old_layout_next[i];
    }

    for (int i = 0; i < XQC_FIXED_K; ++i) {
        s->a[i] = d->old_a[i];
    }

#if XQC_SMDP_ENABLE_STEP_POSITION_BW_SAMPLE
    if (d->old_position_bw_saved) {
        s->position_bw = d->old_position_bw;
    }
#endif

}

/* ========================= direct Amphi request expansion ========================= */

static inline int
xqc_is_video_transmitting_in_state_except_slot(const xqc_smdp_state_t *s, int vidx, int except_slot)
{
    int k = s ? xqc_smdp_clamp_k(s->k) : XQC_SMDP_DEFAULT_K;
    for (int i = 0; i < k; ++i) {
        if (i == except_slot) continue;
        if (s->a[i].valid && s->a[i].video_index == vidx) return 1;
    }
    return 0;
}

static void
xqc_smdp_clear_slot(xqc_inflight_t *a)
{
    if (!a) return;
    memset(a, 0, sizeof(*a));
    a->video_index = -1;
    a->chunk_index = -1;
    a->rep_index = -1;
}

static double
xqc_smdp_chunk_play_prob(const xqc_player_ctx_t *player,
                         const xqc_smdp_state_t *s,
                         int vid,
                         int chunk,
                         double chunk_dur)
{
    if (!player || !s || vid < 0 || vid >= VIDEO_SIZE) return 1.0;
    if (chunk < 0) return 1.0;
    if (!(chunk_dur > 1e-9)) chunk_dur = 1.0;

    const xqc_switch_model_t *model = xqc_get_switch_model(player, vid);
    if (!model) return 1.0;

    double chunk_start_s = (double)chunk * chunk_dur;
    if (chunk_start_s < 0.0) chunk_start_s = 0.0;

    double p = 1.0;
    if (vid == s->curr_vidx) {
        double ts = s->wall_ts[vid];
        if (!isfinite(ts) || ts < 0.0) ts = 0.0;
        p = chunk_start_s <= ts + 1e-12
            ? 1.0
            : xqc_switch_model_cond_survival(model, chunk_start_s, ts);
    } else {
        p = xqc_switch_model_cond_survival(model, chunk_start_s, 0.0);
    }

    if (!isfinite(p) || p < 0.0) p = 0.0;
    if (p > 1.0) p = 1.0;
    return p;
}

static int
xqc_smdp_request_allowed(const xqc_player_ctx_t *player,
                         const xqc_smdp_state_t *s,
                         int vid,
                         int chunk,
                         double chunk_dur)
{
    if (!player || !s) return 0;

    double play_prob =
        xqc_smdp_chunk_play_prob(player, s, vid, chunk, chunk_dur);
    /* Match preload admission independently of the optional idle threshold. */
    if (play_prob <= XQC_EPS) return 0;

#if XQC_SMDP_ENABLE_IDLE_PERIOD
    double min_prob = player->config.amphi_min_play_prob;
    if (!(min_prob > 0.0) || !isfinite(min_prob)) return 1;

    return play_prob + 1e-12 >= min_prob;
#else
    (void)vid;
    (void)chunk;
    (void)chunk_dur;
    return 1;
#endif
}

void
xqc_smdp_fill_slot_for_video_delta(const xqc_player_ctx_t *player,
                                   xqc_smdp_state_t *s,
                                   int slot,
                                   int vid,
                                   const double B_slot_bps[XQC_FIXED_K],
                                   double B_total_bps,
                                   xqc_smdp_delta_t *d)
{
    if (!player || !s) return;

    int k = xqc_smdp_clamp_k(s->k);
    if (slot < 0 || slot >= k) return;

    xqc_smdp_clear_slot(&s->a[slot]);

    if (vid < 0 || vid >= xqc_player_download_video_count(player)) return;
    if (vid < s->curr_vidx) return;
    if (xqc_is_video_transmitting_in_state_except_slot(s, vid, slot)) return;

    xqc_video_ctx_t *vc = player->videos[vid];
    if (!vc) return;

    int chunk = s->layout_next_chunk[vid];
    if (chunk < 0) chunk = 0;
    if (chunk >= vc->chunk_count) return;

    double dur = player->duration;
    if (dur <= 1e-9) dur = XPLAYER_DURATION;
    if (dur <= 1e-9) dur = 1.0;

    if (!xqc_smdp_request_allowed(player, s, vid, chunk, dur)) return;

    int rep = 0;
    if (player->config.abr_cli_override
        && player->config.abr_select == xqc_abr_select_throughput)
    {
        rep = xqc_abr_throughput_select_rep(player);
    } else if (!xqc_smdp_abr_cache_get(s, slot, vid, chunk, B_slot_bps,
                                       B_total_bps, &rep))
    {
        rep = xqc_abr_amphi_select_rep_smdp(
            player, s, slot, vid, chunk, B_slot_bps, B_total_bps);
        xqc_smdp_abr_cache_put(s, slot, vid, chunk, B_slot_bps,
                               B_total_bps, rep);
    }
    int n = xqc_abr_ladder_n(player);
    if (n <= 0) return;
    if (rep < 0) rep = 0;
    if (rep >= n) rep = n - 1;

    double mbps = xqc_abr_ladder_mbps_at(player, rep);
    double size_bits = mbps * XQC_Mbps_TO_BPS * dur;
    if (!(size_bits > 0.0) || !isfinite(size_bits)) return;

    xqc_inflight_t *a = &s->a[slot];
    a->valid = 1;
    a->video_index = vid;
    a->chunk_index = chunk;
    a->duration_s = dur;
    a->total_bits = size_bits;
    a->remain_bits = size_bits;
    a->rep_index = rep;
    a->bitrate_mbps = mbps;
    xqc_smdp_set_first_frame_model_from_values(
        a, xqc_abr_frame_rate_for_rep(player, rep));

    xqc_delta_save_vid(d, s, vid);
    s->layout_next_chunk[vid] = chunk + 1;
}

void
xqc_smdp_fill_idle_slots_delta(const xqc_player_ctx_t *player,
                               xqc_smdp_state_t *s,
                               const double B_slot_bps[XQC_FIXED_K],
                               double B_total_bps,
                               xqc_smdp_delta_t *d)
{
    if (!player || !s) return;

    int k = xqc_smdp_clamp_k(s->k);
    int limit = xqc_player_download_video_count(player);
    int curr = s->curr_vidx;
    if (curr < 0) curr = 0;

    int end = curr + k;
    if (end > limit) end = limit;

    for (int slot = 0; slot < k; ++slot) {
        if (s->a[slot].valid) continue;

        for (int vid = curr; vid < end; ++vid) {
            if (xqc_is_video_transmitting_in_state_except_slot(s, vid, slot)) {
                continue;
            }

            xqc_smdp_fill_slot_for_video_delta(player, s, slot, vid,
                                               B_slot_bps, B_total_bps,
                                               d);
            if (s->a[slot].valid) break;
        }
    }
}

/* ========================= init state from player ========================= */

void
xqc_smdp_state_init_from_player(xqc_smdp_state_t *s,
                                const xqc_player_ctx_t *player,
                                double B_total_bps)
{
    memset(s, 0, sizeof(*s));

    s->k = xqc_smdp_clamp_k(player ? player->config.smdp_k : XQC_SMDP_DEFAULT_K);
    s->curr_vidx = xqc_get_curr_video_index(player);

#if XQC_SMDP_ENABLE_STEP_POSITION_BW_SAMPLE
    xqc_smdp_init_position_bw_from_player(s, player);
#endif

    for (int i = 0; i < VIDEO_SIZE; ++i) {
        s->wall_ts[i]   = xqc_get_wall_ts_raw(player, i);
        s->played_ts[i] = xqc_get_played_ts_raw(player, i);
        s->buffer_s[i]  = xqc_get_buffer_remain_s(player, i);
        s->last_rep_index[i] = xqc_get_last_rep_index(player, i);
        s->layout_next_chunk[i] = 0;
        if (player->videos[i]) {
            s->layout_next_chunk[i] =
                xqc_video_next_pending_chunk_index(player->videos[i]);
        }
    }

    int m = 0;
    int limit = xqc_player_download_video_count(player);
    for (int i = 0; i < limit && m < s->k; ++i) {
        xqc_video_ctx_t *vc = player->videos[i];
        if (!vc) continue;

        xqc_video_state_t stv =
            atomic_load_explicit(&vc->state, memory_order_relaxed);
        if (stv == XQC_VIDEO_FINISH) continue;

        int chunk_idx = xqc_video_get_inflight_chunk_index(vc);
        if (chunk_idx < 0) continue;

        xqc_inflight_t *a = &s->a[m];
        a->valid = 1;
        a->video_index = i;
        a->chunk_index = chunk_idx;
        a->duration_s  = xqc_get_inflight_chunk_duration_s(player, vc);

        a->remain_bits = xqc_get_inflight_remain_bits(player, vc);
        a->total_bits  = xqc_get_inflight_total_bits(player, vc);

        if (a->total_bits < a->remain_bits) a->total_bits = a->remain_bits;

        double mbps = xqc_get_inflight_chunk_bitrate_mbps(player, vc);
        int rep = xqc_ladder_nearest_index(player, mbps);
        a->rep_index = rep;
        a->bitrate_mbps = xqc_abr_ladder_mbps_at(player, rep);
        xqc_smdp_set_first_frame_model_from_chunk(player, vc, a);
        m++;
    }

    (void)B_total_bps;
}
