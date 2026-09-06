#ifndef XPLAYER_CTX_H
#define XPLAYER_CTX_H

#include "xplayer_util.h"
#include "xplayer_types.h"
#include "xqc_abr_bandwidth_estimator.h"
#include "xqc_args.h"
#include "xqc_request_queue.h"
#include "xqc_smdp_allocation_worker.h"
#include "xqc_video_buffer.h"
#include "xplayer_user_ops.h"

#include <pthread.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>

#define XQC_ABR_RESULT_MAX_SAMPLES 1024

typedef struct xqc_abr_decision_s {
    int video_index;
    int chunk_index;
    int rep_index;
} xqc_abr_decision_t;

typedef struct xqc_abr_decision_trace_s {
    xqc_abr_decision_t *items;
    size_t count;
    int enabled;
} xqc_abr_decision_trace_t;

struct xqc_player_ctx_s {
    xqc_video_ctx_t *videos[VIDEO_SIZE];

    xqc_player_video_cfg_t config;

    xqc_abr_ctx_t    *abr;
    xqc_downloader_t *downloader;

    const char          *base_url;
    xqc_player_buffer_t  init_buffer;
    xqc_mpd_ctx_t       *mpd;

    xqc_request_queue_t    request_queue;
    xqc_allocation_async_t alloc_async;

    double           video_bw_allocation[VIDEO_SIZE];
    size_t           total_bandwidth;
    _Atomic uint64_t last_allocation_update_key;
    _Atomic uint64_t last_allocation_buffer_msec;
    _Atomic uint64_t qoe_allocation_version;
    _Atomic uint64_t avg_response_header_rtt_usec;

    _Atomic int curr_index;
    double      duration;

    xqc_user_op_plan_t user_op_plans[XPLAYER_PLAY_VIDEO_COUNT];
    uint64_t           user_op_plan_signature;
    int                user_ops_scheduled;
    int                user_ops_executed;
    _Atomic int        user_ops_forced_video;

    int              inflight_chunks;
    _Atomic uint64_t next_request_seq;
    _Atomic uint64_t active_request_epoch;
    _Atomic int      first_chunk_completed;

    size_t           amphi_abr_pos_recv_size[VIDEO_SIZE];
    double           amphi_abr_video_bw_mbps[VIDEO_SIZE];
    int              amphi_abr_video_bw_valid[VIDEO_SIZE];
    double           amphi_abr_pos_ratio_hist[XQC_ABR_TP_WIN_LEN][VIDEO_SIZE];
    double           amphi_abr_pos_ratio_avg[VIDEO_SIZE];
    int              amphi_abr_pos_ratio_valid[VIDEO_SIZE];
    int              amphi_abr_pos_ratio_len;
    xqc_usec_t       amphi_abr_video_last_ts;
    _Atomic int      video_cancelled_for_bw[VIDEO_SIZE];

    pthread_t        retry_tid;
    _Atomic int      retry_thread_started;
    _Atomic int      retry_thread_stop;
    _Atomic uint64_t idle_start_ts;
    _Atomic uint64_t idle_time_usec;

    xqc_abr_decision_trace_t abr_decision_trace;

    double played_time;
    size_t rebuffering_time;
    size_t ttff_time;

    double task_finish_total_sec;
    int    task_finish_count;

    _Atomic uint64_t abr_error_sum_milli;
    _Atomic uint64_t abr_error_count;
    uint32_t         abr_errors_milli[XQC_ABR_RESULT_MAX_SAMPLES];
    _Atomic uint64_t abr_error_stored;
    _Atomic uint64_t abr_sample_bw_sum_centi;
    _Atomic uint64_t abr_sample_count;
    _Atomic uint64_t abr_est_bw_sum_centi;
    _Atomic uint64_t abr_est_count;
    _Atomic uint64_t smdp_cost_total_usec;
    _Atomic uint64_t smdp_run_count;

    size_t consume_size;
    size_t recv_size;
};

#endif /* XPLAYER_CTX_H */
