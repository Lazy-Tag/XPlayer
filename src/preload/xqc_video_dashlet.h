#ifndef XQC_VIDEO_DEMAND_H
#define XQC_VIDEO_DEMAND_H

#include <stdio.h>

#include "xplayer_types.h"

/* ====== Hyper-params ====== */
#define DEMAND_ALPHA        4.0     /* Sigmoid slope */
#define DEMAND_BETA         0.30    /* Sigmoid offset */
#define EFFECT_CHUNK        3.00    /* Utility multiplier for early chunks */
#define EFFECT_DEFAULT      1.00
#define DEMAND_MIN_TAIL_S   3.0     /* Minimum remaining watch time */
#define DEMAND_MAX_TAIL_S   60.0    /* Maximum remaining watch time for stability */
#define EPS_SMALL           1e-9

int xqc_dashlet_rebuild_request_queue(xqc_player_ctx_t *player);
int xqc_preload_select_dashlet(xqc_player_ctx_t *player);

#endif /* XQC_VIDEO_DEMAND_H */
