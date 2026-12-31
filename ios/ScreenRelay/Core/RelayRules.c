#include "RelayRules.h"
#include <string.h>

static bool digit(char ch) { return ch >= '0' && ch <= '9'; }

static bool consume(const char **cursor, const char *end, const char *literal) {
    size_t n = strlen(literal);
    if ((size_t)(end - *cursor) < n || memcmp(*cursor, literal, n)) return false;
    *cursor += n;
    return true;
}

static bool number(const char **cursor, const char *end, unsigned limit, unsigned *result) {
    const char *start = *cursor;
    unsigned value = 0;
    while (*cursor < end && digit(**cursor)) {
        value = value * 10 + (unsigned)(**cursor - '0');
        if (value > limit) return false;
        (*cursor)++;
    }
    if (*cursor == start || (*start == '0' && *cursor - start > 1)) return false;
    *result = value;
    return true;
}

uint32_t sr_endpoint(const char *text, size_t length, bool publish) {
    if (!text || length < 1 || length > 256) return 0;
    const char *cursor = text, *end = text + length;
    if (!consume(&cursor, end, publish ? "rtmp://" : "http://")) return 0;
    unsigned octet[4], port;
    uint32_t address = 0;
    for (int i = 0; i < 4; ++i) {
        if (i && !consume(&cursor, end, ".")) return 0;
        if (!number(&cursor, end, 255, &octet[i])) return 0;
        address = (address << 8) | octet[i];
    }
    bool local = octet[0] == 10 || (octet[0] == 192 && octet[1] == 168) ||
        (octet[0] == 172 && octet[1] >= 16 && octet[1] <= 31) ||
        (octet[0] == 169 && octet[1] == 254);
    if (!local || !consume(&cursor, end, ":") || !number(&cursor, end, 65535, &port) || !port) return 0;
    if (!consume(&cursor, end, publish ? "/live/" : "/setup/") || cursor == end) return 0;
    while (cursor < end) {
        char ch = *cursor++;
        if (!digit(ch) && !(ch >= 'A' && ch <= 'Z') && !(ch >= 'a' && ch <= 'z') &&
            ch != '_' && ch != '-') return 0;
    }
    return address;
}

bool sr_key(const char *text, size_t length) {
    return text && length == 4 && digit(text[0]) && digit(text[1]) && digit(text[2]) && digit(text[3]);
}

SRSize sr_frame_size(int width, int height, int orientation) {
    if (width < 2 || height < 2) return (SRSize){0, 0};
    int longest = width > height ? width : height;
    if (longest > 1280) {
        width = (int)((int64_t)width * 1280 / longest);
        height = (int)((int64_t)height * 1280 / longest);
    }
    width = width < 2 ? 2 : width & ~1;
    height = height < 2 ? 2 : height & ~1;
    return orientation >= 5 && orientation <= 8 ? (SRSize){height, width} : (SRSize){width, height};
}
