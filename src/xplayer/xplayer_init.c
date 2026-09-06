#include "xplayer_init.h"

#include "xplayer_ctx.h"
#include "xplayer_idle_checker.h"
#include "xplayer_log.h"
#include "xplayer_request.h"
#include "xplayer_util.h"
#include "xqc_abr_amphi.h"
#include "xqc_abr_common.h"
#include "xqc_abr_dashlet_online.h"
#include "xqc_abr_deload_mpc.h"
#include "xqc_abr_gamora.h"
#include "xqc_abr_dashlet_mpc.h"
#include "xqc_abr_oracle.h"
#include "xqc_mp4_box.h"
#include "xqc_mp4_index.h"
#include "xqc_mpd.h"
#include "xqc_smdp_allocation_worker.h"
#include "xqc_smdp_state.h"
#include "xqc_video_ctx.h"
#include "xqc_preload.h"
#include "xqc_video_switch_model.h"

#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int
xqc_player_load_abr_decision_trace(xqc_player_ctx_t *xplayer,
                                   const char *path)
{
    if (!xplayer || !path || path[0] == '\0') {
        return 0;
    }

    FILE *fp = fopen(path, "r");
    if (!fp) {
        LOGE("ABR Replay", "open decision trace failed: %s", path);
        return -1;
    }

    xqc_abr_decision_t *items = NULL;
    size_t count = 0;
    size_t capacity = 0;
    size_t line_no = 0;
    char line[256];

    while (fgets(line, sizeof(line), fp)) {
        line_no++;
        char *p = line;
        while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') {
            p++;
        }
        if (*p == '\0' || *p == '#') {
            continue;
        }

        xqc_abr_decision_t d;
        if (sscanf(p, "%d %d %d",
                   &d.video_index, &d.chunk_index, &d.rep_index) != 3)
        {
            LOGE("ABR Replay", "bad decision trace line %zu in %s",
                 line_no, path);
            free(items);
            fclose(fp);
            return -1;
        }

        if (count == capacity) {
            size_t new_capacity = capacity == 0 ? 64 : capacity * 2;
            xqc_abr_decision_t *new_items =
                realloc(items, new_capacity * sizeof(*new_items));
            if (!new_items) {
                LOGE("ABR Replay", "alloc decision trace failed");
                free(items);
                fclose(fp);
                return -1;
            }
            items = new_items;
            capacity = new_capacity;
        }
        items[count++] = d;
    }

    fclose(fp);

    if (count == 0) {
        LOGE("ABR Replay", "empty decision trace: %s", path);
        free(items);
        return -1;
    }

    xplayer->abr_decision_trace.items = items;
    xplayer->abr_decision_trace.count = count;
    xplayer->abr_decision_trace.enabled = 1;
    LOGI("ABR Replay", "loaded %zu decisions from %s", count, path);
    return 0;
}

void
xqc_player_destroy(xqc_player_ctx_t *xplayer)
{
    if (!xplayer) return;

    xqc_player_stop_retry_thread(xplayer);

    xqc_allocation_async_stop(&xplayer->alloc_async);
    xqc_allocation_async_destroy(&xplayer->alloc_async);

    for (int i = 0; i < VIDEO_SIZE; ++i) {
        if (xplayer->videos[i]) {
            xqc_video_free(xplayer->videos[i]);
            xplayer->videos[i] = NULL;
        }
    }

    xqc_player_buffer_destroy(&xplayer->init_buffer);
    xplayer->mpd = NULL;

    if (xplayer->abr) {
        free(xplayer->abr);
        xplayer->abr = NULL;
    }

    if (xplayer->abr_decision_trace.items) {
        free(xplayer->abr_decision_trace.items);
        xplayer->abr_decision_trace.items = NULL;
    }

    if (xplayer->downloader) {
        xqc_downloader_destroy(xplayer->downloader);
        xplayer->downloader = NULL;
    }

    xqc_request_queue_destroy(&xplayer->request_queue);
    free(xplayer);
}

int
xqc_player_parse_meta(xqc_player_ctx_t *xplayer,
                      xqc_mpd_representation_t *rep)
{
    if (xplayer == NULL) {
        LOGE("Meta", "xplayer is NULL");
        return -1;
    }

    if (rep == NULL) {
        LOGE("Meta", "rep is NULL");
        return -1;
    }

    size_t init_s, init_e, index_s, index_e;
    if (sscanf(rep->init_chunk,  "%zu-%zu", &init_s,  &init_e) != 2 ||
        sscanf(rep->index_chunk, "%zu-%zu", &index_s, &index_e) != 2)
    {
        LOGE("Meta", "DASH bad MPD chunk format");
        return -1;
    }

    size_t init_size  = init_e  - init_s  + 1;
    size_t index_size = index_e - index_s + 1;
    size_t rcnt       = 0;

    if (!xqc_box_parse_init(rep->init_buffer.data,
                            init_size,
                            &rep->mp4_box_roots,
                            &rcnt))
    {
        LOGE("XPlayer", "DASH init parse fail!\n");
        return -1;
    }

    if (xqc_parse_index_chunk(index_e,
                              rep->init_buffer.data + init_size,
                              index_size,
                              &rep->ranges.chunks,
                              &rep->ranges.count) < 0)
    {
        LOGE("XPlayer", "DASH parse index error!\n");
        return -1;
    }

    size_t need_cnt = rep->ranges.count;
    rep->ranges.cur_req = 0;

    xqc_video_ctx_t *video_ctx = xplayer->videos[0];
    if (!video_ctx) {
        LOGE("Meta", "xplayer->videos[0] is NULL");
        return -1;
    }

    video_ctx->chunk_count = (int)need_cnt;

    if (video_ctx->chunks == NULL) {
        video_ctx->chunks = (xqc_chunk_t **)calloc(need_cnt,
                                                   sizeof(xqc_chunk_t *));
        if (video_ctx->chunks == NULL) {
            LOGE("Calloc", "Error: alloc video0 chunks failed");
            return -1;
        }
    }

    return 0;
}

void
xqc_init_videos(xqc_player_ctx_t *xplayer)
{
    if (xplayer == NULL || xplayer->videos[0] == NULL) {
        LOGE("Videos", "xplayer or videos[0] is NULL");
        return;
    }

    xqc_video_ctx_t *video0 = xplayer->videos[0];

    video0->trans_index    = 0;
    video0->last_rep_index = -1;

    if (video0->chunk_count > 0 && video0->bitrates == NULL) {
        video0->bitrates = (int *)calloc(video0->chunk_count, sizeof(int));
        if (video0->bitrates == NULL) {
            LOGE("Videos", "alloc video0 bitrates failed");
            return;
        }
    }

    unsigned int sm_seed = xplayer->config.rand_seed;
    const char *smdp_model_path = xplayer->config.global_switch_models_path[0]
                                  ? xplayer->config.global_switch_models_path
                                  : NULL;

    video0->switch_model = xqc_switch_model_create(
        xplayer->config.switch_models_path,
        sm_seed,
        xplayer->config.uniform_sample,
        NULL
    );
    if (smdp_model_path) {
        video0->smdp_switch_model = xqc_switch_model_create(
            xplayer->config.switch_models_path,
            sm_seed,
            xplayer->config.uniform_sample,
            smdp_model_path
        );
    }

    for (int i = 0; i < VIDEO_SIZE - 1; ++i) {
        if (!xplayer->videos[i + 1]) {
            LOGE("Videos", "videos[%d] is NULL when cloning", i + 1);
            return;
        }

        xqc_video_clone(xplayer->videos[i], xplayer->videos[i + 1]);
        sm_seed *= 2;

        xplayer->videos[i + 1]->switch_model = xqc_switch_model_create(
            xplayer->config.switch_models_path,
            sm_seed,
            xplayer->config.uniform_sample,
            NULL
        );
        if (smdp_model_path) {
            xplayer->videos[i + 1]->smdp_switch_model =
                xqc_switch_model_create(
                    xplayer->config.switch_models_path,
                    sm_seed,
                    xplayer->config.uniform_sample,
                    smdp_model_path
                );
        }
    }
}

static xqc_downloader_t *
xqc_player_downloader_create(xqc_player_ctx_t *xplayer,
                             xqc_player_client_args_t *args)
{
    xqc_downloader_callbacks_t cb = {
        .on_response_header   = xqc_player_on_response_header,
        .on_response_body     = xqc_player_on_response_body,
        .on_response_complete = xqc_player_on_response_complete,
        .qoe_update           = xqc_player_qoe_update,
    };

    xqc_downloader_t *downloader = xqc_downloader_create(args, &cb, xplayer);
    if (!downloader) {
        LOGE("Main", "xqc_downloader_create failed");
        return NULL;
    }

    return downloader;
}

xqc_player_ctx_t *
xqc_player_create(xqc_player_client_args_t *args)
{
    if (args == NULL) {
        LOGE("Main", "args is NULL");
        return NULL;
    }

    xqc_player_ctx_t *xplayer =
        (xqc_player_ctx_t *)calloc(1, sizeof(xqc_player_ctx_t));
    if (!xplayer) {
        LOGE("Main", "alloc xplayer failed");
        return NULL;
    }

    xplayer->duration = XPLAYER_DURATION;
    xplayer->config   = args->video_cfg;
    xplayer->base_url = args->net_cfg.base_url;
    if (!xplayer->config.preload_select) {
        xplayer->config.preload_select = xqc_preload_select_dashlet;
    }
    if (!xplayer->config.abr_select) {
        if (xplayer->config.preload_select == xqc_preload_select_deload) {
            xplayer->config.abr_select = xqc_abr_select_deload_mpc;
        } else if (xplayer->config.preload_select == xqc_preload_select_amphi) {
            xplayer->config.abr_select = xqc_abr_select_amphi;
        } else if (xplayer->config.preload_select == xqc_preload_select_oracle) {
            xplayer->config.abr_select = xqc_abr_select_oracle_mpc;
        } else if (xplayer->config.preload_select == xqc_preload_select_gamora) {
            xplayer->config.abr_select = xqc_abr_select_gamora;
        } else {
            xplayer->config.abr_select = xqc_abr_select_dashlet_mpc;
        }
    }
    xplayer->inflight_chunks = 0;
    for (int i = 0; i < VIDEO_SIZE; ++i) {
        xplayer->amphi_abr_pos_recv_size[i] = 0;
        xplayer->amphi_abr_video_bw_mbps[i] = 0.0;
        xplayer->amphi_abr_video_bw_valid[i] = 0;
        xplayer->amphi_abr_pos_ratio_avg[i] = 0.0;
        xplayer->amphi_abr_pos_ratio_valid[i] = 0;
        atomic_store_explicit(&xplayer->video_cancelled_for_bw[i], 0,
                              memory_order_relaxed);
    }
    memset(xplayer->amphi_abr_pos_ratio_hist, 0,
           sizeof(xplayer->amphi_abr_pos_ratio_hist));
    xplayer->amphi_abr_pos_ratio_len = 0;
    xplayer->amphi_abr_video_last_ts = 0;
    atomic_store_explicit(&xplayer->next_request_seq, 0, memory_order_relaxed);
    atomic_store_explicit(&xplayer->active_request_epoch, 0,
                          memory_order_relaxed);
    atomic_store_explicit(&xplayer->first_chunk_completed, 0, memory_order_relaxed);
    atomic_store_explicit(&xplayer->last_allocation_update_key,
                          UINT64_MAX, memory_order_relaxed);
    atomic_store_explicit(&xplayer->last_allocation_buffer_msec,
                          UINT64_MAX, memory_order_relaxed);
    atomic_store_explicit(&xplayer->qoe_allocation_version,
                          0, memory_order_relaxed);
    atomic_store_explicit(&xplayer->avg_response_header_rtt_usec,
                          0, memory_order_relaxed);
    atomic_store_explicit(&xplayer->retry_thread_started, 0, memory_order_relaxed);
    atomic_store_explicit(&xplayer->retry_thread_stop, 0, memory_order_relaxed);
    atomic_store_explicit(&xplayer->idle_start_ts, 0, memory_order_relaxed);
    atomic_store_explicit(&xplayer->idle_time_usec, 0, memory_order_relaxed);
    xplayer->task_finish_total_sec = 0.0;
    xplayer->task_finish_count = 0;
    atomic_store_explicit(&xplayer->abr_error_sum_milli, 0,
                          memory_order_relaxed);
    atomic_store_explicit(&xplayer->abr_error_count, 0,
                          memory_order_relaxed);
    atomic_store_explicit(&xplayer->abr_error_stored, 0,
                          memory_order_relaxed);
    atomic_store_explicit(&xplayer->abr_sample_bw_sum_centi, 0,
                          memory_order_relaxed);
    atomic_store_explicit(&xplayer->abr_sample_count, 0,
                          memory_order_relaxed);
    atomic_store_explicit(&xplayer->abr_est_bw_sum_centi, 0,
                          memory_order_relaxed);
    atomic_store_explicit(&xplayer->abr_est_count, 0,
                          memory_order_relaxed);
    atomic_store_explicit(&xplayer->smdp_cost_total_usec, 0,
                          memory_order_relaxed);
    atomic_store_explicit(&xplayer->smdp_run_count, 0,
                          memory_order_relaxed);
    xqc_request_queue_init(&xplayer->request_queue, MAX_QUEUE_SIZE);
    xqc_allocation_async_init(&xplayer->alloc_async, xplayer,
                              xplayer->video_bw_allocation);
    xqc_allocation_async_set_done_callback(
        &xplayer->alloc_async,
        xqc_player_on_allocation_updated,
        NULL);
    if (xqc_player_load_abr_decision_trace(
            xplayer, xplayer->config.abr_decision_trace_path) < 0)
    {
        xqc_player_destroy(xplayer);
        return NULL;
    }

    xplayer->abr = (xqc_abr_ctx_t *)calloc(1, sizeof(xqc_abr_ctx_t));
    if (!xplayer->abr) {
        LOGE("Main", "alloc abr failed");
        xqc_player_destroy(xplayer);
        return NULL;
    }
    xqc_abr_bw_estimator_init(&xplayer->abr->bw_estimator);

    xplayer->downloader = xqc_player_downloader_create(xplayer, args);
    if (!xplayer->downloader) {
        LOGE("Main", "XPlayer create downloader failed");
        xqc_player_destroy(xplayer);
        return NULL;
    }

    for (int i = 0; i < VIDEO_SIZE; ++i) {
        xqc_video_ctx_t *video_ctx =
            (xqc_video_ctx_t *)calloc(1, sizeof(xqc_video_ctx_t));
        if (!video_ctx) {
            LOGE("Main", "alloc video_ctx[%d] failed", i);
            xqc_player_destroy(xplayer);
            return NULL;
        }

        video_ctx->player         = xplayer;
        video_ctx->consumed_index = -1;
        xplayer->videos[i]        = video_ctx;
    }

    return xplayer;
}

int
xqc_player_mpd_init(xqc_player_ctx_t *xplayer)
{
    if (!xplayer) {
        LOGE("MPD", "xplayer is NULL");
        return -1;
    }

    xqc_downloader_request_t mpd_req;
    memset(&mpd_req, 0, sizeof(mpd_req));

    mpd_req.method        = "GET";
    mpd_req.url           = xplayer->base_url;
    mpd_req.headers       = NULL;
    mpd_req.headers_count = 0;
    mpd_req.request_type  = MPD_FILE;

    if (xqc_player_buffer_init(&xplayer->init_buffer,
                               MAX_BUF_SIZE * sizeof(uint8_t)) < 0)
    {
        LOGE("MPD", "Init buffer failed");
        return -1;
    }

    if (xqc_downloader_send(xplayer->downloader, &mpd_req, NULL) < 0) {
        LOGE("Main", "Downloader send failed");
        xqc_player_buffer_destroy(&xplayer->init_buffer);
        return -1;
    }

    return xqc_downloader_run(xplayer->downloader);
}

int
xqc_player_video_init(xqc_player_ctx_t *xplayer)
{
    if (!xplayer || !xplayer->mpd) {
        LOGE("Video Init", "xplayer or mpd is NULL");
        return -1;
    }

    xqc_video_ctx_t *video_ctx = xplayer->videos[0];
    if (!video_ctx) {
        LOGE("Video Init", "videos[0] is NULL");
        return -1;
    }

    xqc_mpd_adaptation_set_t *adaptation_set =
        xqc_mpd_video_adaptation_set(xplayer->mpd);
    if (!adaptation_set) {
        LOGE("Video Init", "video adaptation set not found");
        return -1;
    }

    video_ctx->rep_count = adaptation_set->representation_count;

    size_t init_s, init_e, index_s, index_e;

    for (int i = 0; i < video_ctx->rep_count; ++i) {
        xqc_mpd_representation_t *rep = &adaptation_set->representations[i];

        xplayer->abr->bitrates[i] = (double)rep->bandwidth / 1000.0;
        xplayer->abr->bitrate_nums++;

        if (xqc_player_buffer_init(&rep->init_buffer,
                                   MAX_BUF_SIZE * sizeof(uint8_t)) < 0)
        {
            LOGE("Video Init", "Init buffer failed (rep=%d)", i);
            for (int j = 0; j < i; ++j) {
                xqc_player_buffer_destroy(
                    &adaptation_set->representations[j].init_buffer);
            }
            return -1;
        }

        xqc_downloader_request_t init_req;
        char url_buf[URL_LEN]   = {0};
        char range_buf[URL_LEN] = {0};

        strncpy(url_buf, xplayer->base_url, URL_LEN - 1);
        if (xqc_replace_path(url_buf, URL_LEN, rep->base_url) != 0) {
            LOGE("Video Init", "replace path failed");
            xqc_player_buffer_destroy(&rep->init_buffer);
            for (int j = 0; j < i; ++j) {
                xqc_player_buffer_destroy(
                    &adaptation_set->representations[j].init_buffer);
            }
            return -1;
        }

        if (sscanf(rep->init_chunk,  "%zu-%zu", &init_s,  &init_e) != 2 ||
            sscanf(rep->index_chunk, "%zu-%zu", &index_s, &index_e) != 2)
        {
            LOGE("Meta", "DASH bad MPD_FILE chunk format");
            xqc_player_buffer_destroy(&rep->init_buffer);
            for (int j = 0; j < i; ++j) {
                xqc_player_buffer_destroy(
                    &adaptation_set->representations[j].init_buffer);
            }
            return -1;
        }

        snprintf(range_buf, URL_LEN, "bytes=%zu-%zu", init_s, index_e);

        xqc_downloader_header_t headers[] = {
            { "range", range_buf }
        };
        size_t header_cnt = sizeof(headers) / sizeof(headers[0]);

        memset(&init_req, 0, sizeof(init_req));
        init_req.method        = "GET";
        init_req.url           = url_buf;
        init_req.headers       = headers;
        init_req.headers_count = header_cnt;
        init_req.request_type  = VIDEO_INIT;
        init_req.rep_index     = i;

        if (xqc_downloader_send(xplayer->downloader, &init_req, NULL) < 0) {
            LOGE("XPlayer", "Downloader send failed");
            xqc_player_buffer_destroy(&rep->init_buffer);
            for (int j = 0; j < i; ++j) {
                xqc_player_buffer_destroy(
                    &adaptation_set->representations[j].init_buffer);
            }
            return -1;
        }
    }

    return xqc_downloader_run(xplayer->downloader);
}
