#ifndef XQC_ALLOCATION_H
#define XQC_ALLOCATION_H

#include "xplayer_types.h"

/* Equal: assign 1/N to each unfinished video with an actual inflight chunk.
 * Multiple inflight chunks of the same video share one video-level allocation.
 * out_Bi has VIDEO_SIZE entries; returns N, or -1 for invalid arguments. */
int xqc_player_allocate_bandwidth_equal(const xqc_player_ctx_t *player,
                                       double *out_Bi);

/* RU: normalize 1/(buffer_s + playlist_distance*chunk_duration_s + epsilon)
 * across unfinished current/future videos with an actual inflight chunk.
 * Multiple inflight chunks of the same video share one video-level allocation.
 * out_Bi has VIDEO_SIZE entries; returns N, or -1 for invalid arguments. */
int xqc_player_allocate_bandwidth_ru(const xqc_player_ctx_t *player,
                                    double *out_Bi);

/**
 * SMDP/MPC allocator (active K is runtime-configured, capacity XQC_FIXED_K):
 *  - event-driven: only at current call time decide B split
 *  - lookahead HORIZON steps with Monte Carlo scenarios
 *
 * @param player         xplayer context
 * @param B_total_bps    total available bandwidth (bits per second)
 * @param out_Bi         per-video bandwidth allocation ratio, VIDEO_SIZE length
 * @param effective_delay_s
 *                       time before this allocation reaches the server
 * @return number of transmitting videos handled
 */
int xqc_player_allocate_bandwidth_smdp(xqc_player_ctx_t *player,
                                      double B_total_bps,
                                      double *out_Bi,
                                      int horizon,
                                      double effective_delay_s);

#endif
