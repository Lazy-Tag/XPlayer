#ifndef XQC_MP4_FRAG_H
#define XQC_MP4_FRAG_H

#include "xqc_mp4_common.h"

struct xqc_box_s;
typedef struct xqc_box_s xqc_box_t;

typedef struct {
  uint64_t size;
} xqc_ref_t;

typedef struct xqc_trex_s {
  uint32_t def_dur;
  uint32_t def_size;
  uint32_t def_flags;
} xqc_trex_t;

typedef struct xqc_frag_sample_s {
  uint32_t dur;
  uint32_t size;
} xqc_frag_sample_t;

/* Information for one frame */
typedef struct xqc_frame_info_s {
  double start; /* Start time in seconds */
  double dur;   /* Duration in seconds */
  size_t bytes; /* Size in bytes */
  double kbps;  /* Bitrate in kbit/s */
} xqc_frame_info_t;

/* All frames in one chunk */
typedef struct xqc_chunk_info_s {
  uint32_t          frame_count;
  xqc_frame_info_t *frames;

  size_t            data_offset;
  size_t            first_frame_end;
  double            duration;
  double            buffered_time;
} xqc_chunk_info_t;

/* ---------- API ---------- */
xqc_chunk_info_t *xqc_mp4_get_chunk_info(xqc_box_t *root,
                                         const uint8_t *chunk_buf,
                                         size_t chunk_len, size_t *moov_size,
                                         double *dur_time);

#endif /* XQC_MP4_FRAG_H */
