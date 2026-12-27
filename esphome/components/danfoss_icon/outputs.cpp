#include "outputs.h"
#include "esphome/core/log.h"
#include <string>

namespace esphome {
namespace danfoss_icon {

ESPHOME_LOG_TAG(TAG, "danfoss_icon.outputs");

// Demand (duty and heat/cool mode) should follow a setpoint change promptly; errors can take longer.
static const uint32_t DEMAND_POLL_MS = 10000;
static const uint32_t ERROR_POLL_MS = 60000;

void DanfossIconRoomOutputs::setup() {
  this->parent_->add_listener(this);
  this->parent_->add_room(this->idx_);
  for (uint16_t attr = DI_ATTR_OUTPUTS_SLOW; attr <= DI_ATTR_OUTPUTS_FAST; attr++)
    this->parent_->add_slow_attr(this->idx_, attr);
}

void DanfossIconRoomOutputs::on_attr(uint8_t idx, uint16_t attr_id, const uint8_t *data, size_t len) {
  if (idx == this->idx_) {
    if (attr_id >= DI_ATTR_OUTPUTS_SLOW && attr_id <= DI_ATTR_OUTPUTS_FAST && len >= 2) {
      this->groups_[attr_id - DI_ATTR_OUTPUTS_SLOW] = ((uint16_t) data[0] << 8) | data[1];
      this->poll_outputs_();
    }
    return;
  }
  if (idx == room_controller(this->idx_) && attr_id == DI_ATTR_HEAT_COOL_MODE && len >= 1) {
    this->cooling_ = data[0] == 1;
    return;
  }
  uint8_t base = output_base(this->idx_);
  if (idx < base || idx >= base + DI_SLOTS_PER_CONTROLLER || !(this->outputs_ & (1 << (idx - base))))
    return;  // not one of this room's outputs
  if (attr_id == DI_ATTR_OUTPUT_DUTY && len >= 1 && idx == this->main_output_()) {
    this->publish_demand_(data[0]);
  } else if (attr_id == DI_ATTR_ERROR_CODE && len >= 2) {
    this->errors_[idx - base] = ((uint16_t) data[0] << 8) | data[1];
    this->publish_errors_();
  }
}

// The output to read the room's duty from: one of the fastest group the room has. All outputs share one
// duty, except in Dual mode (radiator + floor). There the slower group gets its own, to keep the floor at
// its minimum, while the fastest regulates the room; the room's heating state (0x1013) follows it too.
uint8_t DanfossIconRoomOutputs::main_output_() const {
  uint16_t group = this->groups_[2] ? this->groups_[2] : (this->groups_[1] ? this->groups_[1] : this->groups_[0]);
  return output_base(this->idx_) + __builtin_ctz(group);
}

void DanfossIconRoomOutputs::poll_outputs_() {
  uint16_t outputs = (this->groups_[0] | this->groups_[1] | this->groups_[2]) & ((1 << DI_SLOTS_PER_CONTROLLER) - 1);
  this->outputs_ = outputs;
  if (this->demand_sensor_ != nullptr && outputs != 0) {
    // The mode first, so that it is known when the first duty arrives.
    this->parent_->add_poll(room_controller(this->idx_), DI_ATTR_HEAT_COOL_MODE, "controller", DEMAND_POLL_MS);
    this->parent_->add_poll(this->main_output_(), DI_ATTR_OUTPUT_DUTY, "output", DEMAND_POLL_MS);
  }
  if (this->faults_ != nullptr) {
    for (uint8_t k = 0; k < DI_SLOTS_PER_CONTROLLER; k++)
      if (outputs & (1 << k))
        this->parent_->add_poll(output_base(this->idx_) + k, DI_ATTR_ERROR_CODE, "output", ERROR_POLL_MS);
    this->publish_errors_();  // drops the error of an output that no longer serves the room
  }
}

void DanfossIconRoomOutputs::publish_demand_(uint8_t duty) {
  if (this->demand_sensor_ == nullptr)
    return;
  // When cooling, the duty is a demand for cooling.
  float val = this->cooling_ ? 0.0f : duty * 100.0f / 255.0f;
  if (!this->demand_sensor_->has_state() || this->demand_sensor_->state != val)  // only on change (see sensor.cpp)
    this->demand_sensor_->publish_state(val);
}

void DanfossIconRoomOutputs::publish_errors_() {
  if (this->faults_ == nullptr)
    return;
  uint16_t no_load = 0, overload = 0, other = 0;
  for (uint8_t k = 0; k < DI_SLOTS_PER_CONTROLLER; k++) {
    uint16_t code = this->errors_[k];
    if (!(this->outputs_ & (1 << k)) || code == 0)
      continue;
    (code == DI_OUTPUT_NO_LOAD ? no_load : code == DI_OUTPUT_OVERLOAD ? overload : other) |= 1 << k;
  }
  std::string text;
  auto add = [&text](const char *what, uint16_t outputs) {
    if (outputs != 0)
      text += (text.empty() ? "" : ", ") + std::string(what) + " " + format_output_channels(outputs);
  };
  add("No actuator detected on", no_load);
  add("Overload on", overload);
  add("Error on", other);
  this->faults_->set_extra(text);
}

void DanfossIconRoomOutputs::dump_config() {
  ESP_LOGCONFIG(TAG, "Danfoss Icon Room Outputs: idx=0x%02X", this->idx_);
  LOG_SENSOR("  ", "Heating Demand", this->demand_sensor_);
}

}  // namespace danfoss_icon
}  // namespace esphome
