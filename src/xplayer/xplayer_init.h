#ifndef XPLAYER_INIT_H
#define XPLAYER_INIT_H

#include "xplayer_types.h"

xqc_player_ctx_t *xqc_player_create(xqc_player_client_args_t *args);
void xqc_player_destroy(xqc_player_ctx_t *xplayer);

int xqc_player_parse_meta(xqc_player_ctx_t *xplayer,
                          xqc_mpd_representation_t *rep);
void xqc_init_videos(xqc_player_ctx_t *xplayer);

int xqc_player_mpd_init(xqc_player_ctx_t *xplayer);
int xqc_player_video_init(xqc_player_ctx_t *xplayer);

#endif /* XPLAYER_INIT_H */
