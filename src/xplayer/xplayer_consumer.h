#ifndef XPLAYER_CONSUMER_H
#define XPLAYER_CONSUMER_H

#include "xplayer_types.h"

void *xqc_player_consumer_thread(void *arg);
void xqc_player_start_consumer(void *arg);
void xqc_log_qoe(xqc_player_ctx_t *player);

#endif /* XPLAYER_CONSUMER_H */
