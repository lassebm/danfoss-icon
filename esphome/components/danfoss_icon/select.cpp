#include "select.h"
#include "esphome/core/log.h"

namespace esphome {
namespace danfoss_icon {

static const char *const TAG = "danfoss_icon.select";

// Index = the mode code active_mode()/set_preset_mode() use: 0=Home, 1=Away, 2=Sleep, 3=Off. The
// read-only "Mixed" aggregate is the option after them.
static const size_t MODE_OFF = 3;
static const size_t MIXED = 4;

void DanfossIconModeSelect::control(size_t index) {
  if (index > MODE_OFF)
    return;  // "Mixed" is a read-only aggregate — ignore it as a command
  for (auto *c : this->climates_) {
    if (index == MODE_OFF)
      c->set_off();
    else
      c->set_preset_mode((uint8_t) index);  // 0=Home / 1=Away / 2=Sleep
  }
  // Optimistic: set_off/set_preset_mode update each climate synchronously, so loop() will agree.
  this->publish_state(index);
  this->last_published_ = index;
  this->published_ = true;
  ESP_LOGD(TAG, "all rooms -> %s", this->option_at(index));
}

void DanfossIconModeSelect::loop() {
  if (this->climates_.empty())
    return;
  int agg = this->climates_[0]->active_mode();
  for (auto *c : this->climates_)
    if (c->active_mode() != agg) {
      agg = -1;  // rooms disagree
      break;
    }
  size_t index = agg < 0 ? MIXED : (size_t) agg;
  if (this->published_ && index == this->last_published_)
    return;  // publish only on change — loop() runs every tick
  this->last_published_ = index;
  this->published_ = true;
  this->publish_state(index);
}

void DanfossIconModeSelect::dump_config() {
  LOG_SELECT("", "Danfoss Icon All Rooms Mode", this);
  ESP_LOGCONFIG(TAG, "  Rooms: %u", (unsigned) this->climates_.size());
}

}  // namespace danfoss_icon
}  // namespace esphome
