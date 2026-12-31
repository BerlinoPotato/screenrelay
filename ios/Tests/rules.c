#include "../ScreenRelay/Core/RelayRules.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static uint32_t endpoint(const char *url, bool publish) {
    return sr_endpoint(url, strlen(url), publish);
}

int main(void) {
    assert(endpoint("http://192.168.0.24:1936/setup/ad9_1-u", false) == 0xc0a80018u);
    assert(endpoint("rtmp://192.168.0.24:1935/live/bb9_1-u", true) == 0xc0a80018u);
    assert(endpoint("http://172.31.8.12:1/setup/z", false) == 0xac1f080cu);
    assert(endpoint("http://10.4.5.6:65535/setup/z", false) == 0x0a040506u);
    assert(endpoint("http://169.254.5.6:123/setup/z", false) == 0xa9fe0506u);
    const char *invalid[] = {
        "https://192.168.0.24:1936/setup/ok", "http://example.net:1936/setup/ok",
        "http://8.8.8.8:1936/setup/ok", "http://127.0.0.1:1936/setup/ok",
        "http://172.32.0.2:1936/setup/ok", "http://224.0.0.2:1936/setup/ok",
        "http://192.168.0.24:1936/setup/%2f", "http://192.168.0.24:1936/setup/a?b",
        "http://192.168.0.24:1936/setup/a#b", "http://192.168.0.24:1936/setup/a/b",
        "http://192.168.0.24:1936/setup/..", "http://192.168.0.24:1936/setup/",
        "http://192.168.0.24:1936/live/a", "http://192.168.0.24:1936@8.8.8.8/setup/a",
        "http://192.168.000.24:1/setup/a", "http://192.168.1.999:1/setup/a",
        "http://192.168.1.2:65536/setup/a", "http://192.168.1.2:0/setup/a",
        "http://192.168.1.2/setup/a", "http://[::1]:1936/setup/a",
        "http://user@192.168.0.24:1936/setup/ok"
    };
    for (size_t i = 0; i < sizeof(invalid)/sizeof(*invalid); i++) assert(!endpoint(invalid[i], false));
    assert(!endpoint("http://192.168.0.24:1936/setup/a", true));
    assert(!endpoint("rtmp://192.168.0.24:1935/setup/a", true));
    const char embedded[] = "http://192.168.0.24:1/setup/a\0hidden";
    assert(!sr_endpoint(embedded, sizeof(embedded)-1, false));
    assert(sr_key("0007", 4));
    assert(!sr_key("007", 3));
    assert(!sr_key("00007", 5));
    assert(!sr_key("0 07", 4));
    assert(!sr_key("00/7", 4));
    SRSize upright = sr_frame_size(1200, 2400, 1);
    assert(upright.width == 640 && upright.height == 1280);
    SRSize rotated = sr_frame_size(1200, 2400, 6);
    assert(rotated.width == 1280 && rotated.height == 640);
    for (int orientation = 1; orientation <= 8; orientation++) {
        SRSize size = sr_frame_size(321, 567, orientation);
        assert(size.width == (orientation < 5 ? 320 : 566));
        assert(size.height == (orientation < 5 ? 566 : 320));
    }
    assert(sr_frame_size(0, 720, 1).width == 0);
    puts("Native sender admission, four-digit keys and frame sizes passed.");
}
