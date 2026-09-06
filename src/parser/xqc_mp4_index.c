#include "xqc_mp4_index.h"

/* 解析 sidx，不变 */
int parse_sidx(const uint8_t *buf, size_t buf_size, int64_t *out_first_offset,
               uint32_t **out_ref_sizes, uint32_t *out_ref_count) {
  const uint8_t *p = buf;
  if (buf_size < 12)
    return -1;

  uint32_t box_sz = xqc_be32(p);
  p += 4;
  if (box_sz > buf_size)
    return -1;
  if (memcmp(p, "sidx", 4) != 0)
    return -1;
  p += 4;

  uint8_t version = *p++;
  p += 3;     /* flags */
  p += 4 + 4; /* reference_ID + timescale */

  if (version == 0) {
    p += 4;
  } else {
    p += 8;
  } /* earliest_presentation_time */
  uint64_t first_offset;
  if (version == 0) {
    first_offset = xqc_be32(p);
    p += 4;
  } else {
    first_offset = xqc_be64(p);
    p += 8;
  }

  p += 2; /* reserved */
  uint32_t ref_count = (p[0] << 8) | (p[1]);
  p += 2;

  uint32_t *sizes = malloc(sizeof(uint32_t) * ref_count);
  if (!sizes)
    return -1;
  for (uint32_t i = 0; i < ref_count; i++) {
    if (p + 12 > buf + box_sz) {
      free(sizes);
      return -1;
    }
    uint32_t entry1 = xqc_be32(p);
    p += 4;
    sizes[i] = entry1 & 0x7FFFFFFF;
    p += 4 + 4; /* skip duration + SAP */
  }

  *out_first_offset = (int64_t)first_offset;
  *out_ref_count = ref_count;
  *out_ref_sizes = sizes;
  return 0;
}

int xqc_parse_index_chunk(uint64_t idx_end, const uint8_t *sidx_buf,
                          size_t sidx_size, char ***out_chunks,
                          size_t *out_req_cnt) {
  int64_t first_offset;
  uint32_t ref_count;
  uint32_t *ref_sizes;
  if (parse_sidx(sidx_buf, sidx_size, &first_offset, &ref_sizes, &ref_count) <
      0) {
    return -1;
  }

  size_t total = ref_count;
  char **chunks = malloc(sizeof(*chunks) * total);
  if (!chunks) {
    free(ref_sizes);
    return -1;
  }

  /* helper buffer */
  char tmp[64];
  uint64_t offset = idx_end + 1 + first_offset;
  for (uint32_t i = 0; i < ref_count; i++) {
    uint64_t b = offset;
    uint64_t e = offset + ref_sizes[i] - 1;

    snprintf(tmp, sizeof(tmp), "bytes=%lu-%lu", b, e);
    chunks[i] = strdup(tmp);
    offset += ref_sizes[i];
  }

  free(ref_sizes);
  *out_chunks = chunks;
  *out_req_cnt = ref_count;
  return 0;
}