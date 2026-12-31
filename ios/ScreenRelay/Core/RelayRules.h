#ifndef RELAY_RULES_H
#define RELAY_RULES_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct { int width; int height; } SRSize;
// Returns the IPv4 address in host byte order, or zero for an invalid session URL.
uint32_t sr_endpoint(const char *text, size_t length, bool publish);
bool sr_key(const char *text, size_t length);
SRSize sr_frame_size(int width, int height, int exif_orientation);
#endif
