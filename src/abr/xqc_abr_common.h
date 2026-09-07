#ifndef XQC_ABR_COMMON_H
#define XQC_ABR_COMMON_H

#include "xqc_abr_bandwidth_estimator.h"
#include "xplayer_util.h"
#include "xplayer_types.h"

#define MAX_BITRATES 64

typedef struct xqc_abr_ctx_s {
    double bitrates[MAX_BITRATES];

    xqc_abr_bandwidth_estimator_t bw_estimator;

    double avg_chunk_request_sec;
    int    chunk_finish_samples;

    int bitrate_nums;
    int switches;
} xqc_abr_ctx_t;

/* Default dispatch: call the ABR implementation in player->config.abr_select */
int xqc_abr_select(xqc_player_ctx_t *player);

/* Update the throughput window; return 0 if the sample is skipped */
double xqc_abr_update(xqc_player_ctx_t *player, double last_tp_mbps);
double xqc_abr_update_weighted(xqc_player_ctx_t *player,
                               double last_tp_mbps,
                               double sample_weight);

#endif /* XQC_ABR_COMMON_H */
