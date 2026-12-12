#ifndef NEKO_LED_RING_H
#define NEKO_LED_RING_H

#include "application.h"
#include "settings.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cJSON.h>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <driver/gpio.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <led_strip.h>
#include <mutex>
#include <string>

class NekoLedRing {
public:
    static constexpr int kLedCount = 9;
    static constexpr int kFrameMs = 33;          // ~30 FPS smooth animation
    static constexpr uint8_t kMaxDuty = 180;     // Safety cap (~70%) to protect USB 5V rail

    struct Rgb {
        uint8_t r = 0;
        uint8_t g = 0;
        uint8_t b = 0;
    };

    enum class Mode : int {
        kSolid = 0,
        kBreathe = 1,
        kRainbow = 2,
        kChase = 3,
        kSparkle = 4,
        kAurora = 5,
        kFollowAi = 6,
        kCustom = 7,
        kTest = 8,
    };

    explicit NekoLedRing(gpio_num_t gpio) : gpio_(gpio) {}

    ~NekoLedRing() {
        if (timer_ != nullptr) {
            esp_timer_stop(timer_);
            esp_timer_delete(timer_);
            timer_ = nullptr;
        }
        if (strip_ != nullptr) {
            led_strip_clear(strip_);
            led_strip_del(strip_);
            strip_ = nullptr;
        }
    }

    bool Initialize() {
        if (gpio_ == GPIO_NUM_NC) {
            ESP_LOGW(kTag, "LED ring GPIO is NC, skipping init");
            return false;
        }

        LoadFromNvs();

        led_strip_config_t strip_config = {};
        strip_config.strip_gpio_num = gpio_;
        strip_config.max_leds = kLedCount;
        strip_config.color_component_format = LED_STRIP_COLOR_COMPONENT_FMT_GRB;
        strip_config.led_model = LED_MODEL_WS2812;

        led_strip_rmt_config_t rmt_config = {};
        rmt_config.resolution_hz = 10 * 1000 * 1000;  // 10 MHz

        esp_err_t err = led_strip_new_rmt_device(&strip_config, &rmt_config, &strip_);
        if (err != ESP_OK) {
            ESP_LOGE(kTag, "Failed to init WS2812B ring on GPIO %d: %s",
                     static_cast<int>(gpio_), esp_err_to_name(err));
            strip_ = nullptr;
            return false;
        }

        led_strip_clear(strip_);

        esp_timer_create_args_t timer_args = {};
        timer_args.callback = &NekoLedRing::OnTimerStatic;
        timer_args.arg = this;
        timer_args.dispatch_method = ESP_TIMER_TASK;
        timer_args.name = "neko_led_ring";
        timer_args.skip_unhandled_events = true;

        err = esp_timer_create(&timer_args, &timer_);
        if (err != ESP_OK) {
            ESP_LOGE(kTag, "Failed to create LED ring timer: %s", esp_err_to_name(err));
            return false;
        }

        // Render initial frame immediately and start periodic animation
        RenderFrameLocked();
        ESP_ERROR_CHECK(esp_timer_start_periodic(timer_, kFrameMs * 1000));
        ESP_LOGI(kTag, "WS2812B %d-LED ring ready on GPIO %d (power=%d, mode=%s, brightness=%d%%)",
                 kLedCount, static_cast<int>(gpio_), power_ ? 1 : 0, ModeToString(mode_), brightness_);
        return true;
    }

    void OnDeviceStateChanged() {
        // Animation tick reads Application::GetInstance().GetDeviceState() live in kFollowAi mode.
        // Force a quick render if needed without blocking.
    }

    void SetNightSuppressed(bool suppressed) {
        std::lock_guard<std::mutex> lock(mutex_);
        night_suppressed_ = suppressed;
        RenderFrameLocked();
    }

    bool IsNightSuppressed() const {
        std::lock_guard<std::mutex> lock(mutex_);
        return night_suppressed_;
    }

    void StartSolderTest() {
        std::lock_guard<std::mutex> lock(mutex_);
        night_suppressed_ = false;
        if (mode_ != Mode::kTest) {
            saved_mode_before_test_ = mode_;
            saved_power_before_test_ = power_;
        }
        power_ = true;
        mode_ = Mode::kTest;
        test_step_ = 0;
        test_tick_ = 0;
        RenderFrameLocked();
    }

    std::string ApplyJsonCommand(const std::string& json_body, bool default_save = true) {
        cJSON* root = cJSON_Parse(json_body.c_str());
        if (root == nullptr) {
            return "{\"error\":\"invalid json\"}";
        }

        bool should_save = default_save;
        if (cJSON* sv = cJSON_GetObjectItem(root, "save"); cJSON_IsBool(sv)) {
            should_save = cJSON_IsTrue(sv);
        }

        bool trigger_test = false;
        if (cJSON* action = cJSON_GetObjectItem(root, "action"); cJSON_IsString(action)) {
            if (strcmp(action->valuestring, "test") == 0) {
                trigger_test = true;
            }
        }

        if (trigger_test) {
            cJSON_Delete(root);
            StartSolderTest();
            return GetStateJson();
        }

        {
            std::lock_guard<std::mutex> lock(mutex_);
            // Any explicit user control clears night suppression so user gets immediate feedback
            night_suppressed_ = false;

            if (cJSON* pw = cJSON_GetObjectItem(root, "power"); cJSON_IsBool(pw)) {
                power_ = cJSON_IsTrue(pw);
            }

            if (cJSON* md = cJSON_GetObjectItem(root, "mode"); cJSON_IsString(md)) {
                Mode parsed;
                if (ParseMode(md->valuestring, parsed)) {
                    if (parsed == Mode::kTest) {
                        if (mode_ != Mode::kTest) {
                            saved_mode_before_test_ = mode_;
                            saved_power_before_test_ = power_;
                        }
                        power_ = true;
                        test_step_ = 0;
                        test_tick_ = 0;
                    }
                    mode_ = parsed;
                } else if (strcmp(md->valuestring, "off") == 0) {
                    power_ = false;
                }
            }

            if (cJSON* br = cJSON_GetObjectItem(root, "brightness"); cJSON_IsNumber(br)) {
                brightness_ = static_cast<uint8_t>(std::clamp(br->valueint, 0, 100));
            }

            if (cJSON* sp = cJSON_GetObjectItem(root, "speed"); cJSON_IsNumber(sp)) {
                speed_ = static_cast<uint8_t>(std::clamp(sp->valueint, 1, 100));
            }

            if (cJSON* hex = cJSON_GetObjectItem(root, "color"); cJSON_IsString(hex)) {
                Rgb parsed;
                if (ParseHexColor(hex->valuestring, parsed)) {
                    base_color_ = parsed;
                }
            }

            if (cJSON* r = cJSON_GetObjectItem(root, "r"); cJSON_IsNumber(r)) {
                base_color_.r = static_cast<uint8_t>(std::clamp(r->valueint, 0, 255));
            }
            if (cJSON* g = cJSON_GetObjectItem(root, "g"); cJSON_IsNumber(g)) {
                base_color_.g = static_cast<uint8_t>(std::clamp(g->valueint, 0, 255));
            }
            if (cJSON* b = cJSON_GetObjectItem(root, "b"); cJSON_IsNumber(b)) {
                base_color_.b = static_cast<uint8_t>(std::clamp(b->valueint, 0, 255));
            }

            // Single pixel update: {"pixel": {"index": 0, "color": "#ff69b4"}}
            if (cJSON* px = cJSON_GetObjectItem(root, "pixel"); cJSON_IsObject(px)) {
                cJSON* idx = cJSON_GetObjectItem(px, "index");
                cJSON* col = cJSON_GetObjectItem(px, "color");
                if (cJSON_IsNumber(idx) && idx->valueint >= 0 && idx->valueint < kLedCount && cJSON_IsString(col)) {
                    Rgb parsed;
                    if (ParseHexColor(col->valuestring, parsed)) {
                        custom_pixels_[idx->valueint] = parsed;
                        mode_ = Mode::kCustom;
                        power_ = true;
                    }
                }
            }

            // Full 9-pixel array update: {"pixels": ["#ff0000", ...]}
            if (cJSON* arr = cJSON_GetObjectItem(root, "pixels"); cJSON_IsArray(arr)) {
                int n = std::min(kLedCount, cJSON_GetArraySize(arr));
                for (int i = 0; i < n; ++i) {
                    cJSON* item = cJSON_GetArrayItem(arr, i);
                    if (cJSON_IsString(item)) {
                        Rgb parsed;
                        if (ParseHexColor(item->valuestring, parsed)) {
                            custom_pixels_[i] = parsed;
                        }
                    }
                }
            }

            RenderFrameLocked();
        }

        cJSON_Delete(root);

        if (should_save) {
            SaveToNvs();
        }
        return GetStateJson();
    }

    std::string ControlFromMcp(const std::string& action, const std::string& mode_str,
                               const std::string& color_str, int brightness, int speed) {
        if (action == "status") {
            return GetStateJson();
        }
        if (action == "test") {
            StartSolderTest();
            return GetStateJson();
        }

        {
            std::lock_guard<std::mutex> lock(mutex_);
            night_suppressed_ = false;

            if (action == "off") {
                power_ = false;
            } else if (action == "on") {
                power_ = true;
            }

            if (!mode_str.empty()) {
                Mode parsed;
                if (ParseMode(mode_str.c_str(), parsed)) {
                    mode_ = parsed;
                    power_ = true;
                } else if (mode_str == "off") {
                    power_ = false;
                }
            }

            if (!color_str.empty()) {
                Rgb parsed;
                if (ParseColorOrName(color_str, parsed)) {
                    base_color_ = parsed;
                    if (mode_ == Mode::kRainbow || mode_ == Mode::kAurora || mode_ == Mode::kTest) {
                        mode_ = Mode::kSolid;
                    }
                    power_ = true;
                }
            }

            if (brightness >= 0) {
                brightness_ = static_cast<uint8_t>(std::clamp(brightness, 0, 100));
                if (brightness_ > 0 && action != "off") {
                    power_ = true;
                }
            }

            if (speed >= 1) {
                speed_ = static_cast<uint8_t>(std::clamp(speed, 1, 100));
            }

            RenderFrameLocked();
        }

        SaveToNvs();
        return GetStateJson();
    }

    std::string GetStateJson() const {
        std::lock_guard<std::mutex> lock(mutex_);
        cJSON* root = cJSON_CreateObject();
        cJSON_AddBoolToObject(root, "power", power_);
        cJSON_AddBoolToObject(root, "night_suppressed", night_suppressed_);
        cJSON_AddStringToObject(root, "mode", ModeToString(mode_));
        cJSON_AddNumberToObject(root, "brightness", brightness_);
        cJSON_AddNumberToObject(root, "speed", speed_);
        cJSON_AddNumberToObject(root, "gpio", static_cast<int>(gpio_));
        cJSON_AddNumberToObject(root, "count", kLedCount);

        char hex_buf[8];
        snprintf(hex_buf, sizeof(hex_buf), "#%02x%02x%02x",
                 base_color_.r, base_color_.g, base_color_.b);
        cJSON_AddStringToObject(root, "color", hex_buf);
        cJSON_AddNumberToObject(root, "r", base_color_.r);
        cJSON_AddNumberToObject(root, "g", base_color_.g);
        cJSON_AddNumberToObject(root, "b", base_color_.b);

        cJSON* custom_arr = cJSON_CreateArray();
        cJSON* live_arr = cJSON_CreateArray();
        for (int i = 0; i < kLedCount; ++i) {
            snprintf(hex_buf, sizeof(hex_buf), "#%02x%02x%02x",
                     custom_pixels_[i].r, custom_pixels_[i].g, custom_pixels_[i].b);
            cJSON_AddItemToArray(custom_arr, cJSON_CreateString(hex_buf));

            snprintf(hex_buf, sizeof(hex_buf), "#%02x%02x%02x",
                     live_pixels_[i].r, live_pixels_[i].g, live_pixels_[i].b);
            cJSON_AddItemToArray(live_arr, cJSON_CreateString(hex_buf));
        }
        cJSON_AddItemToObject(root, "pixels", custom_arr);
        cJSON_AddItemToObject(root, "live", live_arr);

        char* raw = cJSON_PrintUnformatted(root);
        std::string out = raw ? raw : "{}";
        if (raw) {
            cJSON_free(raw);
        }
        cJSON_Delete(root);
        return out;
    }

    static const char* ModeToString(Mode mode) {
        switch (mode) {
            case Mode::kSolid: return "solid";
            case Mode::kBreathe: return "breathe";
            case Mode::kRainbow: return "rainbow";
            case Mode::kChase: return "chase";
            case Mode::kSparkle: return "sparkle";
            case Mode::kAurora: return "aurora";
            case Mode::kFollowAi: return "follow_ai";
            case Mode::kCustom: return "custom";
            case Mode::kTest: return "test";
        }
        return "rainbow";
    }

    static bool ParseMode(const char* s, Mode& out) {
        if (!s) return false;
        if (strcmp(s, "solid") == 0) { out = Mode::kSolid; return true; }
        if (strcmp(s, "breathe") == 0) { out = Mode::kBreathe; return true; }
        if (strcmp(s, "rainbow") == 0) { out = Mode::kRainbow; return true; }
        if (strcmp(s, "chase") == 0) { out = Mode::kChase; return true; }
        if (strcmp(s, "sparkle") == 0) { out = Mode::kSparkle; return true; }
        if (strcmp(s, "aurora") == 0) { out = Mode::kAurora; return true; }
        if (strcmp(s, "follow_ai") == 0 || strcmp(s, "ai") == 0) { out = Mode::kFollowAi; return true; }
        if (strcmp(s, "custom") == 0) { out = Mode::kCustom; return true; }
        if (strcmp(s, "test") == 0) { out = Mode::kTest; return true; }
        return false;
    }

private:
    static constexpr const char* kTag = "NekoLedRing";

    gpio_num_t gpio_ = GPIO_NUM_NC;
    led_strip_handle_t strip_ = nullptr;
    esp_timer_handle_t timer_ = nullptr;
    mutable std::mutex mutex_;

    bool power_ = true;
    bool night_suppressed_ = false;
    Mode mode_ = Mode::kRainbow;
    Rgb base_color_ = {255, 105, 180};  // Sakura pink default
    uint8_t brightness_ = 45;           // 0..100
    uint8_t speed_ = 50;                // 1..100

    std::array<Rgb, kLedCount> custom_pixels_ = {{
        {255, 95, 162}, {255, 140, 120}, {255, 200, 90},
        {110, 235, 165}, {80, 210, 255}, {120, 145, 255},
        {185, 110, 255}, {245, 100, 220}, {255, 235, 245},
    }};
    std::array<Rgb, kLedCount> live_pixels_ = {};
    std::array<uint8_t, kLedCount> sparkle_energy_ = {};

    float phase_ = 0.0f;
    uint32_t rng_state_ = 0x9E3779B9u;

    // Solder test state
    Mode saved_mode_before_test_ = Mode::kRainbow;
    bool saved_power_before_test_ = true;
    int test_step_ = 0;
    int test_tick_ = 0;

    static void OnTimerStatic(void* arg) {
        auto* self = static_cast<NekoLedRing*>(arg);
        std::lock_guard<std::mutex> lock(self->mutex_);
        self->RenderFrameLocked();
    }

    uint32_t NextRand() {
        rng_state_ ^= rng_state_ << 13;
        rng_state_ ^= rng_state_ >> 17;
        rng_state_ ^= rng_state_ << 5;
        return rng_state_;
    }

    static Rgb HsvToRgb(float h_deg, float s, float v) {
        while (h_deg < 0.0f) h_deg += 360.0f;
        while (h_deg >= 360.0f) h_deg -= 360.0f;
        float c = v * s;
        float x = c * (1.0f - fabsf(fmodf(h_deg / 60.0f, 2.0f) - 1.0f));
        float m = v - c;
        float rf = 0, gf = 0, bf = 0;
        if (h_deg < 60.0f) { rf = c; gf = x; }
        else if (h_deg < 120.0f) { rf = x; gf = c; }
        else if (h_deg < 180.0f) { gf = c; bf = x; }
        else if (h_deg < 240.0f) { gf = x; bf = c; }
        else if (h_deg < 300.0f) { rf = x; bf = c; }
        else { rf = c; bf = x; }
        return {
            static_cast<uint8_t>(std::clamp(static_cast<int>((rf + m) * 255.0f), 0, 255)),
            static_cast<uint8_t>(std::clamp(static_cast<int>((gf + m) * 255.0f), 0, 255)),
            static_cast<uint8_t>(std::clamp(static_cast<int>((bf + m) * 255.0f), 0, 255)),
        };
    }

    static Rgb ScaleRgb(Rgb c, float factor) {
        factor = std::clamp(factor, 0.0f, 1.0f);
        return {
            static_cast<uint8_t>(c.r * factor),
            static_cast<uint8_t>(c.g * factor),
            static_cast<uint8_t>(c.b * factor),
        };
    }

    static Rgb LerpRgb(Rgb a, Rgb b, float t) {
        t = std::clamp(t, 0.0f, 1.0f);
        return {
            static_cast<uint8_t>(a.r + (b.r - a.r) * t),
            static_cast<uint8_t>(a.g + (b.g - a.g) * t),
            static_cast<uint8_t>(a.b + (b.b - a.b) * t),
        };
    }

    static bool ParseHexColor(const char* s, Rgb& out) {
        if (!s) return false;
        if (*s == '#') ++s;
        if (strlen(s) != 6) return false;
        unsigned int r = 0, g = 0, b = 0;
        if (sscanf(s, "%02x%02x%02x", &r, &g, &b) != 3) return false;
        out = {static_cast<uint8_t>(r), static_cast<uint8_t>(g), static_cast<uint8_t>(b)};
        return true;
    }

    static bool ParseColorOrName(const std::string& str, Rgb& out) {
        if (ParseHexColor(str.c_str(), out)) return true;
        if (str == "pink" || str == "sakura") { out = {255, 105, 180}; return true; }
        if (str == "red") { out = {255, 45, 45}; return true; }
        if (str == "orange" || str == "warm") { out = {255, 145, 40}; return true; }
        if (str == "yellow") { out = {255, 220, 40}; return true; }
        if (str == "green" || str == "mint") { out = {60, 235, 145}; return true; }
        if (str == "cyan") { out = {40, 225, 255}; return true; }
        if (str == "blue") { out = {55, 125, 255}; return true; }
        if (str == "purple" || str == "violet") { out = {175, 75, 255}; return true; }
        if (str == "white") { out = {255, 248, 235}; return true; }
        return false;
    }

    void RenderFrameLocked() {
        if (strip_ == nullptr) return;

        if (!power_ || night_suppressed_ || brightness_ == 0) {
            for (int i = 0; i < kLedCount; ++i) {
                live_pixels_[i] = {0, 0, 0};
            }
            led_strip_clear(strip_);
            return;
        }

        // Advance phase smoothly according to speed (1..100)
        float speed_mult = 0.25f + (static_cast<float>(speed_) / 100.0f) * 2.75f;
        phase_ += 0.045f * speed_mult;
        if (phase_ > 6283.185f) {
            phase_ -= 6283.185f;
        }

        switch (mode_) {
            case Mode::kSolid: {
                for (int i = 0; i < kLedCount; ++i) {
                    live_pixels_[i] = base_color_;
                }
                break;
            }
            case Mode::kBreathe: {
                float wave = 0.5f - 0.5f * cosf(phase_ * 1.1f);
                float k = 0.08f + 0.92f * (wave * wave);
                Rgb c = ScaleRgb(base_color_, k);
                for (int i = 0; i < kLedCount; ++i) {
                    live_pixels_[i] = c;
                }
                break;
            }
            case Mode::kRainbow: {
                float base_hue = fmodf(phase_ * 28.0f, 360.0f);
                for (int i = 0; i < kLedCount; ++i) {
                    float h = base_hue + (360.0f / kLedCount) * i;
                    live_pixels_[i] = HsvToRgb(h, 1.0f, 1.0f);
                }
                break;
            }
            case Mode::kChase: {
                float head = fmodf(phase_ * 2.2f, static_cast<float>(kLedCount));
                for (int i = 0; i < kLedCount; ++i) {
                    float dist = head - static_cast<float>(i);
                    if (dist < 0.0f) dist += kLedCount;
                    float tail = (dist < 4.5f) ? expf(-dist * 0.95f) : 0.05f;
                    live_pixels_[i] = ScaleRgb(base_color_, std::max(0.05f, tail));
                }
                break;
            }
            case Mode::kSparkle: {
                if ((NextRand() % 4) == 0) {
                    int idx = static_cast<int>(NextRand() % kLedCount);
                    sparkle_energy_[idx] = 255;
                }
                for (int i = 0; i < kLedCount; ++i) {
                    float e = sparkle_energy_[i] / 255.0f;
                    Rgb base_dim = ScaleRgb(base_color_, 0.25f);
                    Rgb flash = {255, 250, 255};
                    live_pixels_[i] = LerpRgb(base_dim, flash, e);
                    sparkle_energy_[i] = static_cast<uint8_t>(sparkle_energy_[i] * 0.84f);
                }
                break;
            }
            case Mode::kAurora: {
                const Rgb c1 = {32, 235, 210};   // Aurora cyan
                const Rgb c2 = {155, 75, 255};   // Violet
                const Rgb c3 = {255, 95, 185};   // Sakura pink
                for (int i = 0; i < kLedCount; ++i) {
                    float a = phase_ * 0.85f + i * 0.72f;
                    float t1 = 0.5f + 0.5f * sinf(a);
                    float t2 = 0.5f + 0.5f * cosf(a * 0.63f + 1.2f);
                    Rgb mix = LerpRgb(c1, c2, t1);
                    live_pixels_[i] = LerpRgb(mix, c3, t2 * 0.65f);
                }
                break;
            }
            case Mode::kFollowAi: {
                RenderFollowAiLocked();
                break;
            }
            case Mode::kCustom: {
                live_pixels_ = custom_pixels_;
                break;
            }
            case Mode::kTest: {
                RenderSolderTestLocked();
                break;
            }
        }

        // Apply safety-capped brightness scaling (perceptual curve for low end)
        float norm_b = static_cast<float>(brightness_) / 100.0f;
        float hw_scale = (norm_b * norm_b * 0.5f + norm_b * 0.5f) * (static_cast<float>(kMaxDuty) / 255.0f);
        for (int i = 0; i < kLedCount; ++i) {
            uint8_t r = static_cast<uint8_t>(std::min(255.0f, live_pixels_[i].r * hw_scale));
            uint8_t g = static_cast<uint8_t>(std::min(255.0f, live_pixels_[i].g * hw_scale));
            uint8_t b = static_cast<uint8_t>(std::min(255.0f, live_pixels_[i].b * hw_scale));
            led_strip_set_pixel(strip_, i, r, g, b);
        }
        led_strip_refresh(strip_);
    }

    void RenderFollowAiLocked() {
        auto& app = Application::GetInstance();
        auto state = app.GetDeviceState();
        switch (state) {
            case kDeviceStateStarting:
            case kDeviceStateWifiConfiguring:
            case kDeviceStateConnecting: {
                float head = fmodf(phase_ * 2.5f, static_cast<float>(kLedCount));
                for (int i = 0; i < kLedCount; ++i) {
                    float d = head - i;
                    if (d < 0) d += kLedCount;
                    float k = (d < 3.5f) ? expf(-d * 0.9f) : 0.08f;
                    live_pixels_[i] = ScaleRgb({55, 165, 255}, k);
                }
                break;
            }
            case kDeviceStateListening:
            case kDeviceStateAudioTesting: {
                float rate = app.IsVoiceDetected() ? 3.8f : 1.6f;
                float pulse = 0.25f + 0.75f * (0.5f + 0.5f * sinf(phase_ * rate));
                Rgb col = app.IsVoiceDetected() ? Rgb{255, 70, 120} : Rgb{255, 110, 165};
                for (int i = 0; i < kLedCount; ++i) {
                    live_pixels_[i] = ScaleRgb(col, pulse);
                }
                break;
            }
            case kDeviceStateSpeaking:
            case kDeviceStateNotifying: {
                for (int i = 0; i < kLedCount; ++i) {
                    float w = 0.5f + 0.5f * sinf(phase_ * 2.6f + i * 0.9f);
                    live_pixels_[i] = LerpRgb({70, 235, 195}, {255, 115, 200}, w);
                }
                break;
            }
            case kDeviceStateIdle:
            default: {
                float wave = 0.14f + 0.28f * (0.5f + 0.5f * sinf(phase_ * 0.75f));
                for (int i = 0; i < kLedCount; ++i) {
                    live_pixels_[i] = ScaleRgb(base_color_, wave);
                }
                break;
            }
        }
    }

    void RenderSolderTestLocked() {
        // 3 phases (R, G, B) * 9 LEDs = 27 steps, plus 3 steps all-white = 30 steps total.
        // Each step lasts 6 frames (~200ms).
        constexpr int kTicksPerStep = 6;
        constexpr int kTotalSteps = kLedCount * 3 + 4;

        for (int i = 0; i < kLedCount; ++i) {
            live_pixels_[i] = {0, 0, 0};
        }

        if (test_step_ < kLedCount) {
            live_pixels_[test_step_] = {255, 0, 0};
        } else if (test_step_ < kLedCount * 2) {
            live_pixels_[test_step_ - kLedCount] = {0, 255, 0};
        } else if (test_step_ < kLedCount * 3) {
            live_pixels_[test_step_ - kLedCount * 2] = {0, 0, 255};
        } else {
            for (int i = 0; i < kLedCount; ++i) {
                live_pixels_[i] = {255, 240, 220};
            }
        }

        test_tick_++;
        if (test_tick_ >= kTicksPerStep) {
            test_tick_ = 0;
            test_step_++;
            if (test_step_ >= kTotalSteps) {
                mode_ = saved_mode_before_test_;
                power_ = saved_power_before_test_;
                test_step_ = 0;
            }
        }
    }

    void LoadFromNvs() {
        Settings s("led_ring", false);
        if (s.GetInt("inited", 0) == 0) {
            return;  // Keep vibrant rainbow defaults on first boot
        }
        power_ = s.GetInt("power", 1) != 0;
        int m = s.GetInt("mode", static_cast<int>(Mode::kRainbow));
        if (m >= 0 && m <= static_cast<int>(Mode::kCustom)) {
            mode_ = static_cast<Mode>(m);
        }
        brightness_ = static_cast<uint8_t>(std::clamp<int>(s.GetInt("bright", 45), 0, 100));
        speed_ = static_cast<uint8_t>(std::clamp<int>(s.GetInt("speed", 50), 1, 100));
        base_color_.r = static_cast<uint8_t>(std::clamp<int>(s.GetInt("r", 255), 0, 255));
        base_color_.g = static_cast<uint8_t>(std::clamp<int>(s.GetInt("g", 105), 0, 255));
        base_color_.b = static_cast<uint8_t>(std::clamp<int>(s.GetInt("b", 180), 0, 255));

        std::string custom_hex = s.GetString("custom", "");
        if (custom_hex.size() == kLedCount * 6) {
            for (int i = 0; i < kLedCount; ++i) {
                char seg[7] = {};
                memcpy(seg, custom_hex.data() + i * 6, 6);
                Rgb parsed;
                if (ParseHexColor(seg, parsed)) {
                    custom_pixels_[i] = parsed;
                }
            }
        }
    }

    void SaveToNvs() {
        bool pw;
        Mode md;
        uint8_t br, sp;
        Rgb col;
        std::array<Rgb, kLedCount> px;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            pw = power_;
            md = (mode_ == Mode::kTest) ? saved_mode_before_test_ : mode_;
            br = brightness_;
            sp = speed_;
            col = base_color_;
            px = custom_pixels_;
        }

        Settings s("led_ring", true);
        s.SetInt("inited", 1);
        s.SetInt("power", pw ? 1 : 0);
        s.SetInt("mode", static_cast<int>(md));
        s.SetInt("bright", br);
        s.SetInt("speed", sp);
        s.SetInt("r", col.r);
        s.SetInt("g", col.g);
        s.SetInt("b", col.b);

        char hex_all[kLedCount * 6 + 1];
        for (int i = 0; i < kLedCount; ++i) {
            snprintf(hex_all + i * 6, 7, "%02x%02x%02x", px[i].r, px[i].g, px[i].b);
        }
        s.SetString("custom", hex_all);
    }
};

#endif  // NEKO_LED_RING_H
