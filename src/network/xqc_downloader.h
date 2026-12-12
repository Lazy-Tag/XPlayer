#ifndef XQC_DOWNLOADER_H
#define XQC_DOWNLOADER_H

#include <stddef.h>
#include <stdint.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <inttypes.h>

#include <unistd.h>
#include <fcntl.h>
#include <arpa/inet.h>
#include <netdb.h>
#include <sys/types.h>
#include <sys/socket.h>

#include <event2/event.h>

#include <xquic/xqc_http3.h>

#include "xplayer_types.h"
#include "xqc_args.h"

#define XQC_PLAYER_TOKEN_LEN 8192

/* Cancellation error_code, identifiable in on_complete */
#define XQC_DL_ERR_CANCELLED 1

/* Headers supplied with a request */
typedef struct {
    const char *name;
    const char *value;
} xqc_downloader_header_t;

/* Response header view exposed to callbacks */
typedef struct {
    const char *name;
    const char *value;
} xqc_downloader_header_view_t;

typedef struct {
    const xqc_downloader_header_view_t *headers;
    size_t count;
} xqc_downloader_resp_headers_t;

/* Request descriptor passed to send() and returned in callbacks */
typedef struct {
    const char *method;                      /* e.g. "GET" */
    const char *url;                         /* e.g. "https://host:port/path" */

    const xqc_downloader_header_t *headers;  /* Additional request headers; may be NULL */
    size_t headers_count;                    /* Number of headers; 0 means no additional headers */

    ssize_t recv_len;                        /* Number of body bytes received */
    void   *user_tag;                        /* User pointer returned unchanged */
    xqc_h3_request_t *h3_request;

    xqc_request_type_t request_type;         /* MPD_FILE, VIDEO_CHUNK, etc. */
    int video_index;
    int chunk_index;
    int rep_index;

    uint64_t response_header_rtt_usec;

    int recv_fin;
} xqc_downloader_request_t;

/* Basic request statistics */
typedef struct {
    uint64_t     recv_body_size;
    uint64_t     out_of_order_count;
    double       elapsed_sec;    /* Total request time in seconds */
    const char  *assembling_delay;
    int          stream_id;
} xqc_downloader_stats_t;

/* Callback types */
typedef void (*xqc_downloader_on_header_pt)(
    xqc_downloader_t *dl,
    const xqc_downloader_request_t *req,
    const xqc_downloader_resp_headers_t *headers,
    void *user_ctx);

typedef void (*xqc_downloader_on_body_pt)(
    xqc_downloader_t *dl,
    xqc_downloader_request_t *req,
    const uint8_t *data, size_t len,
    void *user_ctx,
    uint8_t *fin);

typedef void (*xqc_downloader_on_complete_pt)(
    xqc_downloader_t *dl,
    const xqc_downloader_request_t *req,
    int error_code,                                  /* 0 on success, nonzero on error or cancellation */
    const xqc_downloader_stats_t *stats,             /* Statistics may be available on successful completion */
    void *user_ctx);

typedef void (*xqc_downloader_qoe_update_pt)(
    size_t total_bandwidth, void *user_ctx);

typedef void (*xqc_downloader_task_pt)(void *user_ctx);

/* Callback set */
typedef struct {
    xqc_downloader_on_header_pt   on_response_header;
    xqc_downloader_on_body_pt     on_response_body;
    xqc_downloader_on_complete_pt on_response_complete;
    xqc_downloader_qoe_update_pt  qoe_update;
} xqc_downloader_callbacks_t;

xqc_downloader_t *
xqc_downloader_create(xqc_player_client_args_t *args,
                      const xqc_downloader_callbacks_t *cbs,
                      void *user_ctx);

int
xqc_downloader_send(xqc_downloader_t *dl,
                    const xqc_downloader_request_t *req,
                    uint64_t *stream_id);

int
xqc_downloader_cancel_video(xqc_downloader_t *dl, int video_index);

int
xqc_downloader_cancel_video_before_chunk(xqc_downloader_t *dl,
                                         int video_index,
                                         int before_chunk);

int
xqc_downloader_run(xqc_downloader_t *dl);

/* Thread-safe, non-consuming reads of the transport's per-RTT estimate.
 * Timer/ACK callbacks publish snapshots; SMDP reads never change sampling. */
int xqc_downloader_get_transport_bandwidth(xqc_downloader_t *dl, uint64_t *bps);
uint64_t xqc_downloader_peek_transport_bandwidth(xqc_downloader_t *dl);
/* Last completed network-event snapshot, in unique STREAM bytes. */
uint64_t xqc_downloader_get_reorder_blocked_bytes(xqc_downloader_t *dl);

int
xqc_downloader_post(xqc_downloader_t *dl,
                    xqc_downloader_task_pt task,
                    void *user_ctx);

void
xqc_downloader_set_break_on_idle(xqc_downloader_t *dl, int break_on_idle);

void
xqc_downloader_update_qoe(xqc_downloader_t *dl,
                          xqc_conn_qoe_state_t qoe_state);

void
xqc_downloader_log_qoe_allocation_update(xqc_downloader_t *dl,
                                         uint64_t allocation_version,
                                         xqc_usec_t update_ts);

void
xqc_downloader_destroy(xqc_downloader_t *dl);

#endif /* XQC_DOWNLOADER_H */
