#define _GNU_SOURCE

#include "xplayer_consumer.h"

#include "xplayer_ctx.h"
#include "xplayer_idle_checker.h"
#include "xplayer_log.h"
#include "xplayer_request.h"
#include "xplayer_util.h"
#include "xqc_abr_common.h"
#include "xqc_abr_util.h"
#include "xqc_mp4_frag.h"
#include "xqc_video_ctx.h"
#include "xqc_video_switch_model.h"

#include <math.h>
#include <inttypes.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/time.h>
#include <unistd.h>

#define K 1000

static int
xqc_consumer_should_log_frame(uint64_t *next_log_ms)
{
#ifdef XPLAYER_DEBUG
    (void)next_log_ms;
    return 1;
#else
    if (!next_log_ms) {
        return 0;
    }

    uint64_t now_ms = xqc_log_elapsed_msec();
    if (now_ms < *next_log_ms) {
        return 0;
    }

    *next_log_ms = now_ms + 1000;
    return 1;
#endif
}

static double
xqc_consumer_switch_wait_s(const xqc_video_ctx_t *video, double frame_dur)
{
    if (!(frame_dur > 0.0) || !isfinite(frame_dur)) {
        return 0.0;
    }

    if (!video || !video->switch_model) {
        return frame_dur;
    }

    double until_switch = video->switch_model->t_switch - video->wall_ts;
    if (!(until_switch > 0.0)) {
        return 0.0;
    }

    return until_switch < frame_dur ? until_switch : frame_dur;
}

static double
xqc_consumer_sleep_elapsed_s(useconds_t wait_us)
{
    xqc_usec_t start = xqc_now();
    usleep(wait_us);
    xqc_usec_t end = xqc_now();

    if (end > start) {
        return (double)(end - start) / 1e6;
    }
    return (double)wait_us / 1e6;
}

static void
xqc_consumer_add_rebuffer(xqc_player_ctx_t *xplayer, xqc_video_ctx_t *video,
                          double seconds, int ttff)
{
    if (!(seconds > 0.0) || !isfinite(seconds)) {
        return;
    }

    size_t ms = (size_t)(seconds * 1000.0 + 0.5);
    if (ms == 0) {
        ms = 1;
    }

    xplayer->rebuffering_time += ms;
    video->stats.rebuffering_time += ms;
    if (ttff) {
        xplayer->ttff_time += ms;
        video->stats.ttff_time += ms;
    }
}

static void
xqc_consumer_wait_rebuffer(xqc_player_ctx_t *xplayer, xqc_video_ctx_t *video,
                           useconds_t wait_us, int ttff,
                           int advance_switch_clock)
{
    double before = video->wall_ts;
    double elapsed = xqc_consumer_sleep_elapsed_s(wait_us);
    double accounted = elapsed;

    if (advance_switch_clock && video->switch_model) {
        double until_switch = video->switch_model->t_switch - before;
        if (until_switch > 0.0 && accounted > until_switch) {
            accounted = until_switch;
        }
    }

    if (!(accounted > 0.0) || !isfinite(accounted)) {
        return;
    }

    xqc_consumer_add_rebuffer(xplayer, video, accounted, ttff);
    if (advance_switch_clock) {
        video->wall_ts = before + accounted;
    }
}

static void
xqc_appendf(char *buf, size_t cap, int *off, const char *fmt, ...)
{
    if (!buf || !off || *off >= (int)cap - 1) return;

    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf + *off, cap - (size_t)*off, fmt, ap);
    va_end(ap);

    if (n < 0) return;
    *off += n;
    if (*off >= (int)cap) {
        *off = (int)cap - 1;
        buf[*off] = '\0';
    }
}

typedef struct xqc_consumer_user_ops_runtime_s {
    double speed_wall_remaining_s;
    double seek_target_s;
    int has_rendered_frame;
} xqc_consumer_user_ops_runtime_t;

static int
xqc_consumer_user_speed_active(
    const xqc_consumer_user_ops_runtime_t *runtime)
{
    return runtime && runtime->speed_wall_remaining_s > 1e-9;
}

static int
xqc_consumer_should_switch(
    const xqc_video_ctx_t *video,
    const xqc_consumer_user_ops_runtime_t *runtime)
{
    if (xqc_consumer_user_speed_active(runtime)) return 0;
    return xqc_video_should_switch(video, video->wall_ts);
}

static void
xqc_consumer_init_user_ops(xqc_player_ctx_t *xplayer)
{
    if (!xplayer || !xplayer->config.enable_user_ops) return;

    double switch_times[XPLAYER_PLAY_VIDEO_COUNT] = {0};
    for (int i = 0; i < XPLAYER_PLAY_VIDEO_COUNT; ++i) {
        xqc_video_ctx_t *video = xplayer->videos[i];
        if (video && video->switch_model) {
            switch_times[i] = video->switch_model->t_switch;
        }
    }

    xqc_user_ops_build_plan(
        xplayer->user_op_plans,
        XPLAYER_PLAY_VIDEO_COUNT,
        (uint64_t)(uint32_t)xplayer->config.rand_seed,
        XQC_USER_OP_PROBABILITY,
        XQC_USER_OP_DURATION_S,
        switch_times);
    xplayer->user_op_plan_signature = xqc_user_ops_plan_signature(
        xplayer->user_op_plans, XPLAYER_PLAY_VIDEO_COUNT);

    char plan_text[1024] = {0};
    int off = 0;
    xplayer->user_ops_scheduled = 0;
    xplayer->user_ops_executed = 0;
    for (int i = 0; i < XPLAYER_PLAY_VIDEO_COUNT; ++i) {
        const xqc_user_op_plan_t *plan = &xplayer->user_op_plans[i];
        if (plan->type != XQC_USER_OP_NONE) {
            xplayer->user_ops_scheduled++;
        }
        xqc_appendf(plan_text, sizeof(plan_text), &off,
                    "%sV[%d]=%s@%.3fs",
                    i == 0 ? "" : " | ", i,
                    xqc_user_op_name(plan->type), plan->trigger_s);
    }

    LOG_RESULT("UserOps Plan",
         "seed=%d probability=%.3f amount=%.3fs signature=%016" PRIx64
         " scheduled=%d | %s",
         xplayer->config.rand_seed, XQC_USER_OP_PROBABILITY,
         XQC_USER_OP_DURATION_S, xplayer->user_op_plan_signature,
         xplayer->user_ops_scheduled, plan_text);
}

static void
xqc_consumer_user_ops_summary(const xqc_player_ctx_t *xplayer)
{
    if (!xplayer || !xplayer->config.enable_user_ops) return;

    LOG_RESULT("UserOps Summary",
         "signature=%016" PRIx64 " scheduled=%d executed=%d",
         xplayer->user_op_plan_signature,
         xplayer->user_ops_scheduled,
         xplayer->user_ops_executed);
}

static void
xqc_consumer_refresh_after_navigation(xqc_player_ctx_t *xplayer)
{
    atomic_fetch_add_explicit(&xplayer->active_request_epoch, 1,
                              memory_order_acq_rel);
    atomic_store_explicit(&xplayer->last_allocation_update_key,
                          UINT64_MAX, memory_order_release);
    xqc_player_update_allocation(xplayer);
    xqc_player_post_one_pending_chunk(xplayer);
}

static void
xqc_consumer_run_pause(xqc_player_ctx_t *xplayer,
                       int video_index,
                       const xqc_user_op_plan_t *plan)
{
    (void)xplayer;
    LOGI("UserOps", "start video=%d type=pause duration=%.3fs",
         video_index, plan->amount_s);
    if (plan->amount_s > 0.0) {
        (void)xqc_consumer_sleep_elapsed_s(
            (useconds_t)(plan->amount_s * 1e6));
    }
    LOGI("UserOps", "end video=%d type=pause duration=%.3fs",
         video_index, plan->amount_s);
}

static void
xqc_consumer_run_swipe_back(xqc_player_ctx_t *xplayer,
                            int video_index,
                            const xqc_user_op_plan_t *plan)
{
    int previous_index = video_index - 1;
    if (!xplayer || previous_index < 0) return;

    xqc_video_ctx_t *previous = xplayer->videos[previous_index];
    if (!previous) return;

    if (!previous->chunks && previous->chunk_count > 0) {
        previous->chunks = (xqc_chunk_t **)calloc(
            (size_t)previous->chunk_count, sizeof(*previous->chunks));
        if (!previous->chunks) {
            LOGE("UserOps", "reopen previous video failed: video=%d",
                 previous_index);
            return;
        }
        previous->video_ts = previous->played_ts;
        previous->buffered_time = 0.0;
        previous->trans_index = previous->consumed_index + 1;
    }

    LOGI("UserOps",
         "start video=%d type=swipe-back target=%d duration=%.3fs",
         video_index, previous_index, plan->amount_s);

    atomic_store_explicit(&xplayer->video_cancelled_for_bw[previous_index],
                          0, memory_order_release);
    atomic_store_explicit(&previous->state, XQC_VIDEO_PAUSING,
                          memory_order_release);
    atomic_store_explicit(&xplayer->curr_index, previous_index,
                          memory_order_release);
    xqc_consumer_refresh_after_navigation(xplayer);

    if (plan->amount_s > 0.0) {
        (void)xqc_consumer_sleep_elapsed_s(
            (useconds_t)(plan->amount_s * 1e6));
    }

    atomic_store_explicit(&previous->state, XQC_VIDEO_FINISH,
                          memory_order_release);
    atomic_store_explicit(&xplayer->video_cancelled_for_bw[previous_index],
                          1, memory_order_release);
    atomic_store_explicit(&xplayer->curr_index, video_index,
                          memory_order_release);
    if (xqc_downloader_cancel_video(xplayer->downloader, previous_index) < 0) {
        LOGW("UserOps", "cancel swipe-back request failed: video=%d",
             previous_index);
    }
    xqc_consumer_refresh_after_navigation(xplayer);

    LOGI("UserOps",
         "end video=%d type=swipe-back target=%d duration=%.3fs",
         video_index, previous_index, plan->amount_s);
}

static int
xqc_consumer_prepare_seek(xqc_player_ctx_t *xplayer,
                          xqc_video_ctx_t *video,
                          int video_index,
                          const xqc_user_op_plan_t *plan,
                          xqc_consumer_user_ops_runtime_t *runtime)
{
    double chunk_duration_s = xplayer->duration;
    if (!(chunk_duration_s > 0.0) || !isfinite(chunk_duration_s)) {
        chunk_duration_s = XPLAYER_DURATION;
    }

    double old_position_s = video->played_ts;
    if (!isfinite(old_position_s) || old_position_s < 0.0) {
        old_position_s = 0.0;
    }
    double total_duration_s = video->chunk_count * chunk_duration_s;
    double target_s = old_position_s + plan->amount_s;
    if (target_s > total_duration_s) target_s = total_duration_s;

    int target_chunk = target_s >= total_duration_s - 1e-9
        ? video->chunk_count
        : (int)(target_s / chunk_duration_s);
    if (target_chunk < 0) target_chunk = 0;

    int skipped_through = target_chunk - 1;
    if (skipped_through > video->consumed_index) {
        video->consumed_index = skipped_through;
    }
    video->played_time = target_chunk * chunk_duration_s;
    video->played_ts = target_s;
    runtime->seek_target_s = target_s;
    (void)xqc_video_refresh_buffered_time(video, chunk_duration_s);

    if (xqc_downloader_cancel_video_before_chunk(
            xplayer->downloader, video_index, target_chunk) < 0)
    {
        LOGW("UserOps", "cancel pre-seek request failed: video=%d chunk<%d",
             video_index, target_chunk);
    }
    xqc_consumer_refresh_after_navigation(xplayer);

    LOGI("UserOps",
         "end video=%d type=seek-forward from=%.3fs to=%.3fs chunk=%d",
         video_index, old_position_s, target_s, target_chunk);
    return target_chunk;
}

static int
xqc_consumer_maybe_start_user_op(
    xqc_player_ctx_t *xplayer,
    xqc_video_ctx_t *video,
    int video_index,
    xqc_consumer_user_ops_runtime_t *runtime)
{
    if (!xplayer || !video || !runtime
        || !xplayer->config.enable_user_ops
        || video_index < 0 || video_index >= XPLAYER_PLAY_VIDEO_COUNT)
    {
        return -1;
    }

    xqc_user_op_plan_t *plan = &xplayer->user_op_plans[video_index];
    if (plan->executed || plan->type == XQC_USER_OP_NONE
        || video->wall_ts + 1e-9 < plan->trigger_s)
    {
        return -1;
    }

    plan->executed = 1;
    xplayer->user_ops_executed++;

    switch (plan->type) {
    case XQC_USER_OP_PAUSE:
        xqc_consumer_run_pause(xplayer, video_index, plan);
        return -1;

    case XQC_USER_OP_SWIPE_BACK:
        xqc_consumer_run_swipe_back(xplayer, video_index, plan);
        return -1;

    case XQC_USER_OP_SEEK_FORWARD:
        LOGI("UserOps", "start video=%d type=seek-forward amount=%.3fs",
             video_index, plan->amount_s);
        return xqc_consumer_prepare_seek(
            xplayer, video, video_index, plan, runtime);

    case XQC_USER_OP_SPEED_UP:
        runtime->speed_wall_remaining_s = plan->amount_s;
        atomic_store_explicit(&xplayer->user_ops_forced_video,
                              video_index + 1, memory_order_release);
        xqc_consumer_refresh_after_navigation(xplayer);
        LOGI("UserOps",
             "start video=%d type=speed-up duration=%.3fs rate=%.1fx",
             video_index, plan->amount_s, XQC_USER_OP_SPEED_RATE);
        return -1;

    case XQC_USER_OP_NONE:
    default:
        return -1;
    }
}

static void
xqc_consumer_record_played_media(xqc_player_ctx_t *xplayer,
                                 xqc_video_ctx_t *video,
                                 xqc_abr_ctx_t *abr,
                                 int rep_idx,
                                 double media_s)
{
    if (!(media_s > 0.0) || !isfinite(media_s)) return;

    xplayer->played_time += media_s;
    video->played_ts += media_s;
    xqc_video_refresh_buffered_time(video, xplayer->duration);
    video->stats.played_time += media_s;

    if (abr && rep_idx >= 0 && rep_idx < abr->bitrate_nums) {
        double rk = (double)abr->bitrates[rep_idx] / K;
        video->stats.bitrate_sum += rk * media_s;
        double vmaf = xqc_abr_quality_for_rep(
            abr->bitrates, abr->bitrate_nums, rep_idx);
        video->stats.vmaf_sum += vmaf * media_s;

        if (xplayer->config.enable_user_ops) {
            if (video->stats.user_ops_has_last_rep
                && video->stats.user_ops_last_rep != rep_idx)
            {
                double old_r = (double)abr->bitrates[
                    video->stats.user_ops_last_rep] / K;
                video->stats.user_ops_switch_penalty +=
                    xqc_abr_switch_penalty_mbps(rk - old_r);
            }
            video->stats.user_ops_last_rep = rep_idx;
            video->stats.user_ops_has_last_rep = 1;
        }
    }
}

static int
xqc_consumer_play_frame(xqc_player_ctx_t *xplayer,
                        xqc_video_ctx_t *video,
                        xqc_abr_ctx_t *abr,
                        int video_index,
                        int rep_idx,
                        double frame_duration_s,
                        xqc_consumer_user_ops_runtime_t *runtime)
{
    double media_remaining_s = frame_duration_s;
    while (media_remaining_s > 1e-9) {
        if (xqc_consumer_user_speed_active(runtime)) {
            double media_s = runtime->speed_wall_remaining_s
                             * XQC_USER_OP_SPEED_RATE;
            if (media_s > media_remaining_s) media_s = media_remaining_s;
            double wall_s = media_s / XQC_USER_OP_SPEED_RATE;
            usleep((useconds_t)(wall_s * 1e6));
            runtime->speed_wall_remaining_s -= wall_s;
            if (runtime->speed_wall_remaining_s < 1e-9) {
                runtime->speed_wall_remaining_s = 0.0;
            }
            xqc_consumer_record_played_media(
                xplayer, video, abr, rep_idx, media_s);
            media_remaining_s -= media_s;

            if (!xqc_consumer_user_speed_active(runtime)) {
                int expected = video_index + 1;
                (void)atomic_compare_exchange_strong_explicit(
                    &xplayer->user_ops_forced_video, &expected, 0,
                    memory_order_acq_rel, memory_order_acquire);
                LOGI("UserOps",
                     "end video=%d type=speed-up duration=%.3fs rate=%.1fx",
                     video_index, XQC_USER_OP_DURATION_S,
                     XQC_USER_OP_SPEED_RATE);
            }
            continue;
        }

        double wait_s = xqc_consumer_switch_wait_s(video, media_remaining_s);
        if (!(wait_s > 0.0)) return 1;

        usleep((useconds_t)(wait_s * 1e6));
        video->wall_ts += wait_s;
        xqc_consumer_record_played_media(
            xplayer, video, abr, rep_idx, wait_s);
        media_remaining_s -= wait_s;

        if (xqc_consumer_should_switch(video, runtime)) return 1;
    }

    return 0;
}

static double
xqc_video_switch_penalty_mbps(const xqc_video_ctx_t *video,
                              const xqc_abr_ctx_t *abr)
{
    if (!video || !abr || !abr->bitrates) return 0.0;

    double switch_pen = 0.0;
    double last_r = -1.0;
    for (int j = 0; j <= video->consumed_index; ++j) {
        int rep_idx = video->bitrates[j];
        if (rep_idx < 0 || rep_idx >= abr->bitrate_nums) continue;

        double rk = (double)abr->bitrates[rep_idx] / K;
        if (last_r >= 0.0) {
            switch_pen += xqc_abr_switch_penalty_mbps(rk - last_r);
        }
        last_r = rk;
    }

    return switch_pen;
}

void
xqc_log_qoe(xqc_player_ctx_t *player)
{
    char rep_str[1024] = {0};
    char video_consume_time_str[512] = {0};
    char qoe_details[4096] = {0};
    char waste_details[4096] = {0};
    char abr_errors[8192] = {0};
    int qoe_off = 0;
    int waste_off = 0;
    int abr_error_off = 0;
    xqc_abr_ctx_t *abr = player->abr;
    double total_consume_time_ms = 0.0;
    double total_recv_video_time_ms = 0.0;
    size_t total_consume_data = 0;
    size_t total_recv_video_data = 0;
    double qoe_sum = 0.0;
    double bitrate_sum = 0.0;
    double vmaf_sum = 0.0;
    double rebuf_sum = 0.0;
    double switch_sum = 0.0;
    double ttff_sum = 0.0;
    double quality_played_time = 0.0;

    double rebuf_penalty = xqc_abr_max_bitrate_mbps(
        abr ? abr->bitrates : NULL,
        abr ? abr->bitrate_nums : 0,
        1.0);
    double chunk_duration_s = player->duration;
    if (!(chunk_duration_s > 0.0) || !isfinite(chunk_duration_s)) {
        chunk_duration_s = XPLAYER_DURATION;
    }

    xqc_appendf(qoe_details, sizeof(qoe_details), &qoe_off, "[");
    xqc_appendf(waste_details, sizeof(waste_details), &waste_off, "[");

    for (int i = 0; i < XPLAYER_PLAY_VIDEO_COUNT; i++) {
        xqc_video_ctx_t *video = player->videos[i];

        if (!video) {
            LOGE("QoE", "xqc_log_qoe: video_ctx is NULL");
            return;
        }
        xqc_video_stats_t *stats = &video->stats;
        double video_switch = player->config.enable_user_ops
            ? stats->user_ops_switch_penalty
            : xqc_video_switch_penalty_mbps(video, abr);
        double video_bitrate = stats->played_time > 1e-9
            ? stats->bitrate_sum / stats->played_time
            : 0.0;
        double video_vmaf = stats->played_time > 1e-9
            ? stats->vmaf_sum / stats->played_time
            : 0.0;
        double video_rebuf = (double)stats->rebuffering_time / 1000.0;
        double video_ttff = (double)stats->ttff_time / 1000.0;
        double video_qoe = stats->bitrate_sum / XQC_NORM_DURATION
            - rebuf_penalty * (video_rebuf + video_ttff)
            - SMOOTH_PEN * video_switch;
        double video_consume_time_ms = stats->played_time * 1000.0;
        double video_recv_time_ms = video->video_ts * 1000.0;
        double video_waste = stats->recv_size > 0
            ? 1.0 - (double)stats->consume_size / (double)stats->recv_size
            : 0.0;
        if (video_waste < 0.0) {
            video_waste = 0.0;
        } else if (video_waste > 1.0) {
            video_waste = 1.0;
        }
        total_consume_time_ms += video_consume_time_ms;
        total_recv_video_time_ms += video_recv_time_ms;
        total_consume_data += stats->consume_size;
        total_recv_video_data += stats->recv_size;

        qoe_sum += video_qoe;
        bitrate_sum += stats->bitrate_sum;
        vmaf_sum += stats->vmaf_sum;
        quality_played_time += stats->played_time;
        rebuf_sum += video_rebuf;
        switch_sum += video_switch;
        ttff_sum += video_ttff;

        xqc_appendf(qoe_details, sizeof(qoe_details), &qoe_off,
                    "%s{\"video\":%d,\"qoe\":%.6f,\"bitrate\":%.6f,"
                    "\"rebuffering\":%.6f,\"switch\":%.6f,\"ttff\":%.6f,"
                    "\"vmaf\":%.6f,\"played_time\":%.6f}",
                    i == 0 ? "" : ",", i, video_qoe, video_bitrate,
                    video_rebuf, video_switch, video_ttff,
                    video_vmaf, stats->played_time);
        xqc_appendf(waste_details, sizeof(waste_details), &waste_off,
                    "%s{\"video\":%d,\"waste_rate\":%.6f,"
                    "\"consume_time_ms\":%.3f,\"recv_video_time_ms\":%.3f,"
                    "\"consume_data_mb\":%.6f,\"recv_data_mb\":%.6f}",
                    i == 0 ? "" : ",", i, video_waste,
                    video_consume_time_ms, video_recv_time_ms,
                    (double)stats->consume_size / (1024.0 * 1024.0),
                    (double)stats->recv_size / (1024.0 * 1024.0));

        char consume_tmp[64];
        snprintf(consume_tmp, sizeof(consume_tmp), "%.3f%s",
                 video_consume_time_ms,
                 i + 1 == XPLAYER_PLAY_VIDEO_COUNT ? "" : " ");
        strncat(video_consume_time_str, consume_tmp,
                sizeof(video_consume_time_str)
                - strlen(video_consume_time_str) - 1);

        int rep_cnt = video->rep_count;
        if (rep_cnt <= 0) {
            LOGE("QoE", "xqc_log_qoe: rep_count <= 0");
            return;
        }

        if (rep_str[0] != '\0' && video->consumed_index >= 0) {
            strncat(rep_str, "| ", sizeof(rep_str) - strlen(rep_str) - 1);
        }

        for (int j = 0; j <= video->consumed_index; ++j) {
            int rep_idx = video->bitrates[j];
            double rk = abr->bitrates[rep_idx] / K;

            char temp[64];
            snprintf(temp, sizeof(temp), "%.2f ", rk);
            strncat(rep_str, temp, sizeof(rep_str) - strlen(rep_str) - 1);
        }
    }

    xqc_appendf(qoe_details, sizeof(qoe_details), &qoe_off, "]");
    xqc_appendf(waste_details, sizeof(waste_details), &waste_off, "]");

    /* Additive metrics describe the complete playback run. */
    double qoe = qoe_sum;
    /* Each chunk contributes its played fraction. With a common chunk duration,
     * this is the accumulated quality-time divided by actual media time. */
    double avg_R = quality_played_time > 1e-9
        ? bitrate_sum / quality_played_time : 0.0;
    double avg_vmaf = quality_played_time > 1e-9
        ? vmaf_sum / quality_played_time : 0.0;
    double total_rebuf_s = rebuf_sum;
    double smooth_sum = switch_sum;
    double ttff = ttff_sum;
    double waste_rate = total_recv_video_data > 0
        ? 1.0 - (double)total_consume_data / (double)total_recv_video_data
        : 0.0;
    if (waste_rate < 0.0) {
        waste_rate = 0.0;
    } else if (waste_rate > 1.0) {
        waste_rate = 1.0;
    }
    double idle_time = xqc_player_get_idle_time_s(player);
    double avg_task_time = player->task_finish_count > 0
        ? player->task_finish_total_sec / (double)player->task_finish_count
        : 0.0;
    uint64_t abr_error_count = atomic_load_explicit(
        &player->abr_error_count, memory_order_relaxed);
    uint64_t abr_sample_count = atomic_load_explicit(
        &player->abr_sample_count, memory_order_relaxed);
    uint64_t abr_est_count = atomic_load_explicit(
        &player->abr_est_count, memory_order_relaxed);
    uint64_t smdp_run_count = atomic_load_explicit(
        &player->smdp_run_count, memory_order_relaxed);
    double abr_avg_err = abr_error_count > 0
        ? (double)atomic_load_explicit(&player->abr_error_sum_milli,
                                      memory_order_relaxed)
          / 1000.0 / (double)abr_error_count
        : 0.0;
    double abr_avg_sample_bw = abr_sample_count > 0
        ? (double)atomic_load_explicit(&player->abr_sample_bw_sum_centi,
                                      memory_order_relaxed)
          / 100.0 / (double)abr_sample_count
        : 0.0;
    double abr_avg_est_bw = abr_est_count > 0
        ? (double)atomic_load_explicit(&player->abr_est_bw_sum_centi,
                                      memory_order_relaxed)
          / 100.0 / (double)abr_est_count
        : 0.0;
    double avg_smdp_cost_ms = smdp_run_count > 0
        ? (double)atomic_load_explicit(&player->smdp_cost_total_usec,
                                      memory_order_relaxed)
          / 1000.0 / (double)smdp_run_count
        : 0.0;
    uint64_t abr_error_stored = atomic_load_explicit(
        &player->abr_error_stored, memory_order_acquire);
    if (abr_error_stored > XQC_ABR_RESULT_MAX_SAMPLES) {
        abr_error_stored = XQC_ABR_RESULT_MAX_SAMPLES;
    }
    xqc_appendf(abr_errors, sizeof(abr_errors), &abr_error_off, "[");
    for (uint64_t i = 0; i < abr_error_stored; ++i) {
        xqc_appendf(abr_errors, sizeof(abr_errors), &abr_error_off,
                    "%s%.3f", i == 0 ? "" : ",",
                    (double)player->abr_errors_milli[i] / 1000.0);
    }
    xqc_appendf(abr_errors, sizeof(abr_errors), &abr_error_off, "]");

    char sz_recv[32];
    xqc_fmt_bytes((unsigned long)player->recv_size, sz_recv, sizeof(sz_recv));

    LOG_RESULT("QoE",
         "qoe=%.3f, avg_bitrate=%.3fMbps, avg_vmaf=%.3f, switch=%.3lf, rebuffering_time=%.3fs,"
         " ttff=%.3lfs, bitrates={%s}, video_consume_time_ms={%s}, recv_data=%s,"
         " played_time=%.3lfs, waste_rate=%.3lf,"
         " consume_time_ms=%.3lf, recv_video_time_ms=%.3lf,"
         " consume_data_mb=%.6lf, recv_video_data_mb=%.6lf,"
         " idle_time=%.3lfs, avg_task_time=%.3lfs,"
         " abr_avg_err=%.6lf, abr_err_count=%" PRIu64 ","
         " abr_avg_bw_sample=%.6lf, abr_sample_count=%" PRIu64 ","
         " abr_avg_est_bandwidth=%.6lf, abr_est_count=%" PRIu64 ","
         " avg_smdp_cost_ms=%.6lf, smdp_run_count=%" PRIu64 ","
         " abr_errors=%s,"
         " qoe_details=%s, waste_details=%s",
         qoe, avg_R, avg_vmaf, smooth_sum, total_rebuf_s, ttff, rep_str,
         video_consume_time_str, sz_recv, player->played_time, waste_rate,
         total_consume_time_ms, total_recv_video_time_ms,
         (double)total_consume_data / (1024.0 * 1024.0),
         (double)total_recv_video_data / (1024.0 * 1024.0),
         idle_time, avg_task_time,
         abr_avg_err, abr_error_count, abr_avg_sample_bw, abr_sample_count,
         abr_avg_est_bw, abr_est_count, avg_smdp_cost_ms, smdp_run_count,
         abr_errors,
         qoe_details, waste_details);
}

void *
xqc_player_consumer_thread(void *arg)
{
    xqc_player_ctx_t *xplayer = (xqc_player_ctx_t *)arg;
    xqc_abr_ctx_t *abr = xplayer ? xplayer->abr : NULL;

    while (atomic_load_explicit(&xplayer->curr_index,
                                memory_order_acquire)
           < XPLAYER_PLAY_VIDEO_COUNT)
    {
        int video_index = atomic_load_explicit(&xplayer->curr_index,
                                               memory_order_acquire);
        xqc_video_ctx_t *video = xplayer->videos[video_index];
        xqc_consumer_user_ops_runtime_t user_runtime = {
            .speed_wall_remaining_s = 0.0,
            .seek_target_s = -1.0,
            .has_rendered_frame = 0,
        };

        char t_played[32];

        uint64_t next_consumer_log_ms = 0;
        struct timeval start_tv;
        gettimeofday(&start_tv, NULL);

        int chunk_idx = 0;
        while (chunk_idx < video->chunk_count) {
RESTART_CHUNK:;
            if (chunk_idx >= video->chunk_count) break;

            while ((chunk_idx == 0)
                   ? !xqc_video_chunk_first_frame_ready(video, chunk_idx)
                   : !xqc_chunk_state_is_playable(
                         xqc_video_get_chunk_state(video, chunk_idx)))
            {
                int seek_chunk = xqc_consumer_maybe_start_user_op(
                    xplayer, video, video_index, &user_runtime);
                if (seek_chunk >= 0 && seek_chunk != chunk_idx) {
                    chunk_idx = seek_chunk;
                    goto RESTART_CHUNK;
                }
                if (xqc_consumer_should_switch(video, &user_runtime)) {
                    goto NEXT_VIDEO;
                }

                xqc_consumer_wait_rebuffer(xplayer, video, 10 * 1000,
                                           !user_runtime.has_rendered_frame,
                                           !xqc_consumer_user_speed_active(
                                               &user_runtime));

                seek_chunk = xqc_consumer_maybe_start_user_op(
                    xplayer, video, video_index, &user_runtime);
                if (seek_chunk >= 0 && seek_chunk != chunk_idx) {
                    chunk_idx = seek_chunk;
                    goto RESTART_CHUNK;
                }
                if (xqc_consumer_should_switch(video, &user_runtime)) {
                    goto NEXT_VIDEO;
                }
            }

            xqc_chunk_t *chunk = video->chunks[chunk_idx];
            if (!chunk) {
                chunk_idx++;
                continue;
            }
            xqc_chunk_info_t *info = chunk->chunk_info;
            if (!info || info->frame_count == 0) {
                chunk_idx++;
                continue;
            }

            if (chunk_idx > video->consumed_index) {
                video->consumed_index = chunk_idx;
            }
            for (uint32_t f = 0; f < info->frame_count; ++f) {
                xqc_frame_info_t *frame = &info->frames[f];

                int seek_chunk = xqc_consumer_maybe_start_user_op(
                    xplayer, video, video_index, &user_runtime);
                if (seek_chunk >= 0 && seek_chunk != chunk_idx) {
                    chunk_idx = seek_chunk;
                    goto RESTART_CHUNK;
                }
                if (xqc_consumer_should_switch(video, &user_runtime)) {
                    goto NEXT_VIDEO;
                }

                while (chunk_idx == 0 && f > 0
                       && !xqc_chunk_state_is_playable(
                           xqc_video_get_chunk_state(video, chunk_idx)))
                {
                    xqc_consumer_wait_rebuffer(
                        xplayer, video, 10 * 1000, 0,
                        !xqc_consumer_user_speed_active(&user_runtime));

                    seek_chunk = xqc_consumer_maybe_start_user_op(
                        xplayer, video, video_index, &user_runtime);
                    if (seek_chunk >= 0 && seek_chunk != chunk_idx) {
                        chunk_idx = seek_chunk;
                        goto RESTART_CHUNK;
                    }
                    if (xqc_consumer_should_switch(video, &user_runtime)) {
                        goto NEXT_VIDEO;
                    }
                }

                size_t bytes = frame->bytes;

                unsigned char *frame_buf = malloc(bytes);
                if (!frame_buf) {
                    return NULL;
                }

                size_t got = xqc_player_buffer_read(&chunk->data, frame_buf,
                                                    bytes);

                while (got < bytes) {
                    got += xqc_player_buffer_read(&chunk->data, frame_buf,
                                                  bytes - got);
                    if (got == bytes) {
                        break;
                    }

                    xqc_consumer_wait_rebuffer(xplayer, video, 10 * 1000,
                                               !user_runtime.has_rendered_frame,
                                               !xqc_consumer_user_speed_active(
                                                   &user_runtime));

                    seek_chunk = xqc_consumer_maybe_start_user_op(
                        xplayer, video, video_index, &user_runtime);
                    if (seek_chunk >= 0 && seek_chunk != chunk_idx) {
                        free(frame_buf);
                        chunk_idx = seek_chunk;
                        goto RESTART_CHUNK;
                    }
                    if (xqc_consumer_should_switch(video, &user_runtime)) {
                        free(frame_buf);
                        goto NEXT_VIDEO;
                    }
                }

                double frame_position_s = video->played_time + frame->start;
                if (user_runtime.seek_target_s >= 0.0
                    && frame_position_s + 1e-9
                       < user_runtime.seek_target_s)
                {
                    free(frame_buf);
                    continue;
                }
                user_runtime.seek_target_s = -1.0;

                video->played_ts = frame_position_s;
                xqc_video_refresh_buffered_time(video, xplayer->duration);
                xqc_player_update_allocation_on_buffer_drop(xplayer);
                xplayer->consume_size += bytes;
                video->stats.consume_size += bytes;
                int rep_idx = video->bitrates[chunk_idx];
                user_runtime.has_rendered_frame = 1;

                if (xqc_consumer_should_log_frame(&next_consumer_log_ms)) {
                    char t_play[32], t_buf[32], t_rebuf[32], t_switch[32];
                    xqc_fmt_time_ms(video->played_ts, t_play,
                                    sizeof(t_play));
                    xqc_fmt_time_ms(video->video_ts, t_buf, sizeof(t_buf));
                    xqc_fmt_time_ms((double)xplayer->rebuffering_time / 1e3,
                                    t_rebuf, sizeof(t_rebuf));
                    xqc_fmt_time_ms(video->switch_model->t_switch, t_switch,
                                    sizeof(t_switch));

                    LOG_RESULT("Consumer",
                         "Video=%d|Timestamp=%s|Buffered=%s|Switch=%s|Rebuf=%s",
                         video_index, t_play, t_buf, t_switch,
                         t_rebuf);
                    LOG_RESULT("Transport",
                         "CurrentVideo=%d | ReorderBlockedBytes=%" PRIu64,
                         video_index, xqc_downloader_get_reorder_blocked_bytes(
                             xplayer->downloader));
                }

                free(frame_buf);

                if (xqc_consumer_play_frame(
                        xplayer, video, abr, video_index, rep_idx,
                        frame->dur, &user_runtime))
                {
                    goto NEXT_VIDEO;
                }
            }

            uint32_t last = info->frame_count - 1;
            double chunk_dur = info->frames[last].start
                               + info->frames[last].dur;
            video->played_time += chunk_dur;

            xqc_video_chunk_free(video, chunk_idx);
            chunk_idx++;
        }

NEXT_VIDEO:;
        int expected_forced_video = video_index + 1;
        (void)atomic_compare_exchange_strong_explicit(
            &xplayer->user_ops_forced_video, &expected_forced_video, 0,
            memory_order_acq_rel, memory_order_acquire);
        if (xqc_consumer_user_speed_active(&user_runtime)) {
            LOGI("UserOps",
                 "end video=%d type=speed-up media-exhausted remaining=%.3fs",
                 video_index, user_runtime.speed_wall_remaining_s);
        }
        int finished_video = video_index;
        xqc_fmt_time_ms(video->played_ts, t_played, sizeof(t_played));
        char t_rebuf[32];
        xqc_fmt_time_ms((double)xplayer->rebuffering_time / 1e3,
                        t_rebuf, sizeof(t_rebuf));
        LOGI("Consumer", "=== Video %d switches at %s | Rebuf=%s===",
             finished_video, t_played, t_rebuf);
        atomic_store_explicit(&video->state, XQC_VIDEO_FINISH,
                              memory_order_release);
        if (finished_video >= 0 && finished_video < VIDEO_SIZE) {
            atomic_store_explicit(
                &xplayer->video_cancelled_for_bw[finished_video],
                1, memory_order_release);
        }
        if (xqc_downloader_cancel_video(xplayer->downloader, finished_video) < 0) {
            LOGW("Consumer", "cancel video request failed: video=%d",
                 finished_video);
        }

        atomic_store_explicit(&xplayer->curr_index, finished_video + 1,
                              memory_order_release);
        xqc_player_post_one_pending_chunk(xplayer);
    }

    xqc_consumer_user_ops_summary(xplayer);
    xqc_log_qoe(xplayer);
    LOGI("XPlayer", "All video playback completed");
    exit(0);
}

void
xqc_player_start_consumer(void *arg)
{
    xqc_player_ctx_t *xplayer = (xqc_player_ctx_t *)arg;
    pthread_t consumer_tid;

    xqc_log_set_start_now();
    xqc_consumer_init_user_ops(xplayer);
    pthread_create(&consumer_tid, NULL, xqc_player_consumer_thread, xplayer);

    int main_cpu = sched_getcpu();
    if (main_cpu < 0) {
        perror("sched_getcpu");
        main_cpu = 0;
    }

    int ncpu = sysconf(_SC_NPROCESSORS_ONLN);
    int cons_cpu = (main_cpu + 1) % ncpu;

    cpu_set_t cpuset;
    CPU_ZERO(&cpuset);
    CPU_SET(cons_cpu, &cpuset);

    int s = pthread_setaffinity_np(consumer_tid, sizeof(cpuset), &cpuset);
    if (s != 0) {
        LOGE("Consumer", "Pthread set affinity_np failed: %d", s);
    } else {
        LOGI("Consumer", "consumer thread pinned to cpu %d (main on %d)",
             cons_cpu, main_cpu);
    }
}
