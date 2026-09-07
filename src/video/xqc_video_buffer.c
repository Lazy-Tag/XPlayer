
#include "xqc_video_buffer.h"

/* Allocate the buffer in one block */
int xqc_player_buffer_init(xqc_player_buffer_t *b, size_t capacity) {
  b->data = malloc(capacity);
  if (!b->data)
    return -1;
  b->cap = capacity;
  atomic_init(&b->head, 0);
  atomic_init(&b->tail, 0);
  return 0;
}

/* Free the allocated memory */
void xqc_player_buffer_destroy(xqc_player_buffer_t *b) {
  if (!b || !b->data) return;
  free(b->data);
  b->data = NULL;
}

/* Write up to len bytes and return the number written (<= len) */
inline size_t xqc_player_buffer_write(xqc_player_buffer_t *b,
                                           const uint8_t *src, size_t len) {
  size_t head = atomic_load_explicit(&b->head, memory_order_relaxed);
  size_t tail = atomic_load_explicit(&b->tail, memory_order_acquire);
  size_t free_space = (tail + b->cap - head - 1) % b->cap;

  if (free_space == 0) {
    return 0; /* Full */
  }
  size_t to_write = (len < free_space ? len : free_space);

  /* Write in two parts: to the end of the buffer, then from the beginning */
  size_t chunk = b->cap - head;
  if (chunk > to_write)
    chunk = to_write;
  memcpy(b->data + head, src, chunk);
  if (to_write > chunk) {
    memcpy(b->data, src + chunk, to_write - chunk);
  }

  size_t new_head = (head + to_write) % b->cap;
  atomic_store_explicit(&b->head, new_head, memory_order_release);
  return to_write;
}

/* Read up to len bytes and return the number read (<= len) */
inline size_t xqc_player_buffer_read(xqc_player_buffer_t *b,
                                          uint8_t *dst, size_t len) {
  size_t tail = atomic_load_explicit(&b->tail, memory_order_relaxed);
  size_t head = atomic_load_explicit(&b->head, memory_order_acquire);
  size_t avail = (head + b->cap - tail) % b->cap;
  if (avail == 0) {
    return 0; /* Empty */
  }
  size_t to_read = (len < avail ? len : avail);

  /* Read in two parts: to the end of the buffer, then from the beginning */
  size_t chunk = b->cap - tail;
  if (chunk > to_read)
    chunk = to_read;
  memcpy(dst, b->data + tail, chunk);
  if (to_read > chunk) {
    memcpy(dst + chunk, b->data, to_read - chunk);
  }

  size_t new_tail = (tail + to_read) % b->cap;
  atomic_store_explicit(&b->tail, new_tail, memory_order_release);
  return to_read;
}