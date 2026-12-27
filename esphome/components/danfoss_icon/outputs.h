#pragma once
#include "danfoss_icon.h"
#include "status.h"
#include "esphome/core/component.h"
#include "esphome/components/sensor/sensor.h"

namespace esphome {
namespace danfoss_icon {

// What a room's actuator outputs report: their duty (0x030C), for Heating Demand, and their error code
// (0x03F0), for the room's Fault and Problem. Both live on the outputs, not on the room, so this
// follows the room's output bitmaps (0x1020/21/22) and has the hub poll the outputs they name.
class DanfossIconRoomOutputs final : public Component, public DanfossIconListener {
 public:
  void set_parent(DanfossIconHub *parent) { this->parent_ = parent; }
  void set_index(uint8_t idx) { this->idx_ = idx; }
  void set_demand_sensor(sensor::Sensor *s) { this->demand_sensor_ = s; }
  void set_faults(DanfossIconFaults *f) { this->faults_ = f; }

  void setup() override;
  void dump_config() override;
  void on_attr(uint8_t idx, uint16_t attr_id, const uint8_t *data, size_t len) override;

 protected:
  uint8_t main_output_() const;
  void poll_outputs_();
  void publish_demand_(uint8_t duty);
  void publish_errors_();

  DanfossIconHub *parent_{nullptr};
  sensor::Sensor *demand_sensor_{nullptr};
  DanfossIconFaults *faults_{nullptr};
  uint8_t idx_{0};
  bool cooling_{false};   // the room's controller is in cooling mode
  uint16_t groups_[3]{};  // output bitmaps: slow / medium / fast
  uint16_t outputs_{0};   // their union: bit k = the controller's output k+1
  uint16_t errors_[DI_SLOTS_PER_CONTROLLER]{};
};

}  // namespace danfoss_icon
}  // namespace esphome
