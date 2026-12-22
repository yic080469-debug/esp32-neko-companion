#ifndef NEKO_CHASSIS_H
#define NEKO_CHASSIS_H

#include "settings.h"

#include <algorithm>
#include <cJSON.h>
#include <cmath>
#include <cstdint>
#include <driver/i2c_master.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <esp_wifi.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <mutex>
#include <string>
#include <vector>

// 赛博四驱小猫娘战车底盘驱动：ESP32-S3 I2C (GPIO 8 SDA / GPIO 38 SCL) -> PCA9685 (0x40, ~1kHz) -> TB6612FNG -> 4x N20
// PCA9685 通道映射（与实拍标注图 100% 一致）：
//   CH0 -> PWMA (左轮调速)   CH1 -> AIN1   CH2 -> AIN2
//   CH3 -> PWMB (右轮调速)   CH4 -> BIN1   CH5 -> BIN2
// 安全机制：开机全关零抽搐 + 软启动限斜率防 5V 欠压重启 + 摇杆 650ms 失联自动急停 + NVS 掉电保存校准方向与限速
class NekoChassis {
public:
    static constexpr uint8_t kChPwmA = 0;
    static constexpr uint8_t kChAIn1 = 1;
    static constexpr uint8_t kChAIn2 = 2;
    static constexpr uint8_t kChPwmB = 3;
    static constexpr uint8_t kChBIn1 = 4;
    static constexpr uint8_t kChBIn2 = 5;
    static constexpr uint8_t kChStby = 6; // 免焊接直供 TB6612 STBY (3.3V 常高)
    static constexpr uint8_t kChVcc  = 7; // 免焊接直供 TB6612 VCC  (3.3V 常高, TB6612 逻辑电流仅 ~1mA)

    static constexpr int kDefaultMaxSpeed = 75;
    static constexpr int kMinMaxSpeed = 25;
    static constexpr int kMaxMaxSpeed = 100;
    static constexpr int64_t kDriveWatchdogUs = 750 * 1000;

    NekoChassis(gpio_num_t sda_gpio, gpio_num_t scl_gpio, uint8_t pca_addr = 0x40)
        : sda_gpio_(sda_gpio), scl_gpio_(scl_gpio), pca_addr_(pca_addr) {}

    void Initialize() {
        if (initialized_) {
            return;
        }
        LoadConfig();

        i2c_master_bus_config_t bus_cfg = {};
        bus_cfg.i2c_port = I2C_NUM_0;
        bus_cfg.sda_io_num = sda_gpio_;
        bus_cfg.scl_io_num = scl_gpio_;
        bus_cfg.clk_source = I2C_CLK_SRC_DEFAULT;
        bus_cfg.glitch_ignore_cnt = 7;
        bus_cfg.flags.enable_internal_pullup = true;

        esp_err_t err = i2c_new_master_bus(&bus_cfg, &bus_handle_);
        if (err != ESP_OK) {
            ESP_LOGE(kTag, "I2C master bus init failed (SDA=%d SCL=%d): %s",
                     static_cast<int>(sda_gpio_), static_cast<int>(scl_gpio_), esp_err_to_name(err));
            return;
        }

        i2c_device_config_t dev_cfg = {};
        dev_cfg.dev_addr_length = I2C_ADDR_BIT_LEN_7;
        dev_cfg.device_address = pca_addr_;
        dev_cfg.scl_speed_hz = 200000;
        err = i2c_master_bus_add_device(bus_handle_, &dev_cfg, &dev_handle_);
        if (err != ESP_OK) {
            ESP_LOGE(kTag, "I2C add PCA9685 device 0x%02X failed: %s", pca_addr_, esp_err_to_name(err));
            return;
        }

        initialized_ = true;
        bool found = Reprobe();
        ESP_LOGI(kTag, "Chassis ready on I2C SDA=GPIO%d SCL=GPIO%d addr=0x%02X pca9685=%s (max=%d%% invL=%d invR=%d swap=%d)",
                 static_cast<int>(sda_gpio_), static_cast<int>(scl_gpio_), pca_addr_,
                 found ? "ONLINE" : "NOT_DETECTED", max_speed_,
                 invert_left_ ? 1 : 0, invert_right_ ? 1 : 0, swap_lr_ ? 1 : 0);

        xTaskCreate(ControlTask, "neko_chassis", 3072, this, 4, &task_handle_);
    }

    bool Reprobe() {
        if (!initialized_ || bus_handle_ == nullptr || dev_handle_ == nullptr) {
            return false;
        }
        std::lock_guard<std::mutex> lock(mutex_);
        return ProbeAndInitPcaLocked();
    }

    // 连续摇杆/手柄控制：throttle [-100,100]（正=前进），steer [-100,100]（正=右转）
    void Drive(int throttle, int steer) {
        if (!initialized_) return;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            BoostWifiLocked();
            EnsurePcaLocked();
            queue_.clear();
            int th = std::clamp(throttle, -100, 100);
            int st = std::clamp(steer, -100, 100);
            int l = std::clamp(th + st, -100, 100);
            int r = std::clamp(th - st, -100, 100);
            target_left_ = (l / 100.0f) * (max_speed_ / 100.0f);
            target_right_ = (r / 100.0f) * (max_speed_ / 100.0f);
            active_until_us_ = (l == 0 && r == 0) ? 0 : (esp_timer_get_time() + kDriveWatchdogUs);
            last_action_ = (l == 0 && r == 0) ? "stop" : "drive";
        }
        WakeControlTask();
    }

    // 直接左右轮控制（-100..100）
    void SetTank(int left_pct, int right_pct, int duration_ms = 650) {
        if (!initialized_) return;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            BoostWifiLocked();
            EnsurePcaLocked();
            queue_.clear();
            int l = std::clamp(left_pct, -100, 100);
            int r = std::clamp(right_pct, -100, 100);
            int dur = std::clamp(duration_ms, 100, 5000);
            target_left_ = (l / 100.0f) * (max_speed_ / 100.0f);
            target_right_ = (r / 100.0f) * (max_speed_ / 100.0f);
            active_until_us_ = (l == 0 && r == 0) ? 0 : (esp_timer_get_time() + static_cast<int64_t>(dur) * 1000);
            last_action_ = (l == 0 && r == 0) ? "stop" : "tank";
        }
        WakeControlTask();
    }

    void Stop() {
        if (!initialized_) return;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            last_cmd_us_ = esp_timer_get_time();
            queue_.clear();
            target_left_ = 0.0f;
            target_right_ = 0.0f;
            cur_left_ = 0.0f;
            cur_right_ = 0.0f;
            active_until_us_ = 0;
            last_action_ = "stop";
            if (pca_online_) {
                ApplyMotorsLocked(0.0f, 0.0f);
            }
        }
        WakeControlTask();
    }

    bool RunAction(const std::string& action, int speed_pct = -1, int duration_ms = -1) {
        if (!initialized_) return false;
        if (action == "stop" || action == "brake" || action == "halt") {
            Stop();
            return true;
        }

        {
            std::lock_guard<std::mutex> lock(mutex_);
            BoostWifiLocked();
            EnsurePcaLocked();
            int spd = (speed_pct > 0) ? std::clamp(speed_pct, 25, 100) : max_speed_;
            float s = spd / 100.0f;
            std::vector<Step> seq;

            if (action == "forward" || action == "go" || action == "ahead") {
                int dur = (duration_ms > 0) ? std::clamp(duration_ms, 150, 5000) : 900;
                seq = {{s, s, dur}};
            } else if (action == "backward" || action == "back" || action == "reverse") {
                int dur = (duration_ms > 0) ? std::clamp(duration_ms, 150, 5000) : 900;
                seq = {{-s, -s, dur}};
            } else if (action == "left" || action == "turn_left") {
                int dur = (duration_ms > 0) ? std::clamp(duration_ms, 150, 5000) : 550;
                seq = {{-s * 0.85f, s * 0.85f, dur}};
            } else if (action == "right" || action == "turn_right") {
                int dur = (duration_ms > 0) ? std::clamp(duration_ms, 150, 5000) : 550;
                seq = {{s * 0.85f, -s * 0.85f, dur}};
            } else if (action == "spin_left") {
                int dur = (duration_ms > 0) ? std::clamp(duration_ms, 200, 5000) : 1200;
                seq = {{-s, s, dur}};
            } else if (action == "spin_right") {
                int dur = (duration_ms > 0) ? std::clamp(duration_ms, 200, 5000) : 1200;
                seq = {{s, -s, dur}};
            } else if (action == "wiggle" || action == "dance" || action == "happy") {
                float w = std::min(0.75f, s);
                seq = {
                    {-w, w, 240},
                    {w, -w, 260},
                    {-w, w, 260},
                    {w, -w, 240},
                    {w * 0.8f, w * 0.8f, 220},
                    {-w * 0.8f, -w * 0.8f, 220},
                };
            } else if (action == "test_left") {
                int dur = (duration_ms > 0) ? std::clamp(duration_ms, 200, 3000) : 850;
                float ts = std::min(0.55f, s);
                seq = {{ts, 0.0f, dur}};
            } else if (action == "test_right") {
                int dur = (duration_ms > 0) ? std::clamp(duration_ms, 200, 3000) : 850;
                float ts = std::min(0.55f, s);
                seq = {{0.0f, ts, dur}};
            } else {
                return false;
            }

            queue_ = std::move(seq);
            last_action_ = action;
            PopNextStepLocked();
        }
        WakeControlTask();
        return true;
    }

    void UpdateConfig(int invert_left, int invert_right, int swap_lr, int max_speed) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (invert_left >= 0) invert_left_ = (invert_left != 0);
        if (invert_right >= 0) invert_right_ = (invert_right != 0);
        if (swap_lr >= 0) swap_lr_ = (swap_lr != 0);
        if (max_speed > 0) max_speed_ = std::clamp(max_speed, kMinMaxSpeed, kMaxMaxSpeed);
        SaveConfigLocked();
    }

    std::string GetStateJson() const {
        std::lock_guard<std::mutex> lock(mutex_);
        cJSON* root = cJSON_CreateObject();
        cJSON_AddBoolToObject(root, "ok", initialized_);
        cJSON_AddBoolToObject(root, "pca_online", pca_online_);
        cJSON_AddNumberToObject(root, "i2c_addr", pca_addr_);
        cJSON_AddNumberToObject(root, "sda", static_cast<int>(sda_gpio_));
        cJSON_AddNumberToObject(root, "scl", static_cast<int>(scl_gpio_));
        cJSON_AddNumberToObject(root, "left", static_cast<int>(std::lround(cur_left_ * 100.0f)));
        cJSON_AddNumberToObject(root, "right", static_cast<int>(std::lround(cur_right_ * 100.0f)));
        cJSON_AddNumberToObject(root, "max_speed", max_speed_);
        cJSON_AddBoolToObject(root, "invert_left", invert_left_);
        cJSON_AddBoolToObject(root, "invert_right", invert_right_);
        cJSON_AddBoolToObject(root, "swap_lr", swap_lr_);
        cJSON_AddStringToObject(root, "action", last_action_.c_str());
        char* raw = cJSON_PrintUnformatted(root);
        std::string out = raw ? raw : "{\"ok\":false}";
        if (raw) cJSON_free(raw);
        cJSON_Delete(root);
        return out;
    }

    std::string ControlFromMcp(const std::string& action, int speed_pct, int duration_ms) {
        if (!initialized_) {
            return "{\"ok\":false,\"error\":\"chassis not initialized\"}";
        }
        if (action == "status") {
            return GetStateJson();
        }
        if (action == "reprobe") {
            Reprobe();
            return GetStateJson();
        }
        if (!RunAction(action, speed_pct, duration_ms)) {
            return "{\"ok\":false,\"error\":\"action must be forward, backward, left, right, spin_left, spin_right, wiggle, dance, stop, test_left, test_right, reprobe, or status\"}";
        }
        std::string state = GetStateJson();
        if (!pca_online_ && !state.empty() && state.back() == '}') {
            state.pop_back();
            state += ",\"warning\":\"PCA9685 0x40 not detected on GPIO8/38; check I2C wiring and 3.3V power\"}";
        }
        return state;
    }

private:
    struct Step {
        float left;
        float right;
        int duration_ms;
    };

    static constexpr const char* kTag = "NekoChassis";
    static constexpr int kTickMs = 15;
    static constexpr float kRampPerSec = 14.0f; // ~70ms 极速软启动，响应跟手且防 5V 瞬间跌落
    static constexpr int64_t kWifiBoostIdleUs = 15LL * 1000 * 1000; // 开车 15 秒无操作后恢复 Wi-Fi 省电

    gpio_num_t sda_gpio_;
    gpio_num_t scl_gpio_;
    uint8_t pca_addr_;

    i2c_master_bus_handle_t bus_handle_ = nullptr;
    i2c_master_dev_handle_t dev_handle_ = nullptr;
    bool initialized_ = false;
    bool pca_online_ = false;
    bool wifi_low_latency_ = false;
    int64_t last_probe_us_ = 0;
    int64_t last_cmd_us_ = 0;

    bool invert_left_ = false;
    bool invert_right_ = false;
    bool swap_lr_ = false;
    int max_speed_ = kDefaultMaxSpeed;

    float cur_left_ = 0.0f;
    float cur_right_ = 0.0f;
    float target_left_ = 0.0f;
    float target_right_ = 0.0f;
    int64_t active_until_us_ = 0;
    std::string last_action_ = "idle";
    std::vector<Step> queue_;

    TaskHandle_t task_handle_ = nullptr;
    mutable std::mutex mutex_;

    void LoadConfig() {
        Settings s("chassis", false);
        invert_left_ = s.GetInt("inv_l", 0) != 0;
        invert_right_ = s.GetInt("inv_r", 0) != 0;
        swap_lr_ = s.GetInt("swap_lr", 0) != 0;
        max_speed_ = std::clamp(static_cast<int>(s.GetInt("max_spd", kDefaultMaxSpeed)), kMinMaxSpeed, kMaxMaxSpeed);
    }

    void SaveConfigLocked() {
        Settings s("chassis", true);
        s.SetInt("inv_l", invert_left_ ? 1 : 0);
        s.SetInt("inv_r", invert_right_ ? 1 : 0);
        s.SetInt("swap_lr", swap_lr_ ? 1 : 0);
        s.SetInt("max_spd", max_speed_);
    }

    bool WriteRegLocked(uint8_t reg, uint8_t val) {
        if (dev_handle_ == nullptr) return false;
        uint8_t buf[2] = {reg, val};
        return i2c_master_transmit(dev_handle_, buf, sizeof(buf), 30) == ESP_OK;
    }

    bool SetChannelFullLocked(uint8_t ch, bool on) {
        if (dev_handle_ == nullptr) return false;
        uint8_t reg = static_cast<uint8_t>(0x06 + 4 * ch);
        uint8_t buf[5] = {
            reg,
            0x00,
            static_cast<uint8_t>(on ? 0x10 : 0x00),
            0x00,
            static_cast<uint8_t>(on ? 0x00 : 0x10),
        };
        return i2c_master_transmit(dev_handle_, buf, sizeof(buf), 30) == ESP_OK;
    }

    bool SetChannelPwmLocked(uint8_t ch, uint16_t duty) {
        if (duty == 0) {
            return SetChannelFullLocked(ch, false);
        }
        if (duty >= 4095) {
            return SetChannelFullLocked(ch, true);
        }
        if (dev_handle_ == nullptr) return false;
        uint8_t reg = static_cast<uint8_t>(0x06 + 4 * ch);
        uint8_t buf[5] = {
            reg,
            0x00,
            0x00,
            static_cast<uint8_t>(duty & 0xFF),
            static_cast<uint8_t>((duty >> 8) & 0x0F),
        };
        return i2c_master_transmit(dev_handle_, buf, sizeof(buf), 30) == ESP_OK;
    }

    bool ProbeAndInitPcaLocked() {
        last_probe_us_ = esp_timer_get_time();
        if (bus_handle_ == nullptr || dev_handle_ == nullptr) {
            pca_online_ = false;
            return false;
        }
        if (i2c_master_probe(bus_handle_, pca_addr_, 40) != ESP_OK) {
            pca_online_ = false;
            return false;
        }
        // PCA9685 初始化：休眠写分频(prescale=5 => ~1017Hz) -> OUTDRV 推挽 -> 唤醒开启地址自增
        bool ok = WriteRegLocked(0x00, 0x10);
        ok = ok && WriteRegLocked(0xFE, 5);
        ok = ok && WriteRegLocked(0x01, 0x04);
        ok = ok && WriteRegLocked(0x00, 0x20);
        if (ok) {
            vTaskDelay(pdMS_TO_TICKS(2));
            ok = WriteRegLocked(0x00, 0xA0);
        }
        if (ok) {
            for (uint8_t ch = 0; ch < 6; ++ch) {
                ok = ok && SetChannelFullLocked(ch, false);
            }
            // CH6(STBY) 与 CH7(VCC) 输出 3.3V 常高，支持零焊接直接用母对母杜邦线插接 TB6612
            ok = ok && SetChannelFullLocked(kChStby, true);
            ok = ok && SetChannelFullLocked(kChVcc, true);
        }
        pca_online_ = ok;
        if (ok) {
            ESP_LOGI(kTag, "PCA9685 0x%02X initialized @ ~1kHz (CH0..5 zeroed)", pca_addr_);
        }
        return pca_online_;
    }

    void EnsurePcaLocked() {
        if (pca_online_) return;
        int64_t now = esp_timer_get_time();
        if (now - last_probe_us_ > 1500 * 1000) {
            ProbeAndInitPcaLocked();
        }
    }

    bool ApplySingleChannelLocked(uint8_t ch_pwm, uint8_t ch_in1, uint8_t ch_in2, float val) {
        float v = std::clamp(val, -1.0f, 1.0f);
        if (std::fabs(v) < 0.02f) {
            bool ok = SetChannelFullLocked(ch_in1, false);
            ok = ok && SetChannelFullLocked(ch_in2, false);
            ok = ok && SetChannelFullLocked(ch_pwm, false);
            return ok;
        }
        bool fwd = (v > 0.0f);
        uint16_t duty = static_cast<uint16_t>(std::lround(std::fabs(v) * 4095.0f));
        bool ok = SetChannelFullLocked(ch_in1, fwd);
        ok = ok && SetChannelFullLocked(ch_in2, !fwd);
        ok = ok && SetChannelPwmLocked(ch_pwm, duty);
        return ok;
    }

    void ApplyMotorsLocked(float left, float right) {
        if (!pca_online_) return;
        float out_l = swap_lr_ ? right : left;
        float out_r = swap_lr_ ? left : right;
        if (invert_left_) out_l = -out_l;
        if (invert_right_) out_r = -out_r;

        bool ok = ApplySingleChannelLocked(kChPwmA, kChAIn1, kChAIn2, out_l);
        ok = ok && ApplySingleChannelLocked(kChPwmB, kChBIn1, kChBIn2, out_r);
        if (!ok) {
            ESP_LOGW(kTag, "PCA9685 I2C write failed, marking offline");
            pca_online_ = false;
        }
    }

    void PopNextStepLocked() {
        if (queue_.empty()) {
            target_left_ = 0.0f;
            target_right_ = 0.0f;
            active_until_us_ = 0;
            return;
        }
        Step st = queue_.front();
        queue_.erase(queue_.begin());
        target_left_ = std::clamp(st.left, -1.0f, 1.0f);
        target_right_ = std::clamp(st.right, -1.0f, 1.0f);
        active_until_us_ = esp_timer_get_time() + static_cast<int64_t>(st.duration_ms) * 1000;
    }

    static float RampToward(float cur, float target, float max_step) {
        if (std::fabs(target) < 0.01f) {
            // 停止时立即归零，响应干脆不溜车
            return 0.0f;
        }
        float diff = target - cur;
        if (std::fabs(diff) <= max_step) {
            return target;
        }
        return cur + (diff > 0.0f ? max_step : -max_step);
    }

    void WakeControlTask() {
        if (task_handle_ != nullptr) {
            xTaskNotifyGive(task_handle_);
        }
    }

    void BoostWifiLocked() {
        last_cmd_us_ = esp_timer_get_time();
        if (!wifi_low_latency_) {
            if (esp_wifi_set_ps(WIFI_PS_NONE) == ESP_OK) {
                wifi_low_latency_ = true;
                ESP_LOGI(kTag, "Wi-Fi PS -> NONE (low-latency driving mode)");
            }
        }
    }

    static void ControlTask(void* arg) {
        auto* self = static_cast<NekoChassis*>(arg);
        const float max_step = kRampPerSec * (kTickMs / 1000.0f);
        while (true) {
            {
                std::lock_guard<std::mutex> lock(self->mutex_);
                if (self->initialized_) {
                    int64_t now = esp_timer_get_time();
                    if (self->active_until_us_ > 0 && now >= self->active_until_us_) {
                        if (!self->queue_.empty()) {
                            self->PopNextStepLocked();
                        } else {
                            self->target_left_ = 0.0f;
                            self->target_right_ = 0.0f;
                            self->active_until_us_ = 0;
                            self->last_action_ = "idle";
                        }
                    }

                    float next_l = RampToward(self->cur_left_, self->target_left_, max_step);
                    float next_r = RampToward(self->cur_right_, self->target_right_, max_step);
                    bool changed = (std::fabs(next_l - self->cur_left_) > 0.005f) ||
                                   (std::fabs(next_r - self->cur_right_) > 0.005f);
                    if (changed) {
                        self->cur_left_ = next_l;
                        self->cur_right_ = next_r;
                        self->ApplyMotorsLocked(self->cur_left_, self->cur_right_);
                    }

                    if (self->wifi_low_latency_ && self->active_until_us_ == 0 && self->queue_.empty() &&
                        self->last_cmd_us_ > 0 && (now - self->last_cmd_us_) > kWifiBoostIdleUs) {
                        esp_wifi_set_ps(WIFI_PS_MIN_MODEM);
                        self->wifi_low_latency_ = false;
                        ESP_LOGI(kTag, "Wi-Fi PS -> MIN_MODEM (idle restored)");
                    }
                }
            }
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(kTickMs));
        }
    }
};

#endif // NEKO_CHASSIS_H
