#ifndef XQC_REQUEST_QUEUE_H
#define XQC_REQUEST_QUEUE_H

#include <stddef.h>  /* size_t */

#define MAX_QUEUE_SIZE         10

/* Pending request state */
typedef struct {
    int    video_index;
    int    chunk_index;
    int    rep_index;
    int    is_inflight;
    size_t request_size;
    double duration;
    double play_prob;
    size_t first_frame_request_size;
    double first_frame_duration;
    int    first_frame_ready;
} xqc_request_state_t;

/* Queue implemented as a circular array */
typedef struct {
    xqc_request_state_t  *data;    /* Array storing queue elements */
    size_t                capacity; /* Maximum number of elements */
    size_t                head;     /* Head index */
    size_t                tail;     /* Index of the next write position */
    size_t                size;     /* Current number of elements */
} xqc_request_queue_t;

/**
 * Initialize the queue
 * @param q        Queue pointer
 * @param capacity Maximum number of xqc_request_state_t elements
 * @return 0 on success, nonzero on failure
 */
int xqc_request_queue_init(xqc_request_queue_t *q, size_t capacity);

/**
 * Free the queue's internal storage
 */
void xqc_request_queue_destroy(xqc_request_queue_t *q);

/**
 * Check whether the queue is empty
 * @return 1 if empty, 0 otherwise
 */
int xqc_request_queue_is_empty(const xqc_request_queue_t *q);

/**
 * Check whether the queue is full
 * @return 1 if full, 0 otherwise
 */
int xqc_request_queue_is_full(const xqc_request_queue_t *q);

/**
 * Enqueue an element
 * @param q   Queue
 * @param val Element to enqueue, copied by value
 * @return 0 on success, -1 if full or arguments are invalid
 */
int xqc_request_queue_enqueue(xqc_request_queue_t *q,
                              const xqc_request_state_t *val);

/**
 * Dequeue an element
 * @param q   Queue
 * @param out Receives the head element; NULL discards it
 * @return 0 on success, -1 if empty or arguments are invalid
 */
int xqc_request_queue_dequeue(xqc_request_queue_t *q,
                              xqc_request_state_t *out);

/**
 * Remove the element at offset pos from the head, preserving order
 * @param q   Queue
 * @param pos Logical index; 0 is the head
 * @param out Receives the removed element; may be NULL
 * @return 0 on success, -1 for invalid arguments or an out-of-range index
 */
int xqc_request_queue_remove(xqc_request_queue_t *q,
                             size_t pos,
                             xqc_request_state_t *out);

/**
 * Read the head element without removing it
 * @param q   Queue
 * @param out Receives the head element
 * @return 0 on success, -1 if empty or arguments are invalid
 */
int xqc_request_queue_front(const xqc_request_queue_t *q,
                            xqc_request_state_t *out);

#endif /* XQC_REQUEST_QUEUE_H */
