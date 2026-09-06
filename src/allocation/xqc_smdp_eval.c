#include "xqc_smdp_eval.h"
#include "xqc_abr_util.h"
#include "xplayer_ctx.h"
#include "xqc_video_switch_model.h"

static double xqc_smdp_done_bits(const xqc_inflight_t *a);

static double
xqc_expected_watch_seconds_uncond(const xqc_switch_model_t *m,
                                  double start_s,
                                  double end_s)
{
    if (end_s <= start_s + 1e-12) return 0.0;
    if (!m) return end_s - start_s;

    if (start_s < 0.0) start_s = 0.0;
    if (end_s < start_s) end_s = start_s;

    double p_reach_start = 1.0;
    if (start_s > 1e-12) {
        p_reach_start = xqc_switch_model_cond_survival(m, start_s, 0.0);
    }
    p_reach_start = clamp(p_reach_start, 0.0, 1.0);

    double exp_s = p_reach_start
                 * xqc_switch_model_expect_interval(m, start_s, end_s);
    if (!isfinite(exp_s) || exp_s < 0.0) exp_s = 0.0;
    if (exp_s > end_s - start_s) exp_s = end_s - start_s;
    return exp_s;
}

static double
xqc_expected_download_segment_watch_seconds(const xqc_player_ctx_t *player,
                                            const xqc_smdp_state_t *s,
                                            int vid,
                                            double seg_start_s,
                                            double seg_end_s)
{
    if (!player || !s || vid < 0 || vid >= VIDEO_SIZE) {
        return xqc_pos(seg_end_s - seg_start_s);
    }
    if (seg_start_s < 0.0) seg_start_s = 0.0;
    if (seg_end_s <= seg_start_s + 1e-12) return 0.0;
    double orig_start_s = seg_start_s;
    double orig_end_s = seg_end_s;

    const xqc_switch_model_t *m = xqc_get_switch_model(player, vid);
    if (!m) return seg_end_s - seg_start_s;

    if (vid != s->curr_vidx) {
        return xqc_expected_watch_seconds_uncond(m, seg_start_s, seg_end_s);
    }

    double ts = s->wall_ts[vid];
    if (!isfinite(ts) || ts < 0.0) ts = 0.0;

    double consumed_s = 0.0;

    /* Under the current-video condition, media already behind the current
     * switch clock is treated as useful; the remaining suffix is probability
     * weighted by survival from the current wall timestamp. */
    if (seg_start_s < ts) {
        double safe_end = seg_end_s < ts ? seg_end_s : ts;
        if (safe_end > seg_start_s) {
            consumed_s += safe_end - seg_start_s;
            seg_start_s = safe_end;
        }
    }

    if (seg_end_s > seg_start_s + 1e-12) {
        double p_reach_start = 1.0;
        if (seg_start_s > ts + 1e-12) {
            p_reach_start =
                xqc_switch_model_cond_survival(m, seg_start_s, ts);
        }
        p_reach_start = clamp(p_reach_start, 0.0, 1.0);

        double exp_tail = p_reach_start
                        * xqc_switch_model_expect_interval(m, seg_start_s,
                                                           seg_end_s);
        if (isfinite(exp_tail) && exp_tail > 0.0) {
            consumed_s += exp_tail;
        }
    }

    double span = orig_end_s - orig_start_s;
    if (!isfinite(consumed_s) || consumed_s < 0.0) consumed_s = 0.0;
    if (consumed_s > span) consumed_s = span;
    return consumed_s;
}

int
xqc_is_new_task_in_slot(const xqc_inflight_t *before, const xqc_inflight_t *after)
{
    if (!after->valid) return 0;
    if (!before->valid) return 1;
    if (before->video_index != after->video_index) return 1;
    if (before->chunk_index != after->chunk_index) return 1;
    if (before->rep_index   != after->rep_index)   return 1;
    return 0;
}

static double
xqc_expected_positive_after(const xqc_sw_prefix_cache_t *swc,
                            double t_max,
                            double threshold)
{
    if (!(t_max > 0.0)) return 0.0;
    if (threshold < 0.0) threshold = 0.0;
    if (threshold >= t_max - 1e-12) return 0.0;

    double Psw_t = 0.0, A_t = 0.0, tmp = 0.0;
    xqc_sw_cache_query(swc, t_max, &Psw_t, &A_t, &tmp);

    double Psw_b = 0.0, A_b = 0.0;
    if (threshold > 1e-12) {
        xqc_sw_cache_query(swc, threshold, &Psw_b, &A_b, &tmp);
        Psw_b = clamp(Psw_b, 0.0, 1.0);
        if (A_b < 0.0) A_b = 0.0;
    }

    double Pgt = 1.0 - Psw_t;
    Pgt = clamp(Pgt, 0.0, 1.0);

    double e =
        (A_t - A_b)
      - threshold * (Psw_t - Psw_b)
      + (t_max - threshold) * Pgt;

    if (!isfinite(e) || e < 0.0) e = 0.0;
    return e;
}

static double
xqc_expected_min_u(const xqc_sw_prefix_cache_t *swc, double t_max)
{
    if (!(t_max > 0.0)) return 0.0;

    double Psw = 0.0, A = 0.0, tmp = 0.0;
    xqc_sw_cache_query(swc, t_max, &Psw, &A, &tmp);
    double e = A + t_max * (1.0 - clamp(Psw, 0.0, 1.0));
    if (!isfinite(e) || e < 0.0) e = 0.0;
    if (e > t_max) e = t_max;
    return e;
}

/* Integral of the remaining switch-time survival function from zero to u.
 * Unlike xqc_sw_cache_query(), this is intentionally not capped at the next
 * download event: media downloaded before that event may only be useful if
 * the viewer remains for longer than the event time. */
static double
xqc_remaining_switch_survival_integral(const xqc_sw_prefix_cache_t *swc,
                                       double u)
{
    if (!(u > 0.0) || !isfinite(u)) return 0.0;
    if (!swc || !swc->m) return u;

    double start = swc->ts;
    if (!isfinite(start) || start < 0.0) start = 0.0;

    double end = start + u;
    if (!isfinite(end) || end > swc->m->total_len_s) {
        end = swc->m->total_len_s;
    }
    if (end <= start) return 0.0;

    double value = xqc_switch_model_expect_interval(swc->m, start, end);
    if (!isfinite(value) || value < 0.0) value = 0.0;
    if (value > u) value = u;
    return value;
}

/* Exact expectation, under the configured switch model, of useful media
 * downloaded for one current-video task before the next SMDP event.
 *
 * At wall time u, a media slice is downloaded only if the current video has
 * survived to u.  It is useful only if the same viewing session also survives
 * until that slice's media timestamp.  Their joint condition is therefore
 * survival to the later of those two times.  Both times are affine while the
 * allocation is fixed, with at most one crossing, so the expectation reduces
 * to one or two exact survival-integral differences. */
static double
xqc_expected_current_task_useful_media_s(
    const xqc_smdp_state_t *s,
    const xqc_sw_prefix_cache_t *swc,
    const xqc_inflight_t *a,
    double bi,
    double t_finish)
{
    if (!s || !a || !a->valid || a->video_index != s->curr_vidx
        || !(bi > XQC_EPS) || !(t_finish > XQC_EPS)
        || !(a->duration_s > XQC_EPS) || !(a->total_bits > XQC_EPS))
    {
        return 0.0;
    }

    double media_bps = a->total_bits / a->duration_s;
    if (!isfinite(media_bps) || media_bps <= XQC_EPS) return 0.0;

    double media_rate = bi / media_bps;
    if (!isfinite(media_rate) || media_rate <= XQC_EPS) return 0.0;

    double time_cap = t_finish;
    if (a->remain_bits > XQC_EPS) {
        double task_finish = a->remain_bits / bi;
        if (isfinite(task_finish) && task_finish > 0.0
            && task_finish < time_cap)
        {
            time_cap = task_finish;
        }
    }
    if (!(time_cap > XQC_EPS)) return 0.0;

    double done_bits = xqc_smdp_done_bits(a);
    double chunk_start_s = (double)a->chunk_index * a->duration_s;
    if (!isfinite(chunk_start_s) || chunk_start_s < 0.0) {
        chunk_start_s = 0.0;
    }
    double media_start_s = chunk_start_s + done_bits / media_bps;

    double current_ts = 0.0;
    if (s->curr_vidx >= 0 && s->curr_vidx < VIDEO_SIZE) {
        current_ts = s->wall_ts[s->curr_vidx];
    }
    if (!isfinite(current_ts) || current_ts < 0.0) current_ts = 0.0;

    /* Relative viewing time for the slice downloaded at u is
     * media_offset + media_rate*u.  Compare it with download time u. */
    double media_offset = media_start_s - current_ts;
    double cuts[3] = {0.0, time_cap, 0.0};
    int cut_count = 2;
    if (fabs(1.0 - media_rate) > XQC_EPS) {
        double crossing = media_offset / (1.0 - media_rate);
        if (isfinite(crossing)
            && crossing > XQC_EPS
            && crossing < time_cap - XQC_EPS)
        {
            cuts[1] = crossing;
            cuts[2] = time_cap;
            cut_count = 3;
        }
    }

    double useful_media_s = 0.0;
    for (int i = 0; i + 1 < cut_count; ++i) {
        double lo = cuts[i];
        double hi = cuts[i + 1];
        double mid = 0.5 * (lo + hi);
        double media_need_mid = media_offset + media_rate * mid;

        if (media_need_mid > mid) {
            double need_lo = media_offset + media_rate * lo;
            double need_hi = media_offset + media_rate * hi;
            useful_media_s +=
                xqc_remaining_switch_survival_integral(swc, need_hi)
              - xqc_remaining_switch_survival_integral(swc, need_lo);
        } else {
            useful_media_s += media_rate
                * (xqc_remaining_switch_survival_integral(swc, hi)
                 - xqc_remaining_switch_survival_integral(swc, lo));
        }
    }

    double max_media_s = media_rate * time_cap;
    if (!isfinite(useful_media_s) || useful_media_s < 0.0) {
        useful_media_s = 0.0;
    }
    if (useful_media_s > max_media_s) useful_media_s = max_media_s;
    return useful_media_s;
}

static double
xqc_expected_min_u_given_switch_before(const xqc_sw_prefix_cache_t *swc,
                                       double t_max,
                                       double limit)
{
    if (!(t_max > 0.0) || !(limit > 0.0)) return 0.0;

    double Psw_t = 0.0, A_t = 0.0, u_bar = 0.0;
    xqc_sw_cache_query(swc, t_max, &Psw_t, &A_t, &u_bar);
    Psw_t = clamp(Psw_t, 0.0, 1.0);
    if (Psw_t <= 1e-12) return 0.0;

    if (limit >= t_max - 1e-12) {
        return u_bar;
    }

    double Psw_b = 0.0, A_b = 0.0, tmp = 0.0;
    xqc_sw_cache_query(swc, limit, &Psw_b, &A_b, &tmp);
    Psw_b = clamp(Psw_b, 0.0, 1.0);
    if (!isfinite(A_b) || A_b < 0.0) A_b = 0.0;

    double numer = A_b + limit * (Psw_t - Psw_b);
    double e = numer / Psw_t;
    if (!isfinite(e) || e < 0.0) e = 0.0;
    if (e > limit) e = limit;
    return e;
}

static double
xqc_smdp_done_bits(const xqc_inflight_t *a)
{
    if (!a || !(a->total_bits > 0.0)) return 0.0;
    double done = a->total_bits - a->remain_bits;
    if (!isfinite(done) || done < 0.0) done = 0.0;
    if (done > a->total_bits) done = a->total_bits;
    return done;
}

static double
xqc_smdp_chunk_visible_media_s(const xqc_inflight_t *a, double done_bits)
{
    if (!a || !(a->duration_s > 1e-9) || !(a->total_bits > XQC_EPS)) {
        return 0.0;
    }

    return xqc_abr_chunk_visible_duration_s(
        done_bits, a->total_bits, a->duration_s);
}

static double
xqc_smdp_current_stream_media_rate(const xqc_smdp_state_t *s,
                                   const double Bi[XQC_FIXED_K])
{
    if (!s || !Bi) return 0.0;

    int cv = s->curr_vidx;
    if (cv < 0 || cv >= VIDEO_SIZE) return 0.0;

    double rate = 0.0;
    int k = xqc_smdp_clamp_k(s->k);
    for (int i = 0; i < k; ++i) {
        const xqc_inflight_t *a = &s->a[i];
        if (!a->valid || a->video_index != cv) continue;

        double bi = Bi ? Bi[i] : 0.0;
        if (!(bi > XQC_EPS)) continue;

        double done_before = xqc_smdp_done_bits(a);
        double visible = xqc_smdp_chunk_visible_media_s(a, done_before);
        if (visible >= a->duration_s - XQC_EPS) continue;

        double media_bps = a->total_bits / a->duration_s;
        if (!isfinite(media_bps) || media_bps <= XQC_EPS) {
            media_bps = a->bitrate_mbps * XQC_Mbps_TO_BPS;
        }
        if (!isfinite(media_bps) || media_bps <= XQC_EPS) continue;

        rate += bi / media_bps;
    }

    if (!isfinite(rate) || rate < 0.0) rate = 0.0;
    return rate;
}

static double
xqc_smdp_current_first_frame_time_s(const xqc_smdp_state_t *s,
                                    const double Bi[XQC_FIXED_K],
                                    double *out_ready_prob)
{
    if (out_ready_prob) *out_ready_prob = 0.0;
    if (!s || !Bi) return DBL_MAX;

    int cv = s->curr_vidx;
    if (cv < 0 || cv >= VIDEO_SIZE) return DBL_MAX;

    int k = xqc_smdp_clamp_k(s->k);
    for (int i = 0; i < k; ++i) {
        const xqc_inflight_t *a = &s->a[i];
        if (!a->valid || a->video_index != cv || a->chunk_index != 0) continue;
        double p_ready = xqc_smdp_first_frame_ready_probability(a);
        if (out_ready_prob) *out_ready_prob = p_ready;
        if (p_ready >= 1.0 - XQC_EPS) return 0.0;
        if (!(a->first_frame_bits > XQC_EPS)) {
            if (s->played_ts[cv] > XQC_EPS || s->buffer_s[cv] > XQC_EPS
                || a->buffered_media_s > XQC_EPS)
            {
                if (out_ready_prob) *out_ready_prob = 1.0;
                return 0.0;
            }
            return DBL_MAX;
        }

        double need = a->first_frame_pending_bits;
        if (!isfinite(need) || need <= XQC_EPS) {
            double done = xqc_smdp_done_bits(a);
            need = a->first_frame_bits - done;
        }
        if (!isfinite(need) || need <= XQC_EPS) return 0.0;

        double bi = Bi[i];
        if (!isfinite(bi) || bi <= XQC_EPS) return DBL_MAX;
        return need / bi;
    }

    if (out_ready_prob
        && (s->played_ts[cv] > XQC_EPS || s->buffer_s[cv] > XQC_EPS))
    {
        *out_ready_prob = 1.0;
    }
    return DBL_MAX;
}

static double
xqc_smdp_expected_stall_streaming(
    const xqc_sw_prefix_cache_t *swc,
    double t_fin,
    double initial_buffer_s,
    double stream_media_rate)
{
    if (!(t_fin > XQC_EPS)) return 0.0;
    if (!isfinite(initial_buffer_s) || initial_buffer_s < 0.0) {
        initial_buffer_s = 0.0;
    }
    if (!isfinite(stream_media_rate) || stream_media_rate < 0.0) {
        stream_media_rate = 0.0;
    }

    double deficit_rate = 1.0 - stream_media_rate;
    if (deficit_rate <= XQC_EPS) return 0.0;

    double threshold = initial_buffer_s / deficit_rate;
    double estall = deficit_rate
                  * xqc_expected_positive_after(swc, t_fin, threshold);
    if (!isfinite(estall) || estall < 0.0) estall = 0.0;
    return estall;
}

/* Admission reward: ONLY bitrate switch loss (smooth penalty), no positive util */
double
xqc_qoe_admission_switch_loss_from_before(const xqc_player_ctx_t *player,
                                         const xqc_smdp_state_t *s_after,
                                         const xqc_inflight_t before_a[XQC_FIXED_K])
{
    if (!player || !s_after || !before_a) return 0.0;

    int n = xqc_abr_ladder_n(player);

    double sum = 0.0;
    int k = xqc_smdp_clamp_k(s_after->k);
    for (int slot = 0; slot < k; ++slot) {
        const xqc_inflight_t *b = &before_a[slot];
        const xqc_inflight_t *a = &s_after->a[slot];

        if (!xqc_is_new_task_in_slot(b, a)) continue;

        int vid = a->video_index;
        int rep = a->rep_index;
        if (rep < 0) rep = 0;
        if (rep >= n) rep = n - 1;

        double util = xqc_abr_util_at(player, rep);

        double sw_pen = 0.0;
        if (vid >= 0 && vid < VIDEO_SIZE) {
            int last = s_after->last_rep_index[vid];
            if (last >= 0 && last < n) {
                double du = util - xqc_abr_util_at(player, last);
                sw_pen = XQC_QOE_SWITCH_PEN
                       * xqc_abr_switch_penalty_mbps(du);
            }
        }

        /* scale by probability of being seen */
        double p_seen = xqc_prob_chunk_seen_cached(player, s_after,
                                                   vid, a->chunk_index, a->duration_s);

        /* Only loss: subtract it */
        sum -= p_seen * sw_pen;
    }

    return sum;
}

void
xqc_eval_one_step_strict_cached(const xqc_player_ctx_t *player,
                               const xqc_smdp_state_t *s,
                               const xqc_sw_prefix_cache_t *swc,
                               double B_total_bps,
                               const double B_slot_bps[XQC_FIXED_K],
                               xqc_step_eval_t *out)
{
    memset(out, 0, sizeof(*out));

    double B = B_total_bps;
    if (B < 0.0) B = 0.0;

    int k = xqc_smdp_clamp_k(s->k);
    double Bi[XQC_FIXED_K] = {0};
    int valid_cnt = 0;
    double sum_b = 0.0;
    for (int i = 0; i < k; ++i) {
        if (!s->a[i].valid) continue;
        valid_cnt++;
        double bi = B_slot_bps ? B_slot_bps[i] : 0.0;
        if (!isfinite(bi) || bi < 0.0) bi = 0.0;
        Bi[i] = bi;
        sum_b += bi;
    }

    if (valid_cnt <= 0) return;

    if (sum_b <= XQC_EPS) {
        double eq = (valid_cnt > 0) ? (B / (double)valid_cnt) : 0.0;
        for (int i = 0; i < k; ++i) {
            Bi[i] = s->a[i].valid ? eq : 0.0;
        }
        sum_b = B;
    } else if (B > XQC_EPS) {
        double scale = B / sum_b;
        for (int i = 0; i < k; ++i) {
            Bi[i] *= scale;
        }
        sum_b = B;
    }

    double t_fin = DBL_MAX;
    int fin_slot = -1;
    for (int i = 0; i < k; ++i) {
        if (!s->a[i].valid || Bi[i] <= XQC_EPS) continue;
        double ti = s->a[i].remain_bits / Bi[i];
        if (ti < t_fin) {
            t_fin = ti;
            fin_slot = i;
        }
    }

    out->t_finish = t_fin;
    out->fin_slot = fin_slot;

    if (!isfinite(t_fin) || t_fin == DBL_MAX || t_fin <= 0.0) {
        return;
    }

    int cv = s->curr_vidx;
    double b = (cv >= 0 && cv < VIDEO_SIZE) ? s->buffer_s[cv] : 0.0;
    if (b < 0.0) b = 0.0;

    double Psw = 0.0, A = 0.0, u_bar = 0.0;
    xqc_sw_cache_query(swc, t_fin, &Psw, &A, &u_bar);

    out->Psw   = Psw;
    out->A     = A;
    out->u_bar = u_bar;
    out->sw_E_u = u_bar;
    out->sw_E_play = xqc_expected_min_u_given_switch_before(swc, t_fin, b);
    out->sw_E_stall = out->sw_E_u - out->sw_E_play;
    if (!isfinite(out->sw_E_stall) || out->sw_E_stall < 0.0) {
        out->sw_E_stall = 0.0;
    }

    /* E[tau] where tau = min(U, t_fin) */
    double E_U = A + t_fin * (1.0 - Psw);
    out->E_U = E_U;

    /* stall expectation */
    double bb = b;
    if (bb < 0.0) bb = 0.0;

    double stream_media_rate = xqc_smdp_current_stream_media_rate(s, Bi);
    double estall = xqc_smdp_expected_stall_streaming(
        swc, t_fin, bb, stream_media_rate);
    if (!isfinite(estall) || estall < 0.0) estall = 0.0;
    if (estall > out->E_U) estall = out->E_U;

    double ettff = 0.0;
    double played0 = (cv >= 0 && cv < VIDEO_SIZE) ? s->played_ts[cv] : 0.0;
    double first_ready_prob = 0.0;
    double t_first = xqc_smdp_current_first_frame_time_s(
        s, Bi, &first_ready_prob);
    if (played0 <= 1e-9 && first_ready_prob < 1.0 - XQC_EPS) {
        double wait_cap = t_fin;
        if (isfinite(t_first) && t_first >= 0.0 && t_first < wait_cap) {
            wait_cap = t_first;
        }
        ettff = (1.0 - first_ready_prob)
              * xqc_expected_min_u(swc, wait_cap);
        if (!isfinite(ettff) || ettff < 0.0) ettff = 0.0;
        if (ettff > out->E_U) ettff = out->E_U;
        if (estall < ettff) estall = ettff;
    }

    out->E_stall = estall;
    out->E_ttff = ettff;
    out->E_rebuf = estall - ettff;
    if (out->E_rebuf < 0.0) out->E_rebuf = 0.0;

    /* traffic */
    double E_total_bits = 0.0;
    double E_waste_bits = 0.0;

    /* QoE */
    double q = 0.0;
    double rebuf_penalty = xqc_abr_ladder_max_mbps(player);
    q -= rebuf_penalty * (out->E_rebuf + 2.0 * out->E_ttff);

    /* per-task: waste + bitrate reward */
    for (int i = 0; i < k; ++i) {
        if (!s->a[i].valid) continue;

        const xqc_inflight_t *a = &s->a[i];

        double dl_bits = Bi[i] * E_U;          /* expected downloaded bits within tau */
        if (!(dl_bits > 0.0)) continue;

        double dur_s = a->duration_s;
        if (dur_s <= 1e-9) dur_s = 1.0;

        double bitrate_bps = a->bitrate_mbps * XQC_Mbps_TO_BPS;
        if (bitrate_bps <= 1e-6) bitrate_bps = 1e-6;
        double media_bps = (a->total_bits > 0.0 && dur_s > 1e-9)
            ? (a->total_bits / dur_s)
            : bitrate_bps;
        if (!isfinite(media_bps) || media_bps <= 1e-6) {
            media_bps = bitrate_bps;
        }

        int vid = a->video_index;
        double done_bits = a->total_bits - a->remain_bits;
        if (!isfinite(done_bits) || done_bits < 0.0) done_bits = 0.0;
        if (done_bits > a->total_bits) done_bits = a->total_bits;

        double seg_rel_start_s = done_bits / media_bps;
        double seg_rel_end_s = (done_bits + dl_bits) / media_bps;
        if (!isfinite(seg_rel_start_s) || seg_rel_start_s < 0.0) {
            seg_rel_start_s = 0.0;
        }
        if (!isfinite(seg_rel_end_s) || seg_rel_end_s < seg_rel_start_s) {
            seg_rel_end_s = seg_rel_start_s;
        }
        if (seg_rel_start_s > dur_s) seg_rel_start_s = dur_s;
        if (seg_rel_end_s > dur_s) seg_rel_end_s = dur_s;

        double chunk_start_s = (double)a->chunk_index * dur_s;
        if (!isfinite(chunk_start_s) || chunk_start_s < 0.0) {
            chunk_start_s = 0.0;
        }
        double seg_abs_start_s = chunk_start_s + seg_rel_start_s;
        double seg_abs_end_s = chunk_start_s + seg_rel_end_s;

        double consumed_media_sec =
            xqc_expected_download_segment_watch_seconds(
                player, s, vid, seg_abs_start_s, seg_abs_end_s);
        double segment_media_sec = seg_rel_end_s - seg_rel_start_s;
        if (!isfinite(consumed_media_sec) || consumed_media_sec < 0.0) {
            consumed_media_sec = 0.0;
        }
        if (consumed_media_sec > segment_media_sec) {
            consumed_media_sec = segment_media_sec;
        }

        double consumed_bits = consumed_media_sec * media_bps;
        if (!isfinite(consumed_bits) || consumed_bits < 0.0) consumed_bits = 0.0;
        if (consumed_bits > dl_bits) consumed_bits = dl_bits;

        double waste_i = dl_bits - consumed_bits;
        if (waste_i < 0.0) waste_i = 0.0;
        E_total_bits += dl_bits;
        E_waste_bits += waste_i;

        /* bitrate reward is credited only to the consumed part of the segment. */
        int rep = a->rep_index;
        int n = xqc_abr_ladder_n(player);
        if (rep < 0) rep = 0;
        if (rep >= n) rep = n - 1;

        double util = xqc_abr_util_at(player, rep);

        double reward_media_sec = 0.0;
        if (vid == cv) {
#if XQC_SMDP_ENABLE_EXACT_STEP_QOE_INTEGRATION
            reward_media_sec = xqc_expected_current_task_useful_media_s(
                s, swc, a, Bi[i], t_fin);
#else
            reward_media_sec = consumed_media_sec;
#endif
        }

        /* Bitrate utility is only earned by media that is played in the
         * current simulated state.  Future-video downloads may reduce later
         * rebuffer/waste, but they should not get bitrate reward before the
         * SMDP path actually switches to that video. */
        q += xqc_abr_bitrate_reward_mbps(util, reward_media_sec);
    }

    out->E_total_bits = E_total_bits;
    out->E_waste_bits = E_waste_bits;
    out->waste_rate = (E_total_bits > XQC_EPS) ? (E_waste_bits / (E_total_bits + XQC_EPS)) : 0.0;

    out->E_qoe = q;
}
