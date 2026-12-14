#ifndef NEKO_GIMBAL_H
#define NEKO_GIMBAL_H

#include <algorithm>
#include <cmath>
#include <cJSON.h>
#include <driver/ledc.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <mutex>
#include <string>
#include <vector>

// 双 MG90S 180° 云台驱动（PAN = GPIO 17 水平左右，TILT = GPIO 18 俯仰上下）
// 使用独立 LEDC_TIMER_1 (50Hz, 14-bit) + CHANNEL_1/2，与背光 LEDC_TIMER_0/CHANNEL_0 零冲突
class NekoGimbal {
public:
    static constexpr int kPanMin = 15;
    static constexpr int kPanMax = 165;
    static constexpr int kPanCenter = 90;

    static constexpr int kTiltMin = 45;
    static constexpr int kTiltMax = 140;
    static constexpr int kTiltCenter = 90;

    static constexpr int kMinPulseUs = 500;
    static constexpr int kMaxPulseUs = 2500;
    static constexpr int kPeriodUs = 20000;
    static constexpr int kDutyMax = (1 << 14); // 16384

    NekoGimbal(gpio_num_t pan_gpio, gpio_num_t tilt_gpio)
        : pan_gpio_(pan_gpio), tilt_gpio_(tilt_gpio) {}

    void Initialize() {
        if (initialized_) {
            return;
        }
        ledc_timer_config_t timer_cfg = {};
        timer_cfg.speed_mode = LEDC_LOW_SPEED_MODE;
        timer_cfg.duty_resolution = LEDC_TIMER_14_BIT;
        timer_cfg.timer_num = LEDC_TIMER_1;
        timer_cfg.freq_hz = 50;
        timer_cfg.clk_cfg = LEDC_AUTO_CLK;
        if (ledc_timer_config(&timer_cfg) != ESP_OK) {
            ESP_LOGE(kTag, "Failed to config LEDC_TIMER_1 for gimbal");
            return;
        }

        ledc_channel_config_t pan_ch = {};
        pan_ch.gpio_num = pan_gpio_;
        pan_ch.speed_mode = LEDC_LOW_SPEED_MODE;
        pan_ch.channel = LEDC_CHANNEL_1;
        pan_ch.timer_sel = LEDC_TIMER_1;
        pan_ch.duty = AngleToDuty(kPanCenter);
        pan_ch.hpoint = 0;
        ESP_ERROR_CHECK(ledc_channel_config(&pan_ch));

        ledc_channel_config_t tilt_ch = {};
        tilt_ch.gpio_num = tilt_gpio_;
        tilt_ch.speed_mode = LEDC_LOW_SPEED_MODE;
        tilt_ch.channel = LEDC_CHANNEL_2;
        tilt_ch.timer_sel = LEDC_TIMER_1;
        tilt_ch.duty = AngleToDuty(kTiltCenter);
        tilt_ch.hpoint = 0;
        ESP_ERROR_CHECK(ledc_channel_config(&tilt_ch));

        {
            std::lock_guard<std::mutex> lock(mutex_);
            cur_pan_ = target_pan_ = static_cast<float>(kPanCenter);
            cur_tilt_ = target_tilt_ = static_cast<float>(kTiltCenter);
            relaxed_ = false;
            initialized_ = true;
        }

        ApplyHardwareLocked(kPanCenter, kTiltCenter, false);
        xTaskCreate(MotionTask, "neko_gimbal", 3072, this, 3, &task_handle_);
        ESP_LOGI(kTag, "Gimbal initialized on PAN=GPIO%d TILT=GPIO%d (centered at 90/90)",
                 static_cast<int>(pan_gpio_), static_cast<int>(tilt_gpio_));
    }

    void MoveTo(int pan, int tilt, int speed_dps = 160) {
        if (!initialized_) return;
        std::lock_guard<std::mutex> lock(mutex_);
        queue_.clear();
        holding_until_us_ = 0;
        if (pan >= 0) {
            target_pan_ = static_cast<float>(std::clamp(pan, kPanMin, kPanMax));
        }
        if (tilt >= 0) {
            target_tilt_ = static_cast<float>(std::clamp(tilt, kTiltMin, kTiltMax));
        }
        speed_dps_ = static_cast<float>(std::clamp(speed_dps, 30, 500));
        relaxed_ = false;
        last_action_ = "move";
    }

    void Center(bool immediate = false) {
        if (!initialized_) return;
        std::lock_guard<std::mutex> lock(mutex_);
        queue_.clear();
        holding_until_us_ = 0;
        target_pan_ = static_cast<float>(kPanCenter);
        target_tilt_ = static_cast<float>(kTiltCenter);
        speed_dps_ = 220.0f;
        relaxed_ = false;
        last_action_ = "center";
        if (immediate) {
            cur_pan_ = target_pan_;
            cur_tilt_ = target_tilt_;
            ApplyHardwareLocked(cur_pan_, cur_tilt_, false);
        }
    }

    void Relax() {
        if (!initialized_) return;
        std::lock_guard<std::mutex> lock(mutex_);
        queue_.clear();
        holding_until_us_ = 0;
        relaxed_ = true;
        last_action_ = "relax";
        ApplyHardwareLocked(cur_pan_, cur_tilt_, true);
    }

    bool RunAction(const std::string& action) {
        if (!initialized_) return false;
        if (action == "center" || action == "home" || action == "reset") {
            Center(false);
            return true;
        }
        if (action == "center_now") {
            Center(true);
            return true;
        }
        if (action == "relax" || action == "release" || action == "stop") {
            Relax();
            return true;
        }

        std::vector<Keyframe> seq;
        if (action == "nod") {
            seq = {
                {kPanCenter, 70, 90, 260},
                {kPanCenter, 108, 90, 260},
                {kPanCenter, 74, 90, 240},
                {kPanCenter, kTiltCenter, 0, 200},
            };
        } else if (action == "shake") {
            seq = {
                {62, kTiltCenter, 80, 260},
                {118, kTiltCenter, 80, 260},
                {70, kTiltCenter, 80, 240},
                {110, kTiltCenter, 80, 240},
                {kPanCenter, kTiltCenter, 0, 200},
            };
        } else if (action == "look_left") {
            seq = {{135, kTiltCenter, 0, 170}};
        } else if (action == "look_right") {
            seq = {{45, kTiltCenter, 0, 170}};
        } else if (action == "look_up") {
            seq = {{kPanCenter, 120, 0, 160}};
        } else if (action == "look_down") {
            seq = {{kPanCenter, 65, 0, 160}};
        } else if (action == "curious" || action == "cute") {
            seq = {
                {115, 108, 700, 150},
                {68, 104, 700, 150},
                {kPanCenter, kTiltCenter, 0, 160},
            };
        } else if (action == "scan") {
            seq = {
                {45, 96, 300, 120},
                {135, 96, 300, 120},
                {kPanCenter, kTiltCenter, 0, 140},
            };
        } else {
            return false;
        }

        std::lock_guard<std::mutex> lock(mutex_);
        queue_ = std::move(seq);
        holding_until_us_ = 0;
        relaxed_ = false;
        last_action_ = action;
        PopNextKeyframeLocked();
        return true;
    }

    std::string GetStateJson() const {
        std::lock_guard<std::mutex> lock(mutex_);
        cJSON* root = cJSON_CreateObject();
        cJSON_AddBoolToObject(root, "ok", initialized_);
        cJSON_AddNumberToObject(root, "pan", static_cast<int>(std::lround(cur_pan_)));
        cJSON_AddNumberToObject(root, "tilt", static_cast<int>(std::lround(cur_tilt_)));
        cJSON_AddNumberToObject(root, "target_pan", static_cast<int>(std::lround(target_pan_)));
        cJSON_AddNumberToObject(root, "target_tilt", static_cast<int>(std::lround(target_tilt_)));
        cJSON_AddNumberToObject(root, "pan_min", kPanMin);
        cJSON_AddNumberToObject(root, "pan_max", kPanMax);
        cJSON_AddNumberToObject(root, "tilt_min", kTiltMin);
        cJSON_AddNumberToObject(root, "tilt_max", kTiltMax);
        cJSON_AddBoolToObject(root, "relaxed", relaxed_);
        cJSON_AddStringToObject(root, "action", last_action_.c_str());
        char* raw = cJSON_PrintUnformatted(root);
        std::string out = raw ? raw : "{\"ok\":false}";
        if (raw) cJSON_free(raw);
        cJSON_Delete(root);
        return out;
    }

    std::string ControlFromMcp(const std::string& action, int pan, int tilt) {
        if (!initialized_) {
            return "{\"ok\":false,\"error\":\"gimbal not initialized\"}";
        }
        if (action == "status") {
            return GetStateJson();
        }
        if (action == "move" || (action.empty() && (pan >= 0 || tilt >= 0))) {
            MoveTo(pan, tilt, 160);
            return GetStateJson();
        }
        if (RunAction(action)) {
            return GetStateJson();
        }
        return "{\"ok\":false,\"error\":\"action must be center, nod, shake, look_left, look_right, look_up, look_down, curious, scan, move, relax, or status\"}";
    }

private:
    struct Keyframe {
        int pan;
        int tilt;
        int hold_ms;
        int speed_dps;
    };

    static constexpr const char* kTag = "NekoGimbal";
    static constexpr int kTickMs = 20;

    gpio_num_t pan_gpio_;
    gpio_num_t tilt_gpio_;
    bool initialized_ = false;
    bool relaxed_ = false;
    float cur_pan_ = kPanCenter;
    float cur_tilt_ = kTiltCenter;
    float target_pan_ = kPanCenter;
    float target_tilt_ = kTiltCenter;
    float speed_dps_ = 160.0f;
    int current_hold_ms_ = 0;
    int64_t holding_until_us_ = 0;
    std::string last_action_ = "center";
    std::vector<Keyframe> queue_;
    TaskHandle_t task_handle_ = nullptr;
    mutable std::mutex mutex_;

    static uint32_t AngleToDuty(float deg) {
        float clamped = std::clamp(deg, 0.0f, 180.0f);
        float pulse_us = kMinPulseUs + (clamped / 180.0f) * (kMaxPulseUs - kMinPulseUs);
        return static_cast<uint32_t>(std::lround((pulse_us / kPeriodUs) * kDutyMax));
    }

    void ApplyHardwareLocked(float pan, float tilt, bool relax) {
        uint32_t pan_duty = relax ? 0 : AngleToDuty(pan);
        uint32_t tilt_duty = relax ? 0 : AngleToDuty(tilt);
        ledc_set_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_1, pan_duty);
        ledc_update_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_1);
        ledc_set_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_2, tilt_duty);
        ledc_update_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_2);
    }

    void PopNextKeyframeLocked() {
        if (queue_.empty()) {
            return;
        }
        Keyframe kf = queue_.front();
        queue_.erase(queue_.begin());
        target_pan_ = static_cast<float>(std::clamp(kf.pan, kPanMin, kPanMax));
        target_tilt_ = static_cast<float>(std::clamp(kf.tilt, kTiltMin, kTiltMax));
        speed_dps_ = static_cast<float>(std::clamp(kf.speed_dps, 30, 500));
        current_hold_ms_ = std::max(0, kf.hold_ms);
        holding_until_us_ = 0;
    }

    static void MotionTask(void* arg) {
        auto* self = static_cast<NekoGimbal*>(arg);
        const float dt = kTickMs / 1000.0f;
        while (true) {
            {
                std::lock_guard<std::mutex> lock(self->mutex_);
                if (self->initialized_ && !self->relaxed_) {
                    float step = self->speed_dps_ * dt;
                    float dp = self->target_pan_ - self->cur_pan_;
                    float dtilt = self->target_tilt_ - self->cur_tilt_;
                    bool moved = false;

                    if (std::fabs(dp) <= step) {
                        if (dp != 0.0f) {
                            self->cur_pan_ = self->target_pan_;
                            moved = true;
                        }
                    } else {
                        self->cur_pan_ += (dp > 0.0f ? step : -step);
                        moved = true;
                    }

                    if (std::fabs(dtilt) <= step) {
                        if (dtilt != 0.0f) {
                            self->cur_tilt_ = self->target_tilt_;
                            moved = true;
                        }
                    } else {
                        self->cur_tilt_ += (dtilt > 0.0f ? step : -step);
                        moved = true;
                    }

                    if (moved) {
                        self->ApplyHardwareLocked(self->cur_pan_, self->cur_tilt_, false);
                    } else if (!self->queue_.empty()) {
                        int64_t now = esp_timer_get_time();
                        if (self->holding_until_us_ == 0 && self->current_hold_ms_ > 0) {
                            self->holding_until_us_ = now + static_cast<int64_t>(self->current_hold_ms_) * 1000;
                        }
                        if (self->holding_until_us_ == 0 || now >= self->holding_until_us_) {
                            self->PopNextKeyframeLocked();
                        }
                    }
                }
            }
            vTaskDelay(pdMS_TO_TICKS(kTickMs));
        }
    }
};

#endif // NEKO_GIMBAL_H
