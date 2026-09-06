#ifndef XPLAYER_REQUEST_H
#define XPLAYER_REQUEST_H

#include "xplayer_util.h"
#include "xplayer_types.h"
#include "xqc_downloader.h"

void xqc_player_on_response_body(xqc_downloader_t *dl,
                                 xqc_downloader_request_t *req,
                                 const uint8_t *data,
                                 size_t len,
                                 void *user_ctx,
                                 uint8_t *fin);
void xqc_player_on_response_complete(xqc_downloader_t *dl,
                                     const xqc_downloader_request_t *req,
                                     int error_code,
                                     const xqc_downloader_stats_t *stats,
                                     void *user_ctx);
void xqc_player_on_response_header(xqc_downloader_t *dl,
                                   const xqc_downloader_request_t *req,
                                   const xqc_downloader_resp_headers_t *headers,
                                   void *user_ctx);
void xqc_player_qoe_update(size_t total_bandwidth, void *user_ctx);
void xqc_player_on_allocation_updated(xqc_player_ctx_t *xplayer,
                                      void *user_data);

double xqc_player_refresh_abr_bandwidth(xqc_player_ctx_t *xplayer);
void xqc_player_update_allocation(xqc_player_ctx_t *xplayer);
void xqc_player_update_allocation_on_buffer_drop(xqc_player_ctx_t *xplayer);

int xqc_player_send_pending_chunks(xqc_player_ctx_t *xplayer);
int xqc_player_send_one_pending_chunk(xqc_player_ctx_t *xplayer);
int xqc_player_needs_request_replenish(xqc_player_ctx_t *xplayer);

#endif /* XPLAYER_REQUEST_H */
