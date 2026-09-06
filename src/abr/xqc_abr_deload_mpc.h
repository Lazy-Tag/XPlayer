#ifndef XQC_ABR_DELOAD_MPC_H
#define XQC_ABR_DELOAD_MPC_H

#include "xplayer_types.h"

/* DeLoad MPC：只枚举 request_queue 中已选视频的连续 chunks。 */
int xqc_abr_select_deload_mpc(xqc_player_ctx_t *player);

#endif /* XQC_ABR_DELOAD_MPC_H */
