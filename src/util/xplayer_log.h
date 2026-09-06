#ifndef XPLAYER_LOG_H
#define XPLAYER_LOG_H

#include "config.h"

#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

/* ===== ANSI colors ===== */
#define COLOR_RESET    "\033[0m"
#define COLOR_DEBUG    "\033[36m"
#define COLOR_INFO     "\033[32m"
#define COLOR_WARN     "\033[33m"
#define COLOR_ERROR    "\033[31m"
#define COLOR_CONSUMER "\033[94m"

/* ===== Levels ===== */
#define LOG_LEVEL_DEBUG 0
#define LOG_LEVEL_INFO  1
#define LOG_LEVEL_WARN  2
#define LOG_LEVEL_ERROR 3

#ifndef LOG_LEVEL
#ifdef XPLAYER_DEBUG
#define LOG_LEVEL LOG_LEVEL_DEBUG
#else
#define LOG_LEVEL LOG_LEVEL_WARN
#endif
#endif

void xqc_log_set_start_now(void);
uint64_t xqc_log_elapsed_msec(void);
void xqc_log_timestamp(char *buf, size_t len);

static inline int
xqc_log_detail_module_enabled(const char *module)
{
#ifdef XPLAYER_DEBUG
  const char *module_name = module ? module : "";
  if (strncmp(module_name, "SMDP", 4) == 0) {
    return XPLAYER_DEBUG_LOG_SMDP_DETAILS;
  }
  if (strstr(module_name, "ABR") != NULL
      || strstr(module_name, "MPC") != NULL)
  {
    return XPLAYER_DEBUG_LOG_ABR_DETAILS;
  }
  if (strncmp(module_name, "Dashlet", 7) == 0
      || strcmp(module_name, "DeLoad") == 0
      || strcmp(module_name, "Gamora") == 0
      || strcmp(module_name, "Amphi") == 0
      || strcmp(module_name, "Oracle") == 0)
  {
    return XPLAYER_DEBUG_LOG_PRELOAD_DETAILS;
  }
#else
  (void)module;
#endif
  return 1;
}

static inline void
xqc_logf(const char *color, const char *level,
         const char *module, const char *fmt, ...)
{
  const char *level_name = level ? level : "";
  const char *module_name = module ? module : "";
  const char *hdr_color = color;
  if (strcmp(module_name, "Consumer") == 0) {
    if (strcmp(level_name, "WARN") != 0 && strcmp(level_name, "ERROR") != 0) {
      hdr_color = COLOR_CONSUMER;
    }
  }

  char ts[16];
  xqc_log_timestamp(ts, sizeof(ts));
  fprintf(stdout, "%s[%s %s %s]%s ",
          hdr_color, ts, level_name, module_name, COLOR_RESET);

  va_list ap;
  va_start(ap, fmt);
  vfprintf(stdout, fmt, ap);
  va_end(ap);

  fputc('\n', stdout);
}

#define LOGD(module, fmt, ...) \
  do { if (LOG_LEVEL <= LOG_LEVEL_DEBUG \
          && xqc_log_detail_module_enabled(module)) \
    xqc_logf(COLOR_DEBUG, "DEBUG", module, fmt, ##__VA_ARGS__); } while (0)

#define LOGI(module, fmt, ...) \
  do { if (LOG_LEVEL <= LOG_LEVEL_INFO \
          && xqc_log_detail_module_enabled(module)) \
    xqc_logf(COLOR_INFO, "INFO", module, fmt, ##__VA_ARGS__); } while (0)

#define LOG_RESULT(module, fmt, ...) \
  do { xqc_logf(COLOR_INFO, "INFO", module, fmt, ##__VA_ARGS__); } while (0)

#define LOGW(module, fmt, ...) \
  do { if (LOG_LEVEL <= LOG_LEVEL_WARN) \
    xqc_logf(COLOR_WARN, "WARN", module, fmt, ##__VA_ARGS__); } while (0)

#define LOGE(module, fmt, ...) \
  do { if (LOG_LEVEL <= LOG_LEVEL_ERROR) \
    xqc_logf(COLOR_ERROR, "ERROR", module, fmt, ##__VA_ARGS__); } while (0)

#endif /* XPLAYER_LOG_H */
