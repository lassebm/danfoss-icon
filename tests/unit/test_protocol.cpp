// Host-side sanity test for protocol.h against known-good reference frames.
// Build & run from the repo root (script/test runs it too):
//   c++ -std=c++17 -Wall -Wextra -Werror -o /tmp/dtest tests/unit/test_protocol.cpp && /tmp/dtest
#include "../../esphome/components/danfoss_icon/protocol.h"
#include <cstdio>
#include <cstring>
#include <vector>

using namespace esphome::danfoss_icon;

static int fails = 0;
static void expect(bool ok, const char *what) {
  printf("[%s] %s\n", ok ? " OK " : "FAIL", what);
  if (!ok)
    fails++;
}

static bool eq(const uint8_t *a, const std::vector<uint8_t> &b, size_t n) {
  return n == b.size() && memcmp(a, b.data(), n) == 0;
}

int main() {
  uint8_t buf[64];

  // READ Room1 (idx 0x31) attr 0x0300 -> 01 0a 01 0c 31 10 03 00 [crc]
  {
    uint16_t ids[] = {0x0300};
    size_t n = build_read(buf, sizeof(buf), 0x31, ids, 1);
    expect(eq(buf, {0x01, 0x0a, 0x01, 0x0c, 0x31, 0x10, 0x03, 0x00, 0x35, 0xde}, n),
           "build_read(0x31, 0x0300) matches reference frame");
  }

  // WRITE Room1 setpoint 0x0509 = 0x0866 -> 01 0c 01 0c 31 01 05 09 08 66 [crc]
  {
    uint8_t val[] = {0x08, 0x66};
    size_t n = build_write(buf, sizeof(buf), 0x31, 0x0509, val, 2);
    bool prefix_ok =
        (n == 12) && eq(buf, {0x01, 0x0c, 0x01, 0x0c, 0x31, 0x01, 0x05, 0x09, 0x08, 0x66, buf[10], buf[11]}, n);
    uint16_t crc = crc16_modbus(buf, 10);
    expect(prefix_ok && buf[10] == (crc & 0xFF) && buf[11] == (crc >> 8),
           "build_write(0x31, 0x0509=0x0866) prefix + valid CRC");
  }

  // PARSE the controller's read reply: 01 09 01 0d 00 09 8a b3 c2  (0x098a = 24.42C)
  {
    std::vector<uint8_t> reply = {0x01, 0x09, 0x01, 0x0d, 0x00, 0x09, 0x8a, 0xb3, 0xc2};
    FrameScan r = scan_frame(reply.data(), reply.size());
    bool ok = r.found && r.start == 0 && r.len == 9 && r.consumed == 9;
    const uint8_t *f = reply.data() + r.start;
    ok = ok && f[3] == DI_CMD_RESPONSE && f[4] == DI_STATUS_OK;
    uint16_t v = ((uint16_t) f[5] << 8) | f[6];  // value bytes, BE
    expect(ok && v == 0x098a, "scan_frame parses 0x0D reply, value 0x098a (24.42C)");
  }

  // Resync past leading junk + a bad-CRC frame, then find the good one.
  {
    std::vector<uint8_t> s = {0xff, 0xaa,                                             // junk
                              0x01, 0x09, 0x01, 0x0d, 0x00, 0x09, 0x8a, 0x00, 0x00,   // bad crc
                              0x01, 0x09, 0x01, 0x0d, 0x00, 0x09, 0x8a, 0xb3, 0xc2};  // good
    FrameScan r1 = scan_frame(s.data(), s.size());
    expect(r1.bad_crc && r1.start == 2, "scan_frame flags bad CRC at first frame");
    size_t off = r1.consumed;
    FrameScan r2 = scan_frame(s.data() + off, s.size() - off);
    expect(r2.found, "scan_frame recovers the good frame after a bad one");
  }

  // format_output_channels: 1-indexed, comma-joined; "none" when empty.
  {
    expect(format_output_channels(0x0000) == "none", "format_output_channels(0) == \"none\"");
    expect(format_output_channels(0x0005) == "#1, #3",  // bits 0 and 2 -> channels 1 and 3
           "format_output_channels(0x0005) == \"#1, #3\"");
    expect(format_output_channels(0x8000) == "#16",  // bit 15 -> channel 16
           "format_output_channels(0x8000) == \"#16\"");
  }

  // build_read / build_write refuse invalid counts and undersized buffers instead of overflowing.
  {
    uint16_t ids[16] = {0x0300};
    expect(build_read(buf, sizeof(buf), 0x31, ids, 0) == 0, "build_read: count 0 rejected");
    expect(build_read(buf, sizeof(buf), 0x31, ids, 16) == 0, "build_read: count 16 rejected");
    expect(build_read(buf, sizeof(buf), 0x31, ids, 15) == 38 && buf[1] == 38 && buf[5] == 0xF0,
           "build_read: count 15 -> 38-byte frame, n2=15");
    expect(build_read(buf, 9, 0x31, ids, 1) == 0 && build_read(buf, 10, 0x31, ids, 1) == 10,
           "build_read: needs exactly 8 + 2*count bytes");
    uint8_t val[2] = {0, 0};
    expect(build_write(buf, 11, 0x31, 0x0509, val, 2) == 0 && build_write(buf, 12, 0x31, 0x0509, val, 2) == 12,
           "build_write: needs exactly 10 + vlen bytes");
  }

  // scan_frame: partial input keeps the tail from the last sync; junk-only input is dropped.
  {
    std::vector<uint8_t> good = {0x01, 0x09, 0x01, 0x0d, 0x00, 0x09, 0x8a, 0xb3, 0xc2};
    std::vector<uint8_t> junk = {0xaa, 0xbb, 0xcc};
    FrameScan r = scan_frame(junk.data(), junk.size());
    expect(!r.found && !r.bad_crc && r.consumed == 3, "scan_frame: junk only -> consume all");

    std::vector<uint8_t> partial = {0xaa, 0x01, 0x09, 0x01};  // shorter than DI_FRAME_MIN after sync
    r = scan_frame(partial.data(), partial.size());
    expect(!r.found && r.consumed == 1, "scan_frame: partial header -> keep from sync");

    std::vector<uint8_t> body(good.begin(), good.end() - 1);  // header present, last CRC byte missing
    body.insert(body.begin(), 0xee);
    r = scan_frame(body.data(), body.size());
    expect(!r.found && !r.bad_crc && r.consumed == 1, "scan_frame: incomplete body -> keep from sync");

    std::vector<uint8_t> bogus = {0x01, 0x02, 0x01, 0x01, 0x01, 0x01, 0x01};  // len 2 < min: not a sync
    bogus.insert(bogus.end(), good.begin(), good.end());
    r = scan_frame(bogus.data(), bogus.size());
    expect(r.found && r.start == 7, "scan_frame: skips a sync byte with a bogus length");

    std::vector<uint8_t> unfixed = {0x01, 0x09, 0x02, 0x0d, 0x00, 0x09, 0x8a, 0xb3, 0xc2};  // byte 2 != 0x01
    r = scan_frame(unfixed.data(), unfixed.size());
    expect(!r.found && !r.bad_crc, "scan_frame: rejects a frame whose fixed byte isn't 0x01");

    std::vector<uint8_t> two = good;
    two.insert(two.end(), good.begin(), good.end());
    r = scan_frame(two.data(), two.size());
    expect(r.found && r.start == 0 && r.consumed == 9, "scan_frame: back-to-back frames, one at a time");
  }

  // Name helpers used in logs and entity states.
  {
    expect(strcmp(status_name(0x00), "OK") == 0 && strcmp(status_name(0x01), "index out of range") == 0 &&
               strcmp(status_name(0x14), "value out of range") == 0 &&
               strcmp(status_name(0x35), "read-only / protected") == 0 && strcmp(status_name(0x1E), "unknown") == 0 &&
               strcmp(status_name(0x10), "unknown") == 0,
           "status_name: reason in the low nibble, and the unknown fallback");
    expect(status_position(0x01) == 0 && status_position(0x14) == 1 && status_position(0x32) == 3,
           "status_position: failing attribute's position in the high nibble");
    expect(strcmp(product_id_name(0x8030), "RTbattery Display (wireless)") == 0 && product_id_name(0x1234) == nullptr,
           "product_id_name: known id and nullptr for unknown");
    expect(product_is_wired(0x8020) && product_is_wired(0x8021) && !product_is_wired(0x8030),
           "product_is_wired: wired RT24V only");
    expect(attr_value_size(0x0300) == 2 && attr_value_size(0x1012) == 13 && attr_value_size(0xBEEF) == 0,
           "attr_value_size: u16, schedule block, unknown");
    expect(strcmp(alarm_code_name(10), "Repeater missing") == 0 && alarm_code_name(6) == nullptr,
           "alarm_code_name: only alarms without an error code");
  }

  // Index ranges: which class an index belongs to, and a room's controller's outputs.
  {
    expect(!is_room(0x30) && is_room(0x31) && is_room(0x5D) && !is_room(0x5E) && !is_room(DI_IDX_LOCAL),
           "is_room: 0x31-0x5D");
    expect(room_controller(0x31) == 1 && room_controller(0x3F) == 1 && room_controller(0x40) == 2 &&
               room_controller(0x5D) == 3,
           "room_controller: 15 rooms each");
    expect(output_base(0x31) == 0x04 && output_base(0x3F) == 0x04 && output_base(0x40) == 0x13 &&
               output_base(0x5D) == 0x22,
           "output_base: first output of the room's own controller");
  }

  // deadline_reached: wrap-safe millis() comparison, including across the 2^32 rollover.
  {
    expect(!deadline_reached(1000, 1500) && deadline_reached(1500, 1500) && deadline_reached(1501, 1500),
           "deadline_reached: before / at / after");
    uint32_t start = 0xFFFFFF00u;     // 256 ms before rollover
    uint32_t deadline = start + 500;  // wraps to 0x000000F4
    expect(!deadline_reached(start, deadline), "deadline_reached: not reached just before rollover");
    expect(!deadline_reached(0xFFFFFFFFu, deadline), "deadline_reached: not reached at 0xFFFFFFFF");
    expect(!deadline_reached(0x000000F3u, deadline), "deadline_reached: not reached 1 ms early after wrap");
    expect(deadline_reached(0x000000F4u, deadline) && deadline_reached(0x00001000u, deadline),
           "deadline_reached: reached after wrap");
  }

  printf(fails ? "\n%d FAIL(s)\n" : "\nall passed\n", fails);
  return fails ? 1 : 0;
}
