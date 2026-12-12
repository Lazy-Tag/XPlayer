#include "xqc_downloader.h"
#include "xplayer_log.h"
#include "xplayer_util.h"
#include <net/if.h>   /* struct ifreq, SO_BINDTODEVICE */
#include <pthread.h>
#include <time.h>
#include <stddef.h>   /* NEW: for offsetof */
#include <src/http3/xqc_h3_request.h>

#include "src/http3/xqc_h3_conn.h"

/* ======================= Internal structures ======================= */

typedef struct {
    char     scheme[8];   /* "http" / "https" */
    char     host[256];   /* Host without a port */
    uint16_t port;        /* For example, 8443 */
    char     path[1024];  /* Path beginning with / */
} xqc_dl_url_t;

/* Forward declarations */
typedef struct xqc_dl_stream_s xqc_dl_stream_t;
typedef struct xqc_dl_task_s xqc_dl_task_t;

/* Maximum supported paths; increase if needed */
#define XQC_DL_MAX_PATHS 4
#define XPLAYER_TLS_GROUPS "X25519:P-256:P-384:P-521"

typedef struct xqc_dl_path_s {
    int fd;
    struct event *ev_socket;

    struct sockaddr_storage local_addr;
    socklen_t               local_addrlen;

    uint64_t path_id;
    uint64_t last_sock_op_time;
    int      is_active;
} xqc_dl_path_t;

struct xqc_downloader_s {
    /* libevent */
    struct event_base *eb;
    struct event      *ev_engine;
    struct event      *ev_wakeup;
    int                wake_pipe[2];
    int                log_fd;

    /* paths */
    xqc_dl_path_t paths[XQC_DL_MAX_PATHS];
    int           total_path_cnt;
    int           active_path_cnt;

    /* Remote address shared by all paths */
    struct sockaddr_storage peer_addr;
    socklen_t               peer_addrlen;

    /* XQUIC engine and connection */
    xqc_engine_t *engine;
    xqc_h3_conn_t *h3_conn;
    xqc_cid_t     cid;

    /* Base URL taken from the first request */
    xqc_dl_url_t base_url;

    /* Callbacks and application context */
    xqc_downloader_callbacks_t cbs;
    void *user_ctx;

    /* Number of in-flight requests */
    int inflight;
    int break_on_idle;
    xqc_dl_stream_t *active_streams;

    pthread_mutex_t task_lock;
    int             task_lock_inited;
    uint64_t transport_bw_bps; /* transport-owned estimate, protected by task_lock */
    int transport_bw_valid;
    uint64_t reorder_blocked_bytes; /* protected by task_lock */
    xqc_dl_task_t  *task_head;
    xqc_dl_task_t  *task_tail;

    /* Whether the connection is closed */
    int closed;

    /* Connection settings, including net_cfg.iflist */
    xqc_player_client_args_t *args;
};

static void
xqc_dl_publish_reorder_blocked_bytes(xqc_downloader_t *dl)
{
    uint64_t bytes = xqc_conn_get_reorder_blocked_bytes(
        dl->h3_conn ? dl->h3_conn->conn : NULL);
    pthread_mutex_lock(&dl->task_lock);
    dl->reorder_blocked_bytes = bytes;
    pthread_mutex_unlock(&dl->task_lock);
}

uint64_t
xqc_downloader_get_reorder_blocked_bytes(xqc_downloader_t *dl)
{
    if (!dl) return 0;
    pthread_mutex_lock(&dl->task_lock);
    uint64_t bytes = dl->reorder_blocked_bytes;
    pthread_mutex_unlock(&dl->task_lock);
    return bytes;
}

static int
xqc_dl_owd_measurement_enabled(void)
{
    const char *value = getenv("XQC_OWD_MEASUREMENT");
    return value != NULL && value[0] != '\0' && strcmp(value, "0") != 0;
}

static void
xqc_dl_write_xquic_log(xqc_log_level_t lvl, const void *buf, size_t size,
    void *engine_user_data)
{
    (void)lvl;
    xqc_downloader_t *dl = engine_user_data;
    if (!dl || dl->log_fd < 0 || !buf) {
        return;
    }

    const unsigned char *pos = buf;
    size_t remaining = size;
    while (remaining > 0) {
        ssize_t written = write(dl->log_fd, pos, remaining);
        if (written > 0) {
            pos += written;
            remaining -= (size_t)written;
            continue;
        }
        if (written < 0 && errno == EINTR) {
            continue;
        }
        return;
    }
    ssize_t newline_written = write(dl->log_fd, "\n", 1);
    (void)newline_written;
}

/* Internal state for one stream per request */
struct xqc_dl_stream_s {
    xqc_downloader_t *dl;

    xqc_h3_request_t   *h3_request;
    xqc_http_headers_t  h3_hdrs;
    xqc_http_header_t  *hdr_buf;
    size_t              hdr_cnt;
    char              **extra_hdr_name_dup;
    char              **extra_hdr_value_dup;
    size_t              extra_hdr_dup_count;

    char   *authority_dup;  /* Heap-allocated copy of "host:port" */

    int      hdr_sent;
    uint8_t  recv_fin;
    uint64_t start_time; /* xqc_now() */

    /* Request descriptor shared with callbacks */
    xqc_downloader_request_t req;

    /* Local copy for :path */
    char path[1024];

    xqc_dl_stream_t *next_active;
    int              active_linked;
};

static int
xqc_dl_stream_id(xqc_dl_stream_t *s, uint64_t *stream_id)
{
    if (!s || !stream_id || !s->h3_request || !s->h3_request->h3_stream
        || !s->h3_request->h3_stream->stream)
    {
        return -1;
    }

    *stream_id = s->h3_request->h3_stream->stream->stream_id;
    return 0;
}

static void
xqc_dl_stream_free_header_storage(xqc_dl_stream_t *s)
{
    if (!s) return;

    if (s->extra_hdr_name_dup) {
        for (size_t i = 0; i < s->extra_hdr_dup_count; ++i) {
            free(s->extra_hdr_name_dup[i]);
        }
        free(s->extra_hdr_name_dup);
        s->extra_hdr_name_dup = NULL;
    }
    if (s->extra_hdr_value_dup) {
        for (size_t i = 0; i < s->extra_hdr_dup_count; ++i) {
            free(s->extra_hdr_value_dup[i]);
        }
        free(s->extra_hdr_value_dup);
        s->extra_hdr_value_dup = NULL;
    }
    s->extra_hdr_dup_count = 0;

    if (s->hdr_buf) {
        free(s->hdr_buf);
        s->hdr_buf = NULL;
    }

    if (s->authority_dup) {
        free(s->authority_dup);
        s->authority_dup = NULL;
    }
}

struct xqc_dl_task_s {
    xqc_downloader_task_pt task;
    void                 *user_ctx;
    xqc_dl_task_t        *next;
};

typedef struct {
    xqc_downloader_t *dl;
    int video_index;
    int before_chunk;
} xqc_dl_cancel_video_task_t;

/* ======================= Forward declarations ======================= */

static void xqc_dl_engine_event_cb(int fd, short what, void *arg);
static void xqc_dl_socket_read_cb(int fd, short what, void *arg);
static void xqc_dl_wakeup_cb(int fd, short what, void *arg);

static int
xqc_dl_set_nonblocking(int fd)
{
    int flags = fcntl(fd, F_GETFL, 0);
    if (flags < 0) {
        flags = 0;
    }
    return fcntl(fd, F_SETFL, flags | O_NONBLOCK);
}

static void
xqc_dl_free_pending_tasks(xqc_downloader_t *dl)
{
    if (!dl || !dl->task_lock_inited) {
        return;
    }

    pthread_mutex_lock(&dl->task_lock);
    xqc_dl_task_t *task = dl->task_head;
    dl->task_head = NULL;
    dl->task_tail = NULL;
    pthread_mutex_unlock(&dl->task_lock);

    while (task) {
        xqc_dl_task_t *next = task->next;
        free(task);
        task = next;
    }
}

static void
xqc_dl_cleanup_resources(xqc_downloader_t *dl)
{
    if (!dl) {
        return;
    }

    if (dl->engine) {
        xqc_engine_destroy(dl->engine);
        dl->engine = NULL;
    }

    if (dl->log_fd >= 0) {
        close(dl->log_fd);
        dl->log_fd = -1;
    }

    if (dl->ev_engine) {
        event_free(dl->ev_engine);
        dl->ev_engine = NULL;
    }

    if (dl->ev_wakeup) {
        event_del(dl->ev_wakeup);
        event_free(dl->ev_wakeup);
        dl->ev_wakeup = NULL;
    }

    if (dl->wake_pipe[0] >= 0) {
        close(dl->wake_pipe[0]);
        dl->wake_pipe[0] = -1;
    }
    if (dl->wake_pipe[1] >= 0) {
        close(dl->wake_pipe[1]);
        dl->wake_pipe[1] = -1;
    }

    for (int i = 0; i < dl->total_path_cnt; ++i) {
        xqc_dl_path_t *p = &dl->paths[i];
        if (p->ev_socket) {
            event_del(p->ev_socket);
            event_free(p->ev_socket);
            p->ev_socket = NULL;
        }
        if (p->fd >= 0) {
            close(p->fd);
            p->fd = -1;
        }
    }
    dl->total_path_cnt = 0;
    dl->active_path_cnt = 0;

    if (dl->eb) {
        event_base_free(dl->eb);
        dl->eb = NULL;
    }

    xqc_dl_free_pending_tasks(dl);
    if (dl->task_lock_inited) {
        pthread_mutex_destroy(&dl->task_lock);
        dl->task_lock_inited = 0;
    }
}

static void
xqc_dl_stream_link(xqc_downloader_t *dl, xqc_dl_stream_t *s)
{
    if (!dl || !s || s->active_linked) return;

    s->next_active = dl->active_streams;
    s->active_linked = 1;
    dl->active_streams = s;
}

static void
xqc_dl_stream_unlink(xqc_downloader_t *dl, xqc_dl_stream_t *s)
{
    if (!dl || !s || !s->active_linked) return;

    xqc_dl_stream_t **pp = &dl->active_streams;
    while (*pp) {
        if (*pp == s) {
            *pp = s->next_active;
            s->next_active = NULL;
            s->active_linked = 0;
            return;
        }
        pp = &(*pp)->next_active;
    }

    s->next_active = NULL;
    s->active_linked = 0;
}

static int
xqc_dl_init_wakeup(xqc_downloader_t *dl)
{
    if (!dl || !dl->eb) {
        return -1;
    }

    if (pthread_mutex_init(&dl->task_lock, NULL) != 0) {
        LOGE("DL", "pthread_mutex_init task_lock failed");
        return -1;
    }
    dl->task_lock_inited = 1;

    if (pipe(dl->wake_pipe) < 0) {
        LOGE("DL", "pipe wakeup failed: %s", strerror(errno));
        return -1;
    }

    if (xqc_dl_set_nonblocking(dl->wake_pipe[0]) < 0 ||
        xqc_dl_set_nonblocking(dl->wake_pipe[1]) < 0)
    {
        LOGE("DL", "set wakeup pipe nonblocking failed: %s", strerror(errno));
        return -1;
    }

    dl->ev_wakeup = event_new(dl->eb, dl->wake_pipe[0],
                              EV_READ | EV_PERSIST,
                              xqc_dl_wakeup_cb, dl);
    if (!dl->ev_wakeup) {
        LOGE("DL", "event_new wakeup failed");
        return -1;
    }

    if (event_add(dl->ev_wakeup, NULL) < 0) {
        LOGE("DL", "event_add wakeup failed");
        return -1;
    }

    return 0;
}

/* ======================= 0-RTT helpers ======================= */

static int
xqc_dl_read_file_data(unsigned char *buf, size_t max_len, const char *file)
{
    int fd = open(file, O_RDONLY);
    if (fd < 0) {
        return -1;
    }

    ssize_t n = read(fd, buf, max_len);
    close(fd);
    return (int)n;
}

static int
xqc_dl_read_token(unsigned char *token, unsigned token_len)
{
    int fd = open(TOKEN_FILE, O_RDONLY);
    if (fd < 0) {
        return -1;
    }

    ssize_t n = read(fd, token, token_len);
    close(fd);
    return (int)n;
}

/* Load session / tp / token files into args->quic_cfg, as in xqc_player_init_0rtt */
static void
xqc_dl_init_0rtt(xqc_player_client_args_t *args)
{
    int ret;

    /* read session ticket */
    ret = xqc_dl_read_file_data(args->quic_cfg.st,
                                MAX_SESSION_TICKET_LEN,
                                SESSION_TICKET_FILE);
    args->quic_cfg.st_len = ret > 0 ? ret : 0;

    /* read transport params */
    ret = xqc_dl_read_file_data(args->quic_cfg.tp,
                                MAX_TRANSPORT_PARAMS_LEN,
                                TRANSPORT_PARAMS_FILE);
    args->quic_cfg.tp_len = ret > 0 ? ret : 0;

    /* read token */
    ret = xqc_dl_read_token(args->quic_cfg.token, XQC_PLAYER_TOKEN_LEN);
    args->quic_cfg.token_len = ret > 0 ? ret : 0;
}

/* Populate conn_ssl_config with st/tp, as in xqc_player_init_conn_ssl_config */
static void
xqc_dl_init_conn_ssl_config(xqc_conn_ssl_config_t *conn_ssl_config,
                            xqc_player_client_args_t *args)
{
    memset(conn_ssl_config, 0, sizeof(*conn_ssl_config));

    if (args->quic_cfg.st_len < 0 || args->quic_cfg.tp_len < 0) {
        conn_ssl_config->session_ticket_data      = NULL;
        conn_ssl_config->transport_parameter_data = NULL;
    } else {
        conn_ssl_config->session_ticket_data      = args->quic_cfg.st;
        conn_ssl_config->session_ticket_len       = args->quic_cfg.st_len;
        conn_ssl_config->transport_parameter_data = args->quic_cfg.tp;
        conn_ssl_config->transport_parameter_data_len = args->quic_cfg.tp_len;
    }
}

/* ======================= URL parsing helpers ======================= */

static int
xqc_dl_parse_url(const char *url, xqc_dl_url_t *out)
{
    if (!url || !out) return -1;
    memset(out, 0, sizeof(*out));

    const char *p = strstr(url, "://");
    if (!p) {
        LOGE("URL", "bad url (no scheme): %s", url);
        return -1;
    }

    size_t scheme_len = (size_t)(p - url);
    if (scheme_len >= sizeof(out->scheme)) {
        LOGE("URL", "scheme too long");
        return -1;
    }
    memcpy(out->scheme, url, scheme_len);
    out->scheme[scheme_len] = '\0';

    const char *host_begin = p + 3; /* skip "://" */
    const char *path_begin = strchr(host_begin, '/');
    const char *host_end   = path_begin ? path_begin : url + strlen(url);

    /* Parse host:port */
    const char *colon = memchr(host_begin, ':', host_end - host_begin);
    if (colon) {
        size_t host_len = (size_t)(colon - host_begin);
        if (host_len >= sizeof(out->host)) {
            LOGE("URL", "host too long");
            return -1;
        }
        memcpy(out->host, host_begin, host_len);
        out->host[host_len] = '\0';

        char port_str[8] = {0};
        size_t port_len = (size_t)(host_end - colon - 1);
        if (port_len >= sizeof(port_str)) {
            LOGE("URL", "port too long");
            return -1;
        }
        memcpy(port_str, colon + 1, port_len);
        port_str[port_len] = '\0';
        out->port = (uint16_t)atoi(port_str);
    } else {
        size_t host_len = (size_t)(host_end - host_begin);
        if (host_len >= sizeof(out->host)) {
            LOGE("URL", "host too long");
            return -1;
        }
        memcpy(out->host, host_begin, host_len);
        out->host[host_len] = '\0';

        if (strcmp(out->scheme, "https") == 0) {
            out->port = 443;
        } else {
            out->port = 80;
        }
    }

    /* path */
    if (path_begin) {
        size_t path_len = strlen(path_begin);
        if (path_len >= sizeof(out->path)) {
            LOGE("URL", "path too long");
            return -1;
        }
        memcpy(out->path, path_begin, path_len + 1);
    } else {
        strcpy(out->path, "/");
    }

    return 0;
}

/* ======================= UDP sockets and libevent; create sockets using iflist ======================= */

/* Resolve base_url, create a UDP socket, and bind to iflist[path_seq] */
static int
xqc_dl_create_udp_socket(xqc_downloader_t *dl, int path_seq,
                         struct sockaddr_storage *peer,
                         socklen_t *peerlen)
{
    const xqc_dl_url_t *url = &dl->base_url;

    char port_str[8];
    snprintf(port_str, sizeof(port_str), "%u", (unsigned int)url->port);

    struct addrinfo hints, *result = NULL;
    memset(&hints, 0, sizeof(hints));
    hints.ai_family   = AF_UNSPEC;
    hints.ai_socktype = SOCK_DGRAM;
    hints.ai_flags    = 0;
    hints.ai_protocol = 0;

    int rv = getaddrinfo(url->host, port_str, &hints, &result);
    if (rv != 0) {
        LOGE("Socket", "getaddrinfo: %s", gai_strerror(rv));
        return -1;
    }

    int fd = -1;
    struct addrinfo *rp;
    for (rp = result; rp != NULL; rp = rp->ai_next) {
        fd = socket(rp->ai_family, rp->ai_socktype, rp->ai_protocol);
        if (fd == -1) continue;

        int flags = fcntl(fd, F_GETFL, 0);
        if (flags < 0) flags = 0;
        if (fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0) {
            close(fd);
            fd = -1;
            continue;
        }

        int size = 1 * 1024 * 1024;
        setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &size, sizeof(size));
        setsockopt(fd, SOL_SOCKET, SO_SNDBUF, &size, sizeof(size));

        /* Bind to the interface in iflist, as in xqc_player_create_socket */
        if (dl->args && dl->args->net_cfg.ifcnt > 0 &&
            path_seq < dl->args->net_cfg.ifcnt) {
#if !defined(XQC_SYS_WINDOWS)
            struct ifreq ifr;
            memset(&ifr, 0, sizeof(ifr));
            strncpy(ifr.ifr_name,
                    dl->args->net_cfg.iflist[path_seq],
                    sizeof(ifr.ifr_name) - 1);
#if !defined(__APPLE__)
            LOGI("Socket", "fd:%d bind to nic: %s",
                 fd, dl->args->net_cfg.iflist[path_seq]);
            if (setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE,
                           (char *)&ifr, sizeof(ifr)) < 0) {
                LOGE("Socket", "bind to nic error: %d, try sudo/root", errno);
                close(fd);
                fd = -1;
                continue;
            }
#endif
#endif
        }

        memcpy(peer, rp->ai_addr, rp->ai_addrlen);
        *peerlen = rp->ai_addrlen;
        break;
    }

    freeaddrinfo(result);

    if (fd < 0) {
        LOGE("Socket", "failed to create UDP socket");
        return -1;
    }

    return fd;
}

/* Initialize path 0 with path_id=0 and iflist[0] */
static int
xqc_dl_init_first_path(xqc_downloader_t *dl)
{
    memset(dl->paths, 0, sizeof(dl->paths));
    dl->total_path_cnt  = 0;
    dl->active_path_cnt = 0;

    struct sockaddr_storage peer;
    socklen_t peerlen = 0;

    int fd = xqc_dl_create_udp_socket(dl, 0, &peer, &peerlen);
    if (fd < 0) {
        return -1;
    }

    xqc_dl_path_t *p = &dl->paths[0];
    memset(p, 0, sizeof(*p));
    p->fd       = fd;
    p->path_id  = 0;
    p->is_active = 1;
    p->last_sock_op_time = xqc_now();

    p->local_addrlen = sizeof(p->local_addr);
    getsockname(fd, (struct sockaddr *)&p->local_addr, &p->local_addrlen);

    p->ev_socket = event_new(dl->eb, fd,
                             EV_READ | EV_PERSIST,
                             xqc_dl_socket_read_cb, dl);
    if (!p->ev_socket) {
        close(fd);
        p->fd = -1;
        p->is_active = 0;
        return -1;
    }
    event_add(p->ev_socket, NULL);

    dl->peer_addr    = peer;
    dl->peer_addrlen = peerlen;

    dl->total_path_cnt  = 1;
    dl->active_path_cnt = 1;

    LOGI("Path", "first path created id=%" PRIu64 ", fd=%d", p->path_id, p->fd);

    return 0;
}

/* Create subsequent paths using iflist[path_seq], as in xqc_player_init_user_path */
static int
xqc_dl_init_path(xqc_downloader_t *dl, int path_seq, uint64_t path_id)
{
    if (path_seq < 0 || path_seq >= XQC_DL_MAX_PATHS) {
        LOGE("Path", "too many paths, path_seq=%d", path_seq);
        return -1;
    }

    struct sockaddr_storage peer_tmp;
    socklen_t peerlen_tmp = 0;

    int fd = xqc_dl_create_udp_socket(dl, path_seq, &peer_tmp, &peerlen_tmp);
    if (fd < 0) {
        LOGE("Path", "create socket for path %" PRIu64 " failed", path_id);
        return -1;
    }

    xqc_dl_path_t *p = &dl->paths[path_seq];
    memset(p, 0, sizeof(*p));

    p->fd       = fd;
    p->path_id  = path_id;
    p->is_active = 1;
    p->last_sock_op_time = xqc_now();

    p->local_addrlen = sizeof(p->local_addr);
    getsockname(fd, (struct sockaddr *)&p->local_addr, &p->local_addrlen);

    p->ev_socket = event_new(dl->eb, fd,
                             EV_READ | EV_PERSIST,
                             xqc_dl_socket_read_cb, dl);
    if (!p->ev_socket) {
        close(fd);
        p->fd = -1;
        p->is_active = 0;
        return -1;
    }
    event_add(p->ev_socket, NULL);

    if (path_seq >= dl->total_path_cnt) {
        dl->total_path_cnt = path_seq + 1;
    }
    dl->active_path_cnt++;

    LOGI("Path", "path[%d] created id=%" PRIu64 ", fd=%d",
         path_seq, path_id, fd);

    return 0;
}

/* ======================= xquic transport callbacks ======================= */

static void
xqc_dl_set_event_timer(xqc_usec_t wake_after, void *user_data)
{
    xqc_downloader_t *dl = (xqc_downloader_t *)user_data;
    if (!dl || !dl->eb || !dl->ev_engine) return;

    struct timeval tv;
    tv.tv_sec  = (time_t)(wake_after / 1000000);
    tv.tv_usec = (suseconds_t)(wake_after % 1000000);

    evtimer_add(dl->ev_engine, &tv);
}

/* Variant without path_id; defaults to path 0 */
static ssize_t
xqc_dl_write_socket(const unsigned char *buf, size_t size,
                    const struct sockaddr *peer_addr, socklen_t peer_addrlen,
                    void *conn_user_data);

static xqc_dl_path_t *
xqc_dl_find_active_path(xqc_downloader_t *dl, uint64_t path_id)
{
    if (!dl) return NULL;

    for (int i = 0; i < dl->total_path_cnt; ++i) {
        xqc_dl_path_t *path = &dl->paths[i];
        if (path->is_active && path->path_id == path_id) {
            return path;
        }
    }

    return NULL;
}

static xqc_dl_path_t *
xqc_dl_find_any_active_path(xqc_downloader_t *dl)
{
    if (!dl) return NULL;

    for (int i = 0; i < dl->total_path_cnt; ++i) {
        xqc_dl_path_t *path = &dl->paths[i];
        if (path->is_active) {
            return path;
        }
    }

    return NULL;
}

static ssize_t
xqc_dl_write_socket_ex(uint64_t path_id, const unsigned char *buf, size_t size,
                       const struct sockaddr *peer_addr, socklen_t peer_addrlen,
                       void *conn_user_data)
{
    (void)peer_addr;
    (void)peer_addrlen;

    xqc_downloader_t *dl = (xqc_downloader_t *)conn_user_data;
    if (!dl) return XQC_SOCKET_ERROR;

    xqc_dl_path_t *path = xqc_dl_find_active_path(dl, path_id);
    if (!path && path_id != 0) {
        path = xqc_dl_find_active_path(dl, 0);
    }
    if (!path) {
        path = xqc_dl_find_any_active_path(dl);
    }
    if (!path) {
        LOGE("Path", "no available path for path_id=%" PRIu64, path_id);
        return XQC_SOCKET_ERROR;
    }

    ssize_t res;
    do {
        errno = 0;
        res = sendto(path->fd, buf, size, 0,
                     (struct sockaddr *)&dl->peer_addr,
                     dl->peer_addrlen);
        if (res < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                return XQC_SOCKET_EAGAIN;
            }
            LOGE("Send", "sendto error: %s", strerror(errno));
            return XQC_SOCKET_ERROR;
        }
        path->last_sock_op_time = xqc_now();
    } while (res < 0 && errno == EINTR);

    return res;
}

static ssize_t
xqc_dl_write_socket(const unsigned char *buf, size_t size,
                    const struct sockaddr *peer_addr, socklen_t peer_addrlen,
                    void *conn_user_data)
{
    /* Prefer path 0, but fall back to any active path if path 0 was removed. */
    return xqc_dl_write_socket_ex(0, buf, size, peer_addr, peer_addrlen,
                                  conn_user_data);
}

/* ======================= Save session / tp / token ======================= */

static void
xqc_dl_save_session_cb(const char *data, size_t data_len, void *conn_user_data)
{
    (void)conn_user_data;

    FILE *fp = fopen(SESSION_TICKET_FILE, "wb");
    if (fp == NULL) {
        LOGE("Session", "Open SESSION_TICKET_FILE failed");
        return;
    }

    int write_size = (int)fwrite(data, 1, data_len, fp);
    if ((size_t)write_size != data_len) {
        LOGE("Session", "Save session ticket error");
        fclose(fp);
        return;
    }

    fclose(fp);
}

static void
xqc_dl_save_tp_cb(const char *data, size_t data_len, void *conn_user_data)
{
    (void)conn_user_data;

    FILE *fp = fopen(TRANSPORT_PARAMS_FILE, "wb");
    if (fp == NULL) {
        LOGE("TP", "Open TRANSPORT_PARAMS_FILE failed");
        return;
    }

    int write_size = (int)fwrite(data, 1, data_len, fp);
    if ((size_t)write_size != data_len) {
        LOGE("TP", "Save transport_params error");
        fclose(fp);
        return;
    }

    fclose(fp);
}

static void
xqc_dl_save_token(const unsigned char *token, uint32_t token_len,
                  void *conn_user_data)
{
    (void)conn_user_data;

    int fd = open(TOKEN_FILE, O_TRUNC | O_CREAT | O_WRONLY, 0666);
    if (fd < 0) {
        LOGE("Token", "Open TOKEN_FILE failed, errno=%d", errno);
        return;
    }

    ssize_t n = write(fd, token, token_len);
    if (n < 0 || (uint32_t)n < token_len) {
        LOGE("Token", "Write TOKEN_FILE failed, n=%zd, token_len=%u", n, token_len);
        close(fd);
        return;
    }

    close(fd);
}

static void
xqc_dl_conn_update_cid_notify(xqc_connection_t *conn,
                              const xqc_cid_t *retire_cid,
                              const xqc_cid_t *new_cid,
                              void *user_data)
{
    (void)conn;
    (void)retire_cid;
    xqc_downloader_t *dl = (xqc_downloader_t *)user_data;
    if (dl && new_cid) {
        memcpy(&dl->cid, new_cid, sizeof(*new_cid));
    }
}

/* ready_to_create_path_notify: apply XPlayer's multipath and iflist limits */
static void
xqc_dl_ready_to_create_path_notify(const xqc_cid_t *cid, void *conn_user_data)
{
    (void)cid;
    xqc_downloader_t *dl = (xqc_downloader_t *)conn_user_data;
    if (!dl || !dl->engine) return;

    int ifcnt = dl->args ? dl->args->net_cfg.ifcnt : 0;
    uint32_t init_max_path_id = dl->args ? dl->args->quic_cfg.init_max_path_id : XQC_DL_MAX_PATHS;

    /* Limit path count to XQC_DL_MAX_PATHS, ifcnt, and init_max_path_id */
    if (dl->total_path_cnt >= XQC_DL_MAX_PATHS) {
        LOGW("Path", "max path cnt reached (XQC_DL_MAX_PATHS)");
        return;
    }
    if (ifcnt > 0 && dl->total_path_cnt >= ifcnt) {
        LOGW("Path", "max path cnt reached by ifcnt=%d", ifcnt);
        return;
    }
    if (dl->total_path_cnt >= (int)init_max_path_id) {
        LOGW("Path", "max path cnt reached by init_max_path_id=%u", init_max_path_id);
        return;
    }

    uint64_t path_id;
    int backup = 0;

    int ret = xqc_conn_create_path(dl->engine,
                                   XQC_LINK_CELL,   /* Match XPlayer */
                                   &dl->cid,
                                   &path_id,
                                   backup);
    if (ret < 0) {
        LOGE("Path", "xqc_conn_create_path err=%d", ret);
        return;
    }

    /* The new path uses path_seq = total_path_cnt and iflist[path_seq] */
    int path_seq = dl->total_path_cnt;
    if (xqc_dl_init_path(dl, path_seq, path_id) < 0) {
        LOGE("Path", "init extra path failed, close path %" PRIu64, path_id);
        xqc_conn_close_path(dl->engine, &dl->cid, path_id);
        return;
    }

    LOGI("Path", "ready_to_create_path_notify: new path_id=%" PRIu64
                 ", path_seq=%d (if=%s)",
         path_id, path_seq,
         (dl->args && dl->args->net_cfg.ifcnt > path_seq)
             ? dl->args->net_cfg.iflist[path_seq] : "N/A");
}

static void
xqc_dl_path_removed_notify(const xqc_cid_t *cid, uint64_t path_id,
                           void *conn_user_data)
{
    (void)cid;
    xqc_downloader_t *dl = (xqc_downloader_t *)conn_user_data;
    if (!dl) return;

    for (int i = 0; i < dl->total_path_cnt; ++i) {
        xqc_dl_path_t *p = &dl->paths[i];
        if (p->is_active && p->path_id == path_id) {
            p->is_active = 0;
            dl->active_path_cnt--;

            if (p->ev_socket) {
                event_del(p->ev_socket);
                event_free(p->ev_socket);
                p->ev_socket = NULL;
            }
            if (p->fd >= 0) {
                close(p->fd);
                p->fd = -1;
            }

            LOGI("Path", "path[%d] removed, id=%" PRIu64, i, path_id);
            break;
        }
    }
}

/* ======================= H3 connection and request callbacks ======================= */

static void
xqc_dl_h3_conn_handshake_finished(xqc_h3_conn_t *h3_conn, void *user_data)
{
    (void)h3_conn;
    xqc_downloader_t *dl = (xqc_downloader_t *)user_data;
    LOGI("Conn", "handshake finished (downloader=%p)", dl);
}

static void
xqc_dl_h3_conn_qoe_update(xqc_h3_conn_t *h3_conn, void *user_data) {
    xqc_downloader_t *dl = (xqc_downloader_t *)user_data;
    if (!h3_conn) {
        return;
    }

    size_t total_bw = xqc_get_bandwidth(h3_conn->conn);
#if XQC_SMDP_USE_TRANSPORT_BW
    if (dl) {
        uint64_t bps = 0;
        int valid = xqc_conn_get_received_bandwidth(h3_conn->conn, &bps);
        pthread_mutex_lock(&dl->task_lock);
        dl->transport_bw_bps = bps;
        dl->transport_bw_valid = valid;
        pthread_mutex_unlock(&dl->task_lock);
    }
#endif
    if (dl && dl->cbs.qoe_update) {
        dl->cbs.qoe_update(total_bw, dl->user_ctx);
    }
}

int
xqc_downloader_get_transport_bandwidth(xqc_downloader_t *dl, uint64_t *bps)
{
    if (!bps) return 0;
    *bps = 0;
    if (!dl) return 0;
    pthread_mutex_lock(&dl->task_lock);
    int valid = dl->transport_bw_valid;
    *bps = dl->transport_bw_bps;
    pthread_mutex_unlock(&dl->task_lock);
    return valid;
}

uint64_t
xqc_downloader_peek_transport_bandwidth(xqc_downloader_t *dl)
{
    uint64_t bps = 0;
    (void)xqc_downloader_get_transport_bandwidth(dl, &bps);
    return bps;
}

static int
xqc_dl_h3_conn_create_notify(xqc_h3_conn_t *h3_conn,
                             const xqc_cid_t *cid,
                             void *user_data)
{
    xqc_downloader_t *dl = (xqc_downloader_t *)user_data;
    if (dl && cid) {
        memcpy(&dl->cid, cid, sizeof(*cid));
    }
    if (dl) {
        dl->h3_conn = h3_conn;
        pthread_mutex_lock(&dl->task_lock);
        dl->reorder_blocked_bytes = 0;
        dl->transport_bw_bps = 0;
        dl->transport_bw_valid = 0;
        pthread_mutex_unlock(&dl->task_lock);
    }
    LOGD("Conn", "h3 conn created");
    return 0;
}

static int
xqc_dl_h3_conn_close_notify(xqc_h3_conn_t *h3_conn,
                            const xqc_cid_t *cid,
                            void *user_data)
{
    (void)cid;
    xqc_downloader_t *dl = (xqc_downloader_t *)user_data;
    LOGI("Conn", "h3 conn closed");
    if (!dl) {
        return 0;
    }

    if (dl && dl->h3_conn == h3_conn) {
        dl->h3_conn = NULL;
    }
    dl->closed = 1;
    /* With in-flight requests, on_complete breaks the event loop;
       otherwise, break it here as well. */
    if (dl->inflight == 0 && dl->eb && (dl->break_on_idle || dl->closed)) {
        event_base_loopbreak(dl->eb);
    }
    return 0;
}

static int
xqc_dl_h3_request_create_notify(xqc_h3_request_t *h3_request, void *user_data)
{
    (void)h3_request;
    (void)user_data;
    return 0;
}

static int
xqc_dl_h3_request_close_notify(xqc_h3_request_t *h3_request, void *user_data)
{
    (void)h3_request;
    (void)user_data;
    return 0;
}

/* Helper for sending headers */
static int
xqc_dl_h3_request_send(xqc_dl_stream_t *s)
{
    if (!s || !s->h3_request || s->hdr_sent) return 0;

    if (s->start_time == 0) {
        s->start_time = xqc_now();
    }

    ssize_t ret = xqc_h3_request_send_headers(s->h3_request, &s->h3_hdrs, 1);
    if (ret < 0) {
        LOGE("H3", "send_headers error: %zd", ret);
        return -1;
    }
    s->hdr_sent = 1;
    return 0;
}

static int
xqc_dl_h3_request_write_notify(xqc_h3_request_t *h3_request, void *user_data)
{
    xqc_dl_stream_t *s = (xqc_dl_stream_t *)user_data;
    return xqc_dl_h3_request_send(s);
}

/* Shared stream completion logic; does not free(s) */
static void
xqc_dl_stream_finish(xqc_dl_stream_t *s, int error_code)
{
    if (!s || !s->dl) return;
    xqc_downloader_t *dl = s->dl;

    /* Prevent duplicate completion */
    if (s->recv_fin && s->h3_request == NULL) {
        return;
    }
    xqc_dl_stream_unlink(dl, s);

    xqc_downloader_stats_t stats_data;
    xqc_downloader_stats_t *stats_ptr = NULL;

    if (s->h3_request) {
        xqc_request_stats_t st = xqc_h3_request_get_stats(s->h3_request);
        memset(&stats_data, 0, sizeof(stats_data));
        stats_data.recv_body_size     = st.recv_body_size;
        stats_data.out_of_order_count = st.out_of_order_count;
        stats_data.assembling_delay  = st.assembling_delay;
        stats_data.stream_id = st.stream_id;
        if (s->start_time) {
            double elapsed_ms = (double)(xqc_now() - s->start_time) / 1000.0;
            stats_data.elapsed_sec = elapsed_ms / 1000.0;
        }
        stats_ptr = &stats_data;
    }

    if (dl->cbs.on_response_complete) {
        dl->cbs.on_response_complete(dl, &s->req, error_code, stats_ptr,
                                     dl->user_ctx);
    }

    if (s->h3_request) {
        xqc_h3_request_close(s->h3_request);
        s->h3_request = NULL;
    }

    xqc_dl_stream_free_header_storage(s);

    s->recv_fin = 1;

    dl->inflight--;
    if (dl->inflight <= 0 && dl->eb && dl->break_on_idle) {
        event_base_loopbreak(dl->eb);
    }

    /* Do not free(s) here, to avoid dangling pointers during or after callbacks */
}

/* Read headers and body */
static int
xqc_dl_h3_request_read_notify(xqc_h3_request_t *h3_request,
                              xqc_request_notify_flag_t flag,
                              void *user_data)
{
    xqc_dl_stream_t *s = (xqc_dl_stream_t *)user_data;
    xqc_downloader_t *dl = s->dl;

    unsigned char fin = 0;

    /* Process headers first */
    if (flag & XQC_REQ_NOTIFY_READ_HEADER) {
        xqc_http_headers_t *hdrs = xqc_h3_request_recv_headers(h3_request, &fin);
        if (!hdrs) {
            LOGE("H3", "recv_headers error");
            xqc_dl_stream_finish(s, -1);
            return -1;
        }

        if (s->start_time != 0) {
            uint64_t now = xqc_now();
            if (now >= s->start_time) {
                s->req.response_header_rtt_usec = now - s->start_time;
            }
        }

        if (dl->cbs.on_response_header) {
            size_t n = hdrs->count;
            xqc_downloader_header_view_t *views =
                (xqc_downloader_header_view_t *)alloca(
                    n * sizeof(xqc_downloader_header_view_t));
            for (size_t i = 0; i < n; ++i) {
                views[i].name  = (const char *)hdrs->headers[i].name.iov_base;
                views[i].value = (const char *)hdrs->headers[i].value.iov_base;
            }

            xqc_downloader_resp_headers_t hv;
            hv.headers = views;
            hv.count   = n;

            dl->cbs.on_response_header(dl, &s->req, &hv, dl->user_ctx);
        }

        if (fin) {
            s->recv_fin = 1;
            xqc_dl_stream_finish(s, 0);
            return 0;
        }
    }

    if (!(flag & XQC_REQ_NOTIFY_READ_BODY)) {
        return 0;
    }

    uint8_t buf[4096];
    ssize_t read;
    ssize_t read_sum = 0;

    do {
        read = xqc_h3_request_recv_body(h3_request, buf, sizeof(buf), &fin);
        if (read == -XQC_EAGAIN) {
            break;
        }
        if (read <= 0) {
            continue;
        }

        read_sum += read;

        s->req.recv_len += read;
        if (dl->cbs.on_response_body) {
            dl->cbs.on_response_body(dl, &s->req, buf, (size_t)read,
                                     dl->user_ctx, &fin);
        }

    } while (read > 0 && !fin);

    if (fin) {
        int finish_error = s->req.recv_fin ? XQC_DL_ERR_CANCELLED : 0;
        s->recv_fin = 1;
        xqc_dl_stream_finish(s, finish_error);
    }

    return 0;
}

/* ======================= Engine and socket event callbacks ======================= */

/* Multipath read callback based on xqc_player_socket_read_handler */
static void
xqc_dl_socket_read_cb(int fd, short what, void *arg)
{
    (void)what;
    xqc_downloader_t *dl = (xqc_downloader_t *)arg;
    if (!dl) return;

    xqc_dl_path_t *path = NULL;
    for (int i = 0; i < dl->total_path_cnt; ++i) {
        if (dl->paths[i].is_active && dl->paths[i].fd == fd) {
            path = &dl->paths[i];
            break;
        }
    }
    if (!path) {
        return;
    }

    uint8_t packet_buf[4096];
    struct sockaddr_storage from;
    socklen_t fromlen = sizeof(from);

    ssize_t recv_size;

    do {
        recv_size = recvfrom(fd, packet_buf, sizeof(packet_buf), 0,
                             (struct sockaddr *)&from, &fromlen);
        if (recv_size < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                break;
            }
            LOGE("Recv", "recvfrom error: %s", strerror(errno));
            break;
        }
        if (recv_size == 0) {
            break;
        }

        path->local_addrlen = sizeof(path->local_addr);
        getsockname(fd, (struct sockaddr *)&path->local_addr,
                    &path->local_addrlen);

        uint64_t now = xqc_now();
        path->last_sock_op_time = now;

        if (xqc_engine_packet_process(dl->engine,
                                      packet_buf, recv_size,
                                      (struct sockaddr *)&path->local_addr,
                                      path->local_addrlen,
                                      (struct sockaddr *)&from,
                                      fromlen,
                                      (xqc_msec_t)now,
                                      dl) != XQC_OK) {
            LOGE("Engine", "packet_process error");
        }

    } while (recv_size > 0);

    xqc_engine_finish_recv(dl->engine);
    xqc_dl_publish_reorder_blocked_bytes(dl);
}

static void
xqc_dl_engine_event_cb(int fd, short what, void *arg)
{
    (void)fd;
    (void)what;
    xqc_downloader_t *dl = (xqc_downloader_t *)arg;
    if (!dl || !dl->engine) return;
    xqc_engine_main_logic(dl->engine);
    xqc_dl_publish_reorder_blocked_bytes(dl);
}

static void
xqc_dl_wakeup_cb(int fd, short what, void *arg)
{
    (void)what;
    xqc_downloader_t *dl = (xqc_downloader_t *)arg;
    if (!dl) {
        return;
    }

    uint8_t buf[128];
    for (;;) {
        ssize_t n = read(fd, buf, sizeof(buf));
        if (n > 0) {
            continue;
        }
        if (n < 0 && errno == EINTR) {
            continue;
        }
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            break;
        }
        break;
    }

    pthread_mutex_lock(&dl->task_lock);
    xqc_dl_task_t *tasks = dl->task_head;
    dl->task_head = NULL;
    dl->task_tail = NULL;
    pthread_mutex_unlock(&dl->task_lock);

    while (tasks) {
        xqc_dl_task_t *next = tasks->next;
        if (tasks->task) {
            tasks->task(tasks->user_ctx);
        }
        free(tasks);
        tasks = next;
    }

    if (dl->engine) {
        xqc_engine_main_logic(dl->engine);
        xqc_dl_publish_reorder_blocked_bytes(dl);
    }
}

/* ======================= Engine and H3 context initialization ======================= */

static int
xqc_dl_init_engine(xqc_downloader_t *dl)
{
    xqc_engine_ssl_config_t ssl_conf;
    memset(&ssl_conf, 0, sizeof(ssl_conf));
    ssl_conf.ciphers = XQC_TLS_CIPHERS;
    ssl_conf.groups  = XPLAYER_TLS_GROUPS;

    xqc_engine_callback_t cb;
    memset(&cb, 0, sizeof(cb));
    cb.set_event_timer = xqc_dl_set_event_timer;
    if (dl->log_fd >= 0) {
        cb.log_callbacks.xqc_log_write_err = xqc_dl_write_xquic_log;
        cb.log_callbacks.xqc_log_write_stat = xqc_dl_write_xquic_log;
    }

    xqc_transport_callbacks_t tcb;
    memset(&tcb, 0, sizeof(tcb));
    tcb.write_socket                = xqc_dl_write_socket;
    tcb.write_socket_ex             = xqc_dl_write_socket_ex;
    tcb.save_token                  = xqc_dl_save_token;
    tcb.save_session_cb             = xqc_dl_save_session_cb;
    tcb.save_tp_cb                  = xqc_dl_save_tp_cb;
    tcb.conn_update_cid_notify      = xqc_dl_conn_update_cid_notify;
    tcb.ready_to_create_path_notify = xqc_dl_ready_to_create_path_notify;
    tcb.path_removed_notify         = xqc_dl_path_removed_notify;

    xqc_config_t cfg;
    if (xqc_engine_get_default_config(&cfg, XQC_ENGINE_CLIENT) < 0) {
        LOGE("Engine", "get_default_config failed");
        return -1;
    }
#if defined(XPLAYER_DEBUG) && XPLAYER_DEBUG_LOG_XQUIC_DETAILS
    cfg.cfg_log_level = XQC_LOG_DEBUG;
#else
    cfg.cfg_log_level = XQC_LOG_WARN;
#endif
    if (xqc_dl_owd_measurement_enabled()) {
        cfg.cfg_log_level = XQC_LOG_STATS;
    }

    dl->engine = xqc_engine_create(XQC_ENGINE_CLIENT,
                                   &cfg,
                                   &ssl_conf,
                                   &cb,
                                   &tcb,
                                   dl);
    if (!dl->engine) {
        LOGE("Engine", "xqc_engine_create failed");
        return -1;
    }

    xqc_h3_callbacks_t h3_cbs;
    memset(&h3_cbs, 0, sizeof(h3_cbs));
    h3_cbs.h3c_cbs.h3_conn_create_notify       = xqc_dl_h3_conn_create_notify;
    h3_cbs.h3c_cbs.h3_conn_close_notify        = xqc_dl_h3_conn_close_notify;
    h3_cbs.h3c_cbs.h3_conn_handshake_finished  = xqc_dl_h3_conn_handshake_finished;
    h3_cbs.h3c_cbs.h3_qoe_update               = xqc_dl_h3_conn_qoe_update;
    h3_cbs.h3r_cbs.h3_request_create_notify    = xqc_dl_h3_request_create_notify;
    h3_cbs.h3r_cbs.h3_request_close_notify     = xqc_dl_h3_request_close_notify;
    h3_cbs.h3r_cbs.h3_request_read_notify      = xqc_dl_h3_request_read_notify;
    h3_cbs.h3r_cbs.h3_request_write_notify     = xqc_dl_h3_request_write_notify;

    int ret = xqc_h3_ctx_init(dl->engine, &h3_cbs);
    if (ret != XQC_OK) {
        LOGE("Engine", "xqc_h3_ctx_init error: %d", ret);
        return -1;
    }

    return 0;
}

/* Initialize connection settings following XPlayer */
static void
xqc_player_init_conneciton_settings(xqc_conn_settings_t *settings,
                                    xqc_player_client_args_t *args)
{
    xqc_cong_ctrl_callback_t cong_ctrl = xqc_bbr_cb;
    switch (args->net_cfg.cc) {
    case CC_TYPE_BBR:
        cong_ctrl = xqc_bbr_cb;
        break;

#ifdef XQC_ENABLE_BBR2
    case CC_TYPE_BBR2:
        cong_ctrl = xqc_bbr2_cb;
        break;
#endif

    case CC_TYPE_CUBIC:
        cong_ctrl = xqc_cubic_cb;
        break;
#ifdef XQC_ENABLE_COPA
    case CC_TYPE_COPA:
        cong_ctrl = xqc_copa_cb;
        break;
#endif
#ifdef XQC_ENABLE_RENO
    case CC_TYPE_RENO:
        cong_ctrl = xqc_reno_cb;
        break;
#endif

    default:
        break;
    }

    xqc_scheduler_callback_t sched = xqc_minrtt_scheduler_cb;
    if (strncmp(args->quic_cfg.mp_sched, "minrtt", strlen("minrtt")) == 0) {
        sched = xqc_minrtt_scheduler_cb;
    }
    if (strncmp(args->quic_cfg.mp_sched, "backup", strlen("backup")) == 0) {
        sched = xqc_backup_scheduler_cb;

    } else {
#ifdef XQC_ENABLE_MP_INTEROP
        sched = xqc_interop_scheduler_cb;
#endif
    }

    if (strncmp(args->quic_cfg.mp_sched, "ecf", strlen("ecf")) == 0) {
        sched = xqc_ecf_scheduler_cb;
    }

    if (strncmp(args->quic_cfg.mp_sched, "chorus", strlen("chorus")) == 0) {
        sched = xqc_chorus_scheduler_cb;
    }

    memset(settings, 0, sizeof(xqc_conn_settings_t));
    settings->pacing_on = args->net_cfg.pacing;
    settings->cong_ctrl_callback = cong_ctrl;
    settings->cc_params.customize_on = 1;
    settings->cc_params.init_cwnd = 96;
    settings->so_sndbuf = 1024 * 1024;
    settings->proto_version = XQC_VERSION_V1;
    settings->spurious_loss_detect_on = 1;
    settings->keyupdate_pkt_threshold = args->quic_cfg.keyupdate_pkt_threshold;
    settings->enable_multipath = args->quic_cfg.multipath;
    settings->mp_ack_on_any_path = args->quic_cfg.mp_ack_on_any_path;
    settings->mp_tack = args->quic_cfg.mp_tack;
    settings->mp_ack_schedule = args->quic_cfg.mp_ack_schedule;
    settings->qoe_ack_minrtt_schedule = args->quic_cfg.qoe_ack_minrtt_schedule;
    settings->mp_scheduler_t = args->quic_cfg.mp_scheduler_t;
    settings->scheduler_callback = sched;
    settings->mp_enable_reinjection = args->quic_cfg.reinjection;
    settings->mp_max_recv_window = args->quic_cfg.mp_recv_window;
    settings->reinj_ctl_callback = xqc_deadline_reinj_ctl_cb;
    settings->standby_path_probe_timeout = 1000;
    settings->mp_ping_on = 1;
    settings->is_interop_mode = args->quic_cfg.is_interop_mode;
    settings->max_pkt_out_size = args->quic_cfg.max_pkt_sz;
    settings->adaptive_ack_frequency = 0;
    settings->init_max_path_id = args->quic_cfg.init_max_path_id;
    settings->ack_frequency = 2;
    settings->mp_extension_freq = 5;
    settings->mp_ack_scheduler_params.k = args->quic_cfg.mp_ack_k;
    settings->mp_ack_scheduler_params.delta = 0;
}

/* Establish an H3 connection */
static int
xqc_dl_connect(xqc_downloader_t *dl)
{
    xqc_conn_settings_t conn_settings;
    memset(&conn_settings, 0, sizeof(conn_settings));
    xqc_player_init_conneciton_settings(&conn_settings, dl->args);
    conn_settings.proto_version    = XQC_VERSION_V1;

    xqc_conn_ssl_config_t conn_ssl_conf;
    memset(&conn_ssl_conf, 0, sizeof(conn_ssl_conf));
    conn_ssl_conf.session_ticket_data       = NULL;
    conn_ssl_conf.transport_parameter_data  = NULL;

    char host_for_sni[256];
    strncpy(host_for_sni, dl->base_url.host, sizeof(host_for_sni) - 1);
    host_for_sni[sizeof(host_for_sni) - 1] = '\0';

    const xqc_cid_t *cid = xqc_h3_connect(
        dl->engine,
        &conn_settings,
        NULL, 0,             /* token */
        host_for_sni,
        0,                   /* no 0-RTT */
        &conn_ssl_conf,
        (struct sockaddr *)&dl->peer_addr,
        dl->peer_addrlen,
        dl                  /* user_data */
    );
    if (!cid) {
        LOGE("Conn", "xqc_h3_connect failed");
        return -1;
    }

    memcpy(&dl->cid, cid, sizeof(*cid));

    /* Invoke main_logic once to send the handshake packets */
    xqc_engine_main_logic(dl->engine);
    xqc_dl_publish_reorder_blocked_bytes(dl);

    return 0;
}

/* ======================= Public API ======================= */

xqc_downloader_t *
xqc_downloader_create(xqc_player_client_args_t *args,
                      const xqc_downloader_callbacks_t *cbs,
                      void *user_ctx)
{
    if (!args || !strlen(args->net_cfg.base_url)) {
        LOGE("DL", "create: no request url in args");
        return NULL;
    }

    xqc_downloader_t *dl = (xqc_downloader_t *)calloc(1, sizeof(*dl));
    if (!dl) {
        LOGE("DL", "calloc downloader failed");
        return NULL;
    }

    dl->wake_pipe[0] = -1;
    dl->wake_pipe[1] = -1;
    dl->log_fd = -1;
    dl->break_on_idle = 1;
    dl->args = args;

    dl->log_fd = open("clog.log", O_WRONLY | O_APPEND | O_CREAT, 0644);
    if (dl->log_fd < 0) {
        LOGE("DL", "open clog.log failed: %s", strerror(errno));
        xqc_dl_cleanup_resources(dl);
        free(dl);
        return NULL;
    }

    /* Parse scheme/host/port/path from base_url */
    const char *first_url = args->net_cfg.base_url;
    if (xqc_dl_parse_url(first_url, &dl->base_url) < 0) {
        LOGE("DL", "parse base url failed: %s", first_url);
        xqc_dl_cleanup_resources(dl);
        free(dl);
        return NULL;
    }

    if (cbs) {
        dl->cbs = *cbs;
    }
    dl->user_ctx = user_ctx;

    dl->eb = event_base_new();
    if (!dl->eb) {
        LOGE("DL", "event_base_new failed");
        xqc_dl_cleanup_resources(dl);
        free(dl);
        return NULL;
    }

    if (xqc_dl_init_wakeup(dl) < 0) {
        xqc_dl_cleanup_resources(dl);
        free(dl);
        return NULL;
    }

    /* Initialize the first path (fd, ev_socket, peer_addr) using iflist[0] */
    if (xqc_dl_init_first_path(dl) < 0) {
        xqc_dl_cleanup_resources(dl);
        free(dl);
        return NULL;
    }

    dl->ev_engine = evtimer_new(dl->eb, xqc_dl_engine_event_cb, dl);
    if (!dl->ev_engine) {
        xqc_dl_cleanup_resources(dl);
        free(dl);
        return NULL;
    }

    if (xqc_dl_init_engine(dl) < 0) {
        xqc_dl_cleanup_resources(dl);
        free(dl);
        return NULL;
    }

    if (xqc_dl_connect(dl) < 0) {
        xqc_dl_cleanup_resources(dl);
        free(dl);
        return NULL;
    }

    LOGI("DL", "downloader created for %s://%s:%u, ifcnt=%d",
         dl->base_url.scheme, dl->base_url.host, (unsigned)dl->base_url.port,
         dl->args ? dl->args->net_cfg.ifcnt : 0);

    return dl;
}

int
xqc_downloader_send(xqc_downloader_t *dl,
                    const xqc_downloader_request_t *req,
                    uint64_t *stream_id)
{
    if (!dl || !req || !req->method || !req->url) return -1;

    xqc_dl_url_t u;
    if (xqc_dl_parse_url(req->url, &u) < 0) {
        LOGE("DL", "send: bad url: %s", req->url);
        return -1;
    }

    /* Require host:port to match base_url */
    if (strcmp(u.host, dl->base_url.host) != 0 || u.port != dl->base_url.port) {
        LOGE("DL", "send: host/port mismatch with base_url "
                   "(%s:%u) vs (%s:%u)",
             u.host, (unsigned)u.port,
             dl->base_url.host, (unsigned)dl->base_url.port);
        return -1;
    }

    xqc_dl_stream_t *s = (xqc_dl_stream_t *)calloc(1, sizeof(*s));
    if (!s) {
        LOGE("DL", "calloc stream failed");
        return -1;
    }
    s->dl         = dl;
    s->start_time = 0;
    s->hdr_sent   = 0;
    s->recv_fin   = 0;
    s->authority_dup = NULL;
    s->extra_hdr_name_dup = NULL;
    s->extra_hdr_value_dup = NULL;
    s->extra_hdr_dup_count = 0;

    /* Shallow-copy the request descriptor and its pointers */
    s->req = *req;

    /* Save a copy of the path */
    strncpy(s->path, u.path, sizeof(s->path) - 1);
    s->path[sizeof(s->path) - 1] = '\0';

    size_t extra_count = req->headers ? req->headers_count : 0;
    size_t hdr_cap = 4 + extra_count; /* :method/:scheme/:authority/:path + extra */
    s->hdr_buf = (xqc_http_header_t *)calloc(hdr_cap, sizeof(xqc_http_header_t));
    if (!s->hdr_buf) {
        LOGE("DL", "calloc hdr_buf failed");
        free(s);
        return -1;
    }
    if (extra_count > 0) {
        s->extra_hdr_name_dup =
            (char **)calloc(extra_count, sizeof(char *));
        s->extra_hdr_value_dup =
            (char **)calloc(extra_count, sizeof(char *));
        if (!s->extra_hdr_name_dup || !s->extra_hdr_value_dup) {
            xqc_dl_stream_free_header_storage(s);
            free(s);
            return -1;
        }
        s->extra_hdr_dup_count = extra_count;
    }

    size_t idx = 0;

    /* :method */
    s->hdr_buf[idx].name.iov_base  = (void *)":method";
    s->hdr_buf[idx].name.iov_len   = strlen(":method");
    s->hdr_buf[idx].value.iov_base = (void *)req->method;
    s->hdr_buf[idx].value.iov_len  = strlen(req->method);
    idx++;

    /* :scheme */
    s->hdr_buf[idx].name.iov_base  = (void *)":scheme";
    s->hdr_buf[idx].name.iov_len   = strlen(":scheme");
    s->hdr_buf[idx].value.iov_base = (void *)dl->base_url.scheme;
    s->hdr_buf[idx].value.iov_len  = strlen(dl->base_url.scheme);
    idx++;

    /* :authority  => host:port */
    char authority[300];
    snprintf(authority, sizeof(authority), "%s:%u",
             dl->base_url.host, (unsigned)dl->base_url.port);
    s->authority_dup = strdup(authority);
    if (!s->authority_dup) {
        xqc_dl_stream_free_header_storage(s);
        free(s);
        return -1;
    }
    s->hdr_buf[idx].name.iov_base  = (void *)":authority";
    s->hdr_buf[idx].name.iov_len   = strlen(":authority");
    s->hdr_buf[idx].value.iov_base = (void *)s->authority_dup;
    s->hdr_buf[idx].value.iov_len  = strlen(s->authority_dup);
    idx++;

    /* :path */
    s->hdr_buf[idx].name.iov_base  = (void *)":path";
    s->hdr_buf[idx].name.iov_len   = strlen(":path");
    s->hdr_buf[idx].value.iov_base = (void *)s->path;
    s->hdr_buf[idx].value.iov_len  = strlen(s->path);
    idx++;

    /* Additional request headers */
    for (size_t i = 0; i < extra_count; ++i) {
        s->extra_hdr_name_dup[i] = strdup(req->headers[i].name);
        s->extra_hdr_value_dup[i] = strdup(req->headers[i].value);
        if (!s->extra_hdr_name_dup[i] || !s->extra_hdr_value_dup[i]) {
            xqc_dl_stream_free_header_storage(s);
            free(s);
            return -1;
        }
        s->hdr_buf[idx].name.iov_base  = (void *)s->extra_hdr_name_dup[i];
        s->hdr_buf[idx].name.iov_len   = strlen(s->extra_hdr_name_dup[i]);
        s->hdr_buf[idx].value.iov_base = (void *)s->extra_hdr_value_dup[i];
        s->hdr_buf[idx].value.iov_len  = strlen(s->extra_hdr_value_dup[i]);
        idx++;
    }

    s->hdr_cnt         = idx;
    s->h3_hdrs.count   = s->hdr_cnt;
    s->h3_hdrs.headers = s->hdr_buf;

    xqc_stream_settings_t st;
    memset(&st, 0, sizeof(st));
    st.recv_rate_bytes_per_sec = 0;

    s->h3_request = xqc_h3_request_create(dl->engine, &dl->cid, &st, s);
    s->req.h3_request = s->h3_request;

    if (!s->h3_request) {
        LOGE("DL", "xqc_h3_request_create failed");
        xqc_dl_stream_free_header_storage(s);
        free(s);
        return -1;
    }

    if (stream_id) {
        *stream_id = s->h3_request->h3_stream->stream->stream_id;
    }

    if (xqc_dl_h3_request_send(s) < 0) {
        LOGE("DL", "send_headers failed");
        xqc_h3_request_close(s->h3_request);
        xqc_dl_stream_free_header_storage(s);
        free(s);
        return -1;
    }

    xqc_dl_stream_link(dl, s);
    dl->inflight++;
    return 0;
}

static void
xqc_dl_cancel_video_task(void *user_ctx)
{
    xqc_dl_cancel_video_task_t *ctx =
        (xqc_dl_cancel_video_task_t *)user_ctx;
    if (!ctx) return;

    xqc_downloader_t *dl = ctx->dl;
    int video_index = ctx->video_index;
    int before_chunk = ctx->before_chunk;
    free(ctx);

    if (!dl) return;

    int cancelled = 0;
    xqc_dl_stream_t *s = dl->active_streams;
    while (s) {
        xqc_dl_stream_t *next = s->next_active;
        if (s->req.request_type == VIDEO_CHUNK
            && s->req.video_index == video_index
            && (before_chunk < 0 || s->req.chunk_index < before_chunk)
            && s->h3_request != NULL
            && !s->recv_fin)
        {
            uint64_t sid;
            if (xqc_dl_stream_id(s, &sid) == 0) {
                LOGI("DL", "cancel video request: video=%d chunk=%d stream=%" PRIu64,
                     video_index, s->req.chunk_index, sid);
            } else {
                LOGI("DL", "cancel video request: video=%d chunk=%d stream=unknown",
                     video_index, s->req.chunk_index);
            }
            xqc_dl_stream_finish(s, XQC_DL_ERR_CANCELLED);
            cancelled++;
        }
        s = next;
    }

    if (cancelled > 0 && dl->engine) {
        xqc_engine_main_logic(dl->engine);
        xqc_dl_publish_reorder_blocked_bytes(dl);
    }
}

int
xqc_downloader_cancel_video(xqc_downloader_t *dl, int video_index)
{
    if (!dl || video_index < 0) return -1;

    xqc_dl_cancel_video_task_t *ctx =
        (xqc_dl_cancel_video_task_t *)calloc(1, sizeof(*ctx));
    if (!ctx) return -1;

    ctx->dl = dl;
    ctx->video_index = video_index;
    ctx->before_chunk = -1;

    if (xqc_downloader_post(dl, xqc_dl_cancel_video_task, ctx) < 0) {
        free(ctx);
        return -1;
    }

    return 0;
}

int
xqc_downloader_cancel_video_before_chunk(xqc_downloader_t *dl,
                                         int video_index,
                                         int before_chunk)
{
    if (!dl || video_index < 0 || before_chunk < 0) return -1;

    xqc_dl_cancel_video_task_t *ctx =
        (xqc_dl_cancel_video_task_t *)calloc(1, sizeof(*ctx));
    if (!ctx) return -1;

    ctx->dl = dl;
    ctx->video_index = video_index;
    ctx->before_chunk = before_chunk;

    if (xqc_downloader_post(dl, xqc_dl_cancel_video_task, ctx) < 0) {
        free(ctx);
        return -1;
    }

    return 0;
}

int
xqc_downloader_run(xqc_downloader_t *dl)
{
    if (!dl || !dl->eb) return -1;
    return event_base_dispatch(dl->eb);
}

int
xqc_downloader_post(xqc_downloader_t *dl,
                    xqc_downloader_task_pt task,
                    void *user_ctx)
{
    if (!dl || !task || !dl->task_lock_inited || dl->wake_pipe[1] < 0) {
        return -1;
    }

    xqc_dl_task_t *node = (xqc_dl_task_t *)calloc(1, sizeof(*node));
    if (!node) {
        return -1;
    }

    node->task = task;
    node->user_ctx = user_ctx;

    pthread_mutex_lock(&dl->task_lock);
    if (dl->task_tail) {
        dl->task_tail->next = node;
    } else {
        dl->task_head = node;
    }
    dl->task_tail = node;
    pthread_mutex_unlock(&dl->task_lock);

    uint8_t wake = 1;
    for (;;) {
        ssize_t n = write(dl->wake_pipe[1], &wake, sizeof(wake));
        if (n == (ssize_t)sizeof(wake)) {
            break;
        }
        if (n < 0 && errno == EINTR) {
            continue;
        }
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            break;
        }
        return -1;
    }

    return 0;
}

void
xqc_downloader_set_break_on_idle(xqc_downloader_t *dl, int break_on_idle)
{
    if (!dl) {
        return;
    }

    dl->break_on_idle = break_on_idle ? 1 : 0;
}

void
xqc_downloader_update_qoe(xqc_downloader_t *dl,
                          xqc_conn_qoe_state_t qoe_state)
{
    if (!dl || !dl->h3_conn) {
        return;
    }

    xqc_h3_conn_update_qoe(dl->h3_conn, qoe_state);
}

void
xqc_downloader_log_qoe_allocation_update(xqc_downloader_t *dl,
                                         uint64_t allocation_version,
                                         xqc_usec_t update_ts)
{
    if (!dl || !dl->h3_conn || !dl->h3_conn->conn) {
        return;
    }

    xqc_log(dl->h3_conn->conn->log, XQC_LOG_REPORT,
            "|[CLIENT QoE Allocation] version=%ui timestamp_us=%ui|",
            allocation_version, update_ts);
}

void
xqc_downloader_destroy(xqc_downloader_t *dl)
{
    if (!dl) return;

    xqc_dl_cleanup_resources(dl);
    free(dl);
}
