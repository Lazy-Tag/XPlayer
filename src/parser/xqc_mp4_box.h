#ifndef XQC_MP4_BOX_H
#define XQC_MP4_BOX_H

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "xqc_mp4_common.h"

#define MOOV_INDEX 1

typedef struct xqc_box_s {
    char type[5];           /* "ftyp" "moov" ... '\0'  */
    uint64_t size;          /* Total size including the header      */
    const uint8_t *payload; /* Raw bytes after the header   */
    size_t payload_size;    /* = size - header_len     */

    struct xqc_box_s **children; /* Child boxes of the container      */
    size_t child_count;
} xqc_box_t;

int  xqc_box_parse_init(const uint8_t *buf, size_t len, xqc_box_t ***roots,
                        size_t *root_cnt);
void xqc_box_free(xqc_box_t **roots, size_t root_cnt);

xqc_box_t *xqc_box_child(xqc_box_t *parent, const char *type);
xqc_box_t *xqc_box_path(xqc_box_t *start, const char **path, int depth);

void dump_tree(xqc_box_t *b, int indent);

#endif /* XQC_MP4_BOX_H */