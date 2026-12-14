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
// 开机默认松力 (duty=0)，零启动浪涌电流，防 5V2A 电源欠压重启与装机误打齿
class NekoGimbal {
public:
    static constexpr int kPanMin = 15;
    static constexpr int kPanMax = 165;
    static constexpr int kPanCenter = 90;

    static constexpr int kTiltMin = 45;
    static constexpr int kTiltMax = 140;
    static constexpr int kTiltCenter = 90;

    static constexpr bool kInvertPan = false;
    static constexpr bool kInvertTilt = true; // 适配当前云台俯仰舵机安装方向：>90°=抬头，<90°=低头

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
        pan_ch.duty = 0; // 开机零电流松力，防止双舵机同时启动拉低5V引起重启
        pan_ch.hpoint = 0;
        if (ledc_channel_config(&pan_ch) != ESP_OK) {
            ESP_LOGE(kTag, "Failed to config LEDC_CHANNEL_1 for PAN");
            return;
        }

        ledc_channel_config_t tilt_ch = {};
        tilt_ch.gpio_num = tilt_gpio_;
        tilt_ch.speed_mode = LEDC_LOW_SPEED_MODE;
        tilt_ch.channel = LEDC_CHANNEL_2;
        tilt_ch.timer_sel = LEDC_TIMER_1;
        tilt_ch.duty = 0;
        tilt_ch.hpoint = 0;
        if (ledc_channel_config(&tilt_ch) != ESP_OK) {
            ESP_LOGE(kTag, "Failed to config LEDC_CHANNEL_2 for TILT");
            return;
        }

        {
            std::lock_guard<std::mutex> lock(mutex_);
            cur_pan_ = target_pan_ = static_cast<float>(kPanCenter);
            cur_tilt_ = target_tilt_ = static_cast<float>(kTiltCenter);
            relaxed_ = true;
            pan_energized_ = false;
            tilt_energized_ = false;
            tilt_enable_after_us_ = 0;
            last_action_ = "standby";
            initialized_ = true;
        }

        xTaskCreate(MotionTask, "neko_gimbal", 3072, this, 3, &task_handle_);
        ESP_LOGI(kTag, "Gimbal ready on PAN=GPIO%d TILT=GPIO%d (boot standby/relaxed)",
                 static_cast<int>(pan_gpio_), static_cast<int>(tilt_gpio_));
    }

    void MoveTo(int pan, int tilt, int speed_dps = 160) {
        if (!initialized_) return;
        std::lock_guard<std::mutex> lock(mutex_);
        queue_.clear();
        holding_until_us_ = 0;
        bool was_relaxed = relaxed_;
        if (pan >= 0) {
            target_pan_ = static_cast<float>(std::clamp(pan, kPanMin, kPanMax));
            if (was_relaxed) cur_pan_ = target_pan_;
        }
        if (tilt >= 0) {
            target_tilt_ = static_cast<float>(std::clamp(tilt, kTiltMin, kTiltMax));
            if (was_relaxed) cur_tilt_ = target_tilt_;
        }
        speed_dps_ = static_cast<float>(std::clamp(speed_dps, 30, 500));
        WakeStaggeredLocked(pan >= 0, tilt >= 0);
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
        last_action_ = "center";
        if (immediate || relaxed_) {
            cur_pan_ = target_pan_;
            cur_tilt_ = target_tilt_;
        }
        WakeStaggeredLocked(true, true);
    }

    void Relax() {
        if (!initialized_) return;
        std::lock_guard<std::mutex> lock(mutex_);
        queue_.clear();
        holding_until_us_ = 0;
        relaxed_ = true;
        pan_energized_ = false;
        tilt_energized_ = false;
        tilt_enable_after_us_ = 0;
        last_action_ = "relax";
        SetChannelDuty(LEDC_CHANNEL_1, 0);
        SetChannelDuty(LEDC_CHANNEL_2, 0);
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
                {kPanCenter, 72, 100, 240},
                {kPanCenter, 108, 100, 240},
                {kPanCenter, 76, 100, 220},
                {kPanCenter, kTiltCenter, 0, 180},
            };
        } else if (action == "shake") {
            seq = {
                {64, kTiltCenter, 90, 240},
                {116, kTiltCenter, 90, 240},
                {72, kTiltCenter, 90, 220},
                {108, kTiltCenter, 90, 220},
                {kPanCenter, kTiltCenter, 0, 180},
            };
        } else if (action == "look_left") {
            seq = {{135, kTiltCenter, 0, 160}};
        } else if (action == "look_right") {
            seq = {{45, kTiltCenter, 0, 160}};
        } else if (action == "look_up") {
            seq = {{kPanCenter, 120, 0, 150}};
        } else if (action == "look_down") {
            seq = {{kPanCenter, 65, 0, 150}};
        } else if (action == "curious" || action == "cute") {
            seq = {
                {115, 108, 700, 140},
                {68, 104, 700, 140},
                {kPanCenter, kTiltCenter, 0, 150},
            };
        } else if (action == "scan") {
            seq = {
                {45, 96, 300, 110},
                {135, 96, 300, 110},
                {kPanCenter, kTiltCenter, 0, 130},
            };
        } else {
            return false;
        }

        std::lock_guard<std::mutex> lock(mutex_);
        queue_ = std::move(seq);
        holding_until_us_ = 0;
        last_action_ = action;
        WakeStaggeredLocked(true, true);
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
    bool relaxed_ = true;
    bool pan_energized_ = false;
    bool tilt_energized_ = false;
    int64_t tilt_enable_after_us_ = 0;
    float cur_pan_ = kPanCenter;
    float cur_tilt_ = kTiltCenter;
    float target_pan_ = kPanCenter;
    float target_tilt_ = kTiltCenter;
    float speed_dps_ = 160.0f;
    int current_hold_ms_ = 0;
    int64_t holding_until_us_ = 0;
    std::string last_action_ = "standby";
    std::vector<Keyframe> queue_;
    TaskHandle_t task_handle_ = nullptr;
    mutable std::mutex mutex_;

    static uint32_t AngleToDuty(float deg, bool invert = false) {
        float clamped = std::clamp(deg, 0.0f, 180.0f);
        if (invert) {
            clamped = 180.0f - clamped;
        }
        float pulse_us = kMinPulseUs + (clamped / 180.0f) * (kMaxPulseUs - kMinPulseUs);
        return static_cast<uint32_t>(std::lround((pulse_us / kPeriodUs) * kDutyMax));
    }

    static uint32_t PanToDuty(float deg) { return AngleToDuty(deg, kInvertPan); }
    static uint32_t TiltToDuty(float deg) { return AngleToDuty(deg, kInvertTilt); }

    static void SetChannelDuty(ledc_channel_t ch, uint32_t duty) {
        ledc_set_duty(LEDC_LOW_SPEED_MODE, ch, duty);
        ledc_update_duty(LEDC_LOW_SPEED_MODE, ch);
    }

    // 错峰上电：先启 PAN，300ms 后再启 TILT，避免双 MG90S 同时堵转峰值拉低 5V
    void WakeStaggeredLocked(bool want_pan, bool want_tilt) {
        relaxed_ = false;
        int64_t now = esp_timer_get_time();
        if (want_pan && !pan_energized_) {
            pan_energized_ = true;
            SetChannelDuty(LEDC_CHANNEL_1, PanToDuty(cur_pan_));
            if (want_tilt && !tilt_energized_) {
                tilt_enable_after_us_ = now + 300 * 1000;
                return;
            }
        }
        if (want_tilt && !tilt_energized_) {
            tilt_energized_ = true;
            tilt_enable_after_us_ = 0;
            SetChannelDuty(LEDC_CHANNEL_2, TiltToDuty(cur_tilt_));
        }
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
                    int64_t now = esp_timer_get_time();
                    if (!self->tilt_energized_ && self->tilt_enable_after_us_ > 0 && now >= self->tilt_enable_after_us_) {
                        self->tilt_energized_ = true;
                        self->tilt_enable_after_us_ = 0;
                        SetChannelDuty(LEDC_CHANNEL_2, TiltToDuty(self->cur_tilt_));
                    }

                    float step = self->speed_dps_ * dt;
                    bool moved = false;

                    if (self->pan_energized_) {
                        float dp = self->target_pan_ - self->cur_pan_;
                        if (std::fabs(dp) <= step) {
                            if (dp != 0.0f) {
                                self->cur_pan_ = self->target_pan_;
                                SetChannelDuty(LEDC_CHANNEL_1, PanToDuty(self->cur_pan_));
                                moved = true;
                            }
                        } else {
                            self->cur_pan_ += (dp > 0.0f ? step : -step);
                            SetChannelDuty(LEDC_CHANNEL_1, PanToDuty(self->cur_pan_));
                            moved = true;
                        }
                    }

                    if (self->tilt_energized_) {
                        float dtilt = self->target_tilt_ - self->cur_tilt_;
                        if (std::fabs(dtilt) <= step) {
                            if (dtilt != 0.0f) {
                                self->cur_tilt_ = self->target_tilt_;
                                SetChannelDuty(LEDC_CHANNEL_2, TiltToDuty(self->cur_tilt_));
                                moved = true;
                            }
                        } else {
                            self->cur_tilt_ += (dtilt > 0.0f ? step : -step);
                            SetChannelDuty(LEDC_CHANNEL_2, TiltToDuty(self->cur_tilt_));
                            moved = true;
                        }
                    }

                    if (!moved && self->tilt_enable_after_us_ == 0 && !self->queue_.empty()) {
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
