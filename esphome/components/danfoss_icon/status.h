#pragma once
#include "danfoss_icon.h"
#include "esphome/core/component.h"
#include "esphome/components/binary_sensor/binary_sensor.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include <string>

namespace esphome {
namespace danfoss_icon {

// The faults of one room or controller, as two entities: Problem (is something wrong?, the HA-visible
// alarm) and Fault (what?, "OK" or a comma-joined list).
//
// The main source is the 0x03F0 error code. Added to it are, for a room, the errors of its actuator
// outputs (from DanfossIconRoomOutputs) and, for the primary controller, the alarms on its display
// that no error code covers.
class DanfossIconFaults final : public Component, public DanfossIconListener {
 public:
  void set_parent(DanfossIconHub *parent) { this->parent_ = parent; }
  void set_index(uint8_t idx) { this->idx_ = idx; }
  void set_problem_sensor(binary_sensor::BinarySensor *s) { this->problem_sensor_ = s; }
  void set_fault_sensor(text_sensor::TextSensor *s) { this->fault_sensor_ = s; }

  void setup() override;
  void dump_config() override;
  void on_attr(uint8_t idx, uint16_t attr_id, const uint8_t *data, size_t len) override;

  // The faults from the additional source, already as text; empty = none.
  void set_extra(const std::string &extra);

 protected:
  void publish_();

  DanfossIconHub *parent_{nullptr};
  binary_sensor::BinarySensor *problem_sensor_{nullptr};
  text_sensor::TextSensor *fault_sensor_{nullptr};
  uint8_t idx_{0};
  bool code_known_{false};
  uint16_t code_{0};  // 0x03F0
  std::string extra_;
};

}  // namespace danfoss_icon
}  // namespace esphome
