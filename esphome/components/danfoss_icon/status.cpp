#include "status.h"
#include "esphome/core/log.h"
#include <cstdio>

namespace esphome {
namespace danfoss_icon {

ESPHOME_LOG_TAG(TAG, "danfoss_icon.status");

static const uint8_t PRIMARY_IDX = 0x01;

void DanfossIconFaults::setup() {
  this->parent_->add_listener(this);
  if (is_room(this->idx_)) {
    this->parent_->add_room(this->idx_);
  } else {
    this->parent_->add_controller(this->idx_);
    if (this->idx_ == PRIMARY_IDX)
      this->parent_->add_slow_attr(DI_IDX_LOCAL, DI_ATTR_ALARM_CODE);
  }
  this->parent_->add_slow_attr(this->idx_, DI_ATTR_ERROR_CODE);
}

void DanfossIconFaults::on_attr(uint8_t idx, uint16_t attr_id, const uint8_t *data, size_t len) {
  if (idx == this->idx_ && attr_id == DI_ATTR_ERROR_CODE && len >= 2) {
    this->code_ = ((uint16_t) data[0] << 8) | data[1];
    this->code_known_ = true;
    this->publish_();
  } else if (this->idx_ == PRIMARY_IDX && idx == DI_IDX_LOCAL && attr_id == DI_ATTR_ALARM_CODE && len >= 1) {
    const char *name = alarm_code_name(data[0]);
    char buf[48] = "";
    if (name != nullptr)
      snprintf(buf, sizeof(buf), "Er%02u: %s", data[0], name);
    this->set_extra(buf);
  }
}

void DanfossIconFaults::set_extra(const std::string &extra) {
  this->extra_ = extra;
  this->publish_();
}

void DanfossIconFaults::publish_() {
  if (!this->code_known_)
    return;
  // Which bits are a problem. Not the 0x0001 "errors present" summary, and for a room not 0x0200
  // either: the thermostat raises that on a low battery, which the Battery sensor already shows.
  uint16_t mask = is_room(this->idx_) ? 0x0D00u : 0xFF02u;
  bool problem = (this->code_ & mask) != 0 || !this->extra_.empty();
  static const struct {
    uint16_t mask;
    const char *name;
  } ROOM_BITS[] = {
      {0x0100, "Thermostat missing"},
      {0x0200, "RT touch error"},
      {0x0400, "Floor sensor short circuit"},
      {0x0800, "Floor sensor disconnected"},
  };
  static const struct {
    uint16_t mask;
    const char *name;
  } CONTROLLER_BITS[] = {
      {0x0100, "Expansion board missing"},        {0x0200, "Radio module missing"},
      {0x0400, "Command module missing"},         {0x0800, "Primary controller missing"},
      {0x1000, "Secondary controller 1 missing"}, {0x2000, "Secondary controller 2 missing"},
      {0x4000, "Pt1000 short circuit"},           {0x8000, "Pt1000 open circuit"},
  };
  std::string text;
  auto add = [&text](const std::string &fault) {
    if (!text.empty())
      text += ", ";
    text += fault;
  };
  if (is_room(this->idx_)) {
    for (const auto &b : ROOM_BITS)
      if (this->code_ & b.mask)
        add(b.name);
  } else {
    // These set their high-byte bit AND the 0x0001 summary bit (expansion = 0x0101, ... Pt1000 open =
    // 0x8001), so test for both. That avoids matching the output fault: 0x0102, without 0x0001.
    for (const auto &b : CONTROLLER_BITS)
      if ((this->code_ & (b.mask | 0x0001u)) == (b.mask | 0x0001u))
        add(b.name);
    if (this->code_ & 0x0002)
      add("Output error");
  }
  if (!this->extra_.empty())
    add(this->extra_);
  if (text.empty())
    text = "OK";

  // Publish only on change (see sensor.cpp). The text first: it is there when the alarm triggers.
  if (!this->fault_sensor_->has_state() || this->fault_sensor_->state != text)
    this->fault_sensor_->publish_state(text);
  if (!this->problem_sensor_->has_state() || this->problem_sensor_->state != problem)
    this->problem_sensor_->publish_state(problem);
}

void DanfossIconFaults::dump_config() {
  ESP_LOGCONFIG(TAG, "Danfoss Icon Faults: idx=0x%02X", this->idx_);
  LOG_BINARY_SENSOR("  ", "Problem", this->problem_sensor_);
  LOG_TEXT_SENSOR("  ", "Fault", this->fault_sensor_);
}

}  // namespace danfoss_icon
}  // namespace esphome
