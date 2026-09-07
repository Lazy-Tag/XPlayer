#include <libxml2/libxml/parser.h>
#include <libxml2/libxml/tree.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "xqc_mpd.h"

void free_mpd(xqc_mpd_ctx_t *mpd) {
  if (!mpd)
    return;
  for (int i = 0; i < mpd->period_count; i++) {
    xqc_mpd_period_t *period = &mpd->periods[i];
    for (int j = 0; j < period->adaptation_set_count; j++) {
      xqc_mpd_adaptation_set_t *aset = &period->adaptation_sets[j];
      if (aset->representations) {
        free(aset->representations);
      }
    }
    if (period->adaptation_sets) {
      free(period->adaptation_sets);
    }
  }
  if (mpd->periods) {
    free(mpd->periods);
  }
  free(mpd);
}

static char *get_node_text(xmlNodePtr node) {
  xmlChar *c = xmlNodeGetContent(node);
  char *s = c ? strdup((char *)c) : NULL;
  xmlFree(c);
  return s;
}

static double parse_frame_rate_value(const char *value) {
  if (!value || !*value) {
    return 0.0;
  }

  char *end = NULL;
  double num = strtod(value, &end);
  if (end == value || num <= 0.0) {
    return 0.0;
  }

  if (*end == '/') {
    char *den_end = NULL;
    double den = strtod(end + 1, &den_end);
    if (den_end == end + 1 || den <= 0.0) {
      return 0.0;
    }
    return num / den;
  }

  return num;
}

static double get_node_frame_rate(xmlNodePtr node) {
  xmlChar *frame_rate = xmlGetProp(node, (const xmlChar *)"frameRate");
  if (!frame_rate) {
    return 0.0;
  }

  double value = parse_frame_rate_value((const char *)frame_rate);
  xmlFree(frame_rate);
  return value;
}

const xqc_mpd_adaptation_set_t *
xqc_mpd_video_adaptation_set_const(const xqc_mpd_ctx_t *mpd) {
  if (!mpd || mpd->period_count <= 0 || !mpd->periods)
    return NULL;

  const xqc_mpd_period_t *period = &mpd->periods[0];
  if (period->adaptation_set_count <= 0 || !period->adaptation_sets)
    return NULL;

  for (int i = 0; i < period->adaptation_set_count; i++) {
    const xqc_mpd_adaptation_set_t *aset = &period->adaptation_sets[i];
    for (int j = 0; j < aset->representation_count; j++) {
      const xqc_mpd_representation_t *rep = &aset->representations[j];
      if (rep->width > 0 || rep->height > 0)
        return aset;
    }
  }

  return &period->adaptation_sets[0];
}

xqc_mpd_adaptation_set_t *
xqc_mpd_video_adaptation_set(xqc_mpd_ctx_t *mpd) {
  return (xqc_mpd_adaptation_set_t *)xqc_mpd_video_adaptation_set_const(mpd);
}

xqc_mpd_ctx_t *parse_mpd(uint8_t *content, size_t content_len) {
  if (content_len == 0) {
    fprintf(stderr, "Error: empty content\n");
    return NULL;
  }
  if (content_len > INT_MAX) {
    fprintf(stderr, "Error: content too large\n");
    return NULL;
  }

  xmlDocPtr doc = xmlReadMemory(content, (int)content_len, NULL, "UTF-8",
                                XML_PARSE_NOERROR | XML_PARSE_NOWARNING);
  if (!doc) {
    fprintf(stderr, "Error: xmlReadMemory failed\n");
    return NULL;
  }

  xmlNodePtr root = xmlDocGetRootElement(doc);
  if (!root || xmlStrcmp(root->name, (const xmlChar *)"MPD") != 0) {
    fprintf(stderr, "Error: no MPD root element\n");
    xmlFreeDoc(doc);
    return NULL;
  }

  xqc_mpd_ctx_t *mpd = (xqc_mpd_ctx_t *)calloc(1, sizeof(xqc_mpd_ctx_t));
  if (!mpd) {
    xmlFreeDoc(doc);
    return NULL;
  }

  xmlChar *duration =
      xmlGetProp(root, (const xmlChar *)"mediaPresentationDuration");
  if (duration) {
    strncpy(mpd->media_presentation_duration, (const char *)duration,
            sizeof(mpd->media_presentation_duration) - 1);
    xmlFree(duration);
  }

  int period_count = 0;
  xmlNode *cur = root->children;
  for (; cur; cur = cur->next) {
    if (cur->type == XML_ELEMENT_NODE &&
        xmlStrcmp(cur->name, (const xmlChar *)"Period") == 0) {
      period_count++;
    }
  }

  mpd->period_count = period_count;
  mpd->periods = calloc(period_count, sizeof(xqc_mpd_period_t));
  if (!mpd->periods) {
    free_mpd(mpd);
    xmlFreeDoc(doc);
    return NULL;
  }

  int pIndex = 0;
  for (cur = root->children; cur; cur = cur->next) {
    if (cur->type != XML_ELEMENT_NODE ||
        xmlStrcmp(cur->name, (const xmlChar *)"Period") != 0)
      continue;

    xqc_mpd_period_t *period = &mpd->periods[pIndex++];
    xmlChar *pid = xmlGetProp(cur, (const xmlChar *)"id");
    if (pid) {
      strncpy(period->id, (const char *)pid, sizeof(period->id) - 1);
      xmlFree(pid);
    }

    int aset_count = 0;
    xmlNode *child = cur->children;
    for (; child; child = child->next) {
      if (child->type == XML_ELEMENT_NODE &&
          xmlStrcmp(child->name, (const xmlChar *)"AdaptationSet") == 0) {
        aset_count++;
      }
    }
    period->adaptation_set_count = aset_count;
    period->adaptation_sets =
        calloc(aset_count, sizeof(xqc_mpd_adaptation_set_t));
    if (!period->adaptation_sets) {
      free_mpd(mpd);
      xmlFreeDoc(doc);
      return NULL;
    }

    int asetIndex = 0;
    for (child = cur->children; child; child = child->next) {
      if (child->type != XML_ELEMENT_NODE ||
          xmlStrcmp(child->name, (const xmlChar *)"AdaptationSet") != 0)
        continue;
      xqc_mpd_adaptation_set_t *aset = &period->adaptation_sets[asetIndex++];
      double aset_frame_rate = get_node_frame_rate(child);
      xmlChar *aid = xmlGetProp(child, (const xmlChar *)"id");
      if (aid) {
        strncpy(aset->id, (const char *)aid, sizeof(aset->id) - 1);
        xmlFree(aid);
      }

      int rep_count = 0;
      xmlNode *rep_node = child->children;
      for (; rep_node; rep_node = rep_node->next) {
        if (rep_node->type == XML_ELEMENT_NODE &&
            xmlStrcmp(rep_node->name, (const xmlChar *)"Representation") == 0)
          rep_count++;
      }
      aset->representation_count = rep_count;
      aset->representations =
          calloc(rep_count, sizeof(xqc_mpd_representation_t));
      if (!aset->representations) {
        free_mpd(mpd);
        xmlFreeDoc(doc);
        return NULL;
      }

      int rep_index = 0;
      for (rep_node = child->children; rep_node; rep_node = rep_node->next) {
        if (rep_node->type != XML_ELEMENT_NODE ||
            xmlStrcmp(rep_node->name, (const xmlChar *)"Representation") != 0)
          continue;
        xqc_mpd_representation_t *rep = &aset->representations[rep_index++];
        rep->frame_rate = aset_frame_rate;
        xmlChar *rid = xmlGetProp(rep_node, (const xmlChar *)"id");
        if (rid) {
          strncpy(rep->id, (const char *)rid, sizeof(rep->id) - 1);
          xmlFree(rid);
        }
        xmlChar *bw = xmlGetProp(rep_node, (const xmlChar *)"bandwidth");
        if (bw) {
          rep->bandwidth = atol((const char *)bw);
          xmlFree(bw);
        }
        xmlChar *codecs = xmlGetProp(rep_node, (const xmlChar *)"codecs");
        if (codecs) {
          strncpy(rep->codecs, (const char *)codecs, sizeof(rep->codecs) - 1);
          xmlFree(codecs);
        }
        xmlChar *mime = xmlGetProp(rep_node, (const xmlChar *)"mimeType");
        if (mime) {
          strncpy(rep->mime_type, (const char *)mime,
                  sizeof(rep->mime_type) - 1);
          xmlFree(mime);
        }
        xmlChar *sar = xmlGetProp(rep_node, (const xmlChar *)"sar");
        if (sar) {
          strncpy(rep->sar, (const char *)sar, sizeof(rep->sar) - 1);
          xmlFree(sar);
        }
        xmlChar *width = xmlGetProp(rep_node, (const xmlChar *)"width");
        if (width) {
          rep->width = atoi((const char *)width);
          xmlFree(width);
        }
        xmlChar *height = xmlGetProp(rep_node, (const xmlChar *)"height");
        if (height) {
          rep->height = atoi((const char *)height);
          xmlFree(height);
        }
        double rep_frame_rate = get_node_frame_rate(rep_node);
        if (rep_frame_rate > 0.0) {
          rep->frame_rate = rep_frame_rate;
        }

        /* Find the BaseURL node */
        xmlNode *child_node = rep_node->children;
        for (; child_node; child_node = child_node->next) {
          if (child_node->type == XML_ELEMENT_NODE) {
            if (xmlStrcmp(child_node->name, (const xmlChar *)"BaseURL") == 0) {
              char *text = get_node_text(child_node);
              if (text) {
                strncpy(rep->base_url, text, sizeof(rep->base_url) - 1);
                free(text);
              }
            } else if (xmlStrcmp(child_node->name,
                                 (const xmlChar *)"SegmentBase") == 0) {
              /* Read SegmentBase attributes */
              xmlChar *indexRange =
                  xmlGetProp(child_node, (const xmlChar *)"indexRange");
              if (indexRange) {
                strncpy(rep->index_chunk, (const char *)indexRange,
                        sizeof(rep->index_chunk) - 1);
                xmlFree(indexRange);
              }
              xmlChar *timescale =
                  xmlGetProp(child_node, (const xmlChar *)"timescale");
              if (timescale) {
                rep->timescale = atoi((const char *)timescale);
                xmlFree(timescale);
              }
              /* Find the Initialization node */
              xmlNode *init_node = child_node->children;
              for (; init_node; init_node = init_node->next) {
                if (init_node->type == XML_ELEMENT_NODE &&
                    xmlStrcmp(init_node->name,
                              (const xmlChar *)"Initialization") == 0) {
                  xmlChar *init_range =
                      xmlGetProp(init_node, (const xmlChar *)"range");
                  if (init_range) {
                    strncpy(rep->init_chunk, (const char *)init_range,
                            sizeof(rep->init_chunk) - 1);
                    xmlFree(init_range);
                  }
                }
              }
            }
          }
        }
      } /* end for Representation */
    }   /* end for AdaptationSet */
  }     /* end for Period */

  xmlFreeDoc(doc);
  return mpd;
}
