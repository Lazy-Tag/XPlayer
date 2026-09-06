#ifndef XQC_MP4_INDEX_H
#define XQC_MP4_INDEX_H

#include "xqc_mp4_common.h"

int xqc_parse_index_chunk(uint64_t idx_end, const uint8_t *sidx_buf,
                          size_t sidx_size, char ***out_chunks,
                          size_t *out_req_cnt);

#endif /* XQC_MP4_INDEX_H */