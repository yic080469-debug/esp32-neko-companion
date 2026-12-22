#ifndef NEKO_LED_WEB_H
#define NEKO_LED_WEB_H

#include "application.h"
#include "audio_codec.h"
#include "neko_desk_display.h"
#include "neko_gimbal.h"
#include "neko_chassis.h"
#include "neko_led_ring.h"
#include "settings.h"
#include "xiaoai_music_client.h"

#include <algorithm>
#include <atomic>
#include <cJSON.h>
#include <cstring>
#include <esp_heap_caps.h>
#include <esp_http_server.h>
#include <esp_log.h>
#include <esp_ota_ops.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <functional>
#include <string>
#include <wifi_manager.h>

class NekoLedWebServer {
public:
    static constexpr uint16_t kPort = 8080;

    explicit NekoLedWebServer(NekoLedRing& ring) : ring_(ring) {}

    void AttachDesk(NekoDeskDisplay* display, XiaoAiMusicClient* xiaoai,
                    NekoGimbal* gimbal = nullptr, NekoChassis* chassis = nullptr) {
        display_ = display;
        xiaoai_ = xiaoai;
        gimbal_ = gimbal;
        chassis_ = chassis;
    }

    ~NekoLedWebServer() {
        Stop();
        if (watch_timer_ != nullptr) {
            esp_timer_stop(watch_timer_);
            esp_timer_delete(watch_timer_);
            watch_timer_ = nullptr;
        }
    }

    void StartWhenWifiReady(std::function<void(const std::string&)> on_ready = nullptr) {
        on_ready_ = std::move(on_ready);
        if (watch_timer_ != nullptr) {
            return;
        }
        esp_timer_create_args_t args = {};
        args.callback = [](void* arg) {
            auto* self = static_cast<NekoLedWebServer*>(arg);
            self->CheckWifiAndStart();
        };
        args.arg = this;
        args.dispatch_method = ESP_TIMER_TASK;
        args.name = "neko_led_web_watch";
        args.skip_unhandled_events = true;
        if (esp_timer_create(&args, &watch_timer_) == ESP_OK) {
            esp_timer_start_periodic(watch_timer_, 2000 * 1000);
        }
    }

    bool Start() {
        if (server_ != nullptr) {
            return true;
        }

        httpd_config_t config = HTTPD_DEFAULT_CONFIG();
        config.server_port = kPort;
        config.ctrl_port = 32769;
        config.stack_size = 8192;
        config.max_uri_handlers = 22;
        config.lru_purge_enable = true;
        config.recv_wait_timeout = 30;
        config.send_wait_timeout = 15;

        esp_err_t err = httpd_start(&server_, &config);
        if (err != ESP_OK) {
            ESP_LOGE(kTag, "Failed to start Web server on port %u: %s",
                     static_cast<unsigned>(kPort), esp_err_to_name(err));
            server_ = nullptr;
            return false;
        }

        const httpd_uri_t routes[] = {
            {"/", HTTP_GET, HandleRoot, this},
            {"/api/led/state", HTTP_GET, HandleGetState, this},
            {"/api/led/set", HTTP_POST, HandleSetState, this},
            {"/api/led/test", HTTP_POST, HandleSolderTest, this},
            {"/api/audio/state", HTTP_GET, HandleGetAudioState, this},
            {"/api/audio/set", HTTP_POST, HandleSetAudioState, this},
            {"/api/desk/state", HTTP_GET, HandleGetDeskState, this},
            {"/api/desk/cmd", HTTP_POST, HandleDeskCmd, this},
            {"/api/ota/upload", HTTP_POST, HandleOtaUpload, this},
            {"/api/ota/url", HTTP_POST, HandleOtaUrl, this},
            {"/api/led/state", HTTP_OPTIONS, HandleOptions, this},
            {"/api/led/set", HTTP_OPTIONS, HandleOptions, this},
            {"/api/led/test", HTTP_OPTIONS, HandleOptions, this},
            {"/api/audio/state", HTTP_OPTIONS, HandleOptions, this},
            {"/api/audio/set", HTTP_OPTIONS, HandleOptions, this},
            {"/api/desk/state", HTTP_OPTIONS, HandleOptions, this},
            {"/api/desk/cmd", HTTP_OPTIONS, HandleOptions, this},
            {"/api/ota/upload", HTTP_OPTIONS, HandleOptions, this},
            {"/api/ota/url", HTTP_OPTIONS, HandleOptions, this},
        };
        for (const auto& r : routes) {
            httpd_register_uri_handler(server_, &r);
        }

        auto& wifi = WifiManager::GetInstance();
        std::string ip = wifi.GetIpAddress();
        std::string url = "http://" + ip + ":" + std::to_string(kPort);
        ESP_LOGI(kTag, "====================================================");
        ESP_LOGI(kTag, "Neko All-in-One Control Studio ready: %s", url.c_str());
        ESP_LOGI(kTag, "====================================================");
        if (on_ready_) {
            on_ready_(url);
        }
        StartCloudBridge();
        return true;
    }

    void StartCloudBridge() {
        bool expected = false;
        if (!cloud_bridge_started_.compare_exchange_strong(expected, true)) {
            return;
        }
        xTaskCreate(CloudBridgeTask, "neko_cloud_poll", 6144, this, 2, nullptr);
    }

    void Stop() {
        if (server_ != nullptr) {
            httpd_stop(server_);
            server_ = nullptr;
        }
    }

    std::string GetUrl() const {
        auto& wifi = WifiManager::GetInstance();
        if (!wifi.IsConnected()) {
            return "";
        }
        return "http://" + wifi.GetIpAddress() + ":" + std::to_string(kPort);
    }

private:
    static constexpr const char* kTag = "NekoWeb";

    NekoLedRing& ring_;
    NekoDeskDisplay* display_ = nullptr;
    XiaoAiMusicClient* xiaoai_ = nullptr;
    NekoGimbal* gimbal_ = nullptr;
    NekoChassis* chassis_ = nullptr;
    httpd_handle_t server_ = nullptr;
    esp_timer_handle_t watch_timer_ = nullptr;
    std::atomic<bool> start_scheduled_{false};
    std::atomic<bool> cloud_bridge_started_{false};
    std::function<void(const std::string&)> on_ready_;

    void CheckWifiAndStart() {
        if (server_ != nullptr) {
            if (watch_timer_ != nullptr) {
                esp_timer_stop(watch_timer_);
            }
            return;
        }
        auto& wifi = WifiManager::GetInstance();
        if (!wifi.IsConnected() || wifi.IsConfigMode()) {
            return;
        }
        std::string ip = wifi.GetIpAddress();
        if (ip.empty() || ip == "0.0.0.0") {
            return;
        }
        bool expected = false;
        if (start_scheduled_.compare_exchange_strong(expected, true)) {
            Application::GetInstance().Schedule([this]() {
                if (Start()) {
                    if (watch_timer_ != nullptr) {
                        esp_timer_stop(watch_timer_);
                    }
                } else {
                    start_scheduled_.store(false);
                }
            });
        }
    }

    static const char* PageToStr(DeskPage p) {
        switch (p) {
            case DeskPage::kClock: return "clock";
            case DeskPage::kPomodoro: return "pomodoro";
            case DeskPage::kMemo: return "memo";
            case DeskPage::kMusic: return "music";
            default: return "chat";
        }
    }

    static void AddCorsHeaders(httpd_req_t* req) {
        httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
        httpd_resp_set_hdr(req, "Access-Control-Allow-Methods", "GET, POST, OPTIONS");
        httpd_resp_set_hdr(req, "Access-Control-Allow-Headers", "Content-Type");
        httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    }

    static bool ReadSmallBody(httpd_req_t* req, std::string& out, int max_len = 2048) {
        int total = req->content_len;
        if (total <= 0 || total > max_len) {
            return false;
        }
        out.assign(total, '\0');
        int off = 0;
        while (off < total) {
            int got = httpd_req_recv(req, out.data() + off, total - off);
            if (got <= 0) {
                if (got == HTTPD_SOCK_ERR_TIMEOUT) continue;
                return false;
            }
            off += got;
        }
        return true;
    }

    static void AddRawJsonField(cJSON* obj, const char* key, const std::string& json_str) {
        cJSON* parsed = cJSON_Parse(json_str.c_str());
        if (parsed != nullptr) {
            cJSON_AddItemToObject(obj, key, parsed);
        }
    }

    static esp_err_t HandleOptions(httpd_req_t* req) {
        AddCorsHeaders(req);
        httpd_resp_set_status(req, "204 No Content");
        return httpd_resp_send(req, nullptr, 0);
    }

    static esp_err_t HandleRoot(httpd_req_t* req) {
        httpd_resp_set_type(req, "text/html; charset=utf-8");
        httpd_resp_set_hdr(req, "Cache-Control", "no-cache");
        return httpd_resp_send(req, kHtmlPage, HTTPD_RESP_USE_STRLEN);
    }

    static std::string BuildFullStatusJson(NekoLedWebServer* self) {
        std::string base = self->ring_.GetStateJson();
        cJSON* root = cJSON_Parse(base.c_str());
        if (root == nullptr) {
            return base;
        }
        auto& wifi = WifiManager::GetInstance();
        auto& board = Board::GetInstance();
        cJSON_AddStringToObject(root, "ip", wifi.GetIpAddress().c_str());
        cJSON_AddStringToObject(root, "ssid", wifi.GetSsid().c_str());
        cJSON_AddNumberToObject(root, "rssi", wifi.GetRssi());
        cJSON_AddNumberToObject(root, "port", kPort);
        if (auto* codec = board.GetAudioCodec()) {
            cJSON_AddNumberToObject(root, "xiaozhi_volume", codec->output_volume());
        }
        if (auto* bl = board.GetBacklight()) {
            cJSON_AddNumberToObject(root, "brightness_lcd", bl->brightness());
        }
        cJSON_AddNumberToObject(root, "xiaoai_max_volume", XiaoAiMusicClient::GetMaxSafeVolume());
        if (self->display_ != nullptr) {
            cJSON_AddStringToObject(root, "page", PageToStr(self->display_->GetPage()));
            cJSON_AddBoolToObject(root, "night_mode", self->display_->IsNightMode());
        }
        Settings disp_s("display", false);
        cJSON_AddStringToObject(root, "theme", disp_s.GetString("theme", "dark").c_str());
        if (const esp_partition_t* p = esp_ota_get_running_partition()) {
            cJSON_AddStringToObject(root, "ota_partition", p->label);
        }
        cJSON_AddNumberToObject(root, "free_heap_kb", static_cast<int>(esp_get_free_heap_size() / 1024));
        cJSON_AddNumberToObject(root, "free_psram_kb",
                                static_cast<int>(heap_caps_get_free_size(MALLOC_CAP_SPIRAM) / 1024));

        auto dev_state = Application::GetInstance().GetDeviceState();
        const char* state_str = "idle";
        switch (dev_state) {
            case kDeviceStateStarting: state_str = "starting"; break;
            case kDeviceStateWifiConfiguring: state_str = "configuring"; break;
            case kDeviceStateConnecting: state_str = "connecting"; break;
            case kDeviceStateListening: state_str = "listening"; break;
            case kDeviceStateSpeaking: state_str = "speaking"; break;
            case kDeviceStateNotifying: state_str = "notifying"; break;
            default: state_str = "idle"; break;
        }
        cJSON_AddStringToObject(root, "device_state", state_str);

        char* raw = cJSON_PrintUnformatted(root);
        std::string out = raw ? raw : base;
        if (raw) cJSON_free(raw);
        cJSON_Delete(root);
        return out;
    }

    static esp_err_t HandleGetState(httpd_req_t* req) {
        auto* self = static_cast<NekoLedWebServer*>(req->user_ctx);
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        std::string json = BuildFullStatusJson(self);
        return httpd_resp_send(req, json.c_str(), json.size());
    }

    static esp_err_t HandleSetState(httpd_req_t* req) {
        auto* self = static_cast<NekoLedWebServer*>(req->user_ctx);
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        std::string body;
        if (!ReadSmallBody(req, body, 2048)) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"error\":\"invalid body\"}");
        }
        self->ring_.ApplyJsonCommand(body, true);
        std::string out = BuildFullStatusJson(self);
        return httpd_resp_send(req, out.c_str(), out.size());
    }

    static esp_err_t HandleSolderTest(httpd_req_t* req) {
        auto* self = static_cast<NekoLedWebServer*>(req->user_ctx);
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        self->ring_.StartSolderTest();
        std::string out = BuildFullStatusJson(self);
        return httpd_resp_send(req, out.c_str(), out.size());
    }

    static esp_err_t HandleGetAudioState(httpd_req_t* req) {
        auto* self = static_cast<NekoLedWebServer*>(req->user_ctx);
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        int xz_vol = 0;
        if (auto* codec = Board::GetInstance().GetAudioCodec()) {
            xz_vol = codec->output_volume();
        }
        XiaoAiMusicClient local_xm;
        XiaoAiMusicClient& xm = self->xiaoai_ ? *self->xiaoai_ : local_xm;
        int xa_vol = -1;
        bool xa_ok = xm.GetVolume(xa_vol, 3500);
        XiaoAiMusicStatus mstat;
        bool m_ok = xm.FetchStatus(mstat, 3000);
        int xa_max = XiaoAiMusicClient::GetMaxSafeVolume();

        cJSON* root = cJSON_CreateObject();
        cJSON_AddBoolToObject(root, "ok", true);
        cJSON_AddNumberToObject(root, "xiaozhi_volume", xz_vol);
        cJSON_AddNumberToObject(root, "xiaoai_volume", xa_vol);
        cJSON_AddBoolToObject(root, "xiaoai_online", xa_ok || m_ok);
        cJSON_AddNumberToObject(root, "xiaoai_max_volume", xa_max);
        cJSON_AddBoolToObject(root, "is_playing", mstat.is_playing);
        cJSON_AddStringToObject(root, "cur_music", mstat.cur_music.c_str());
        cJSON_AddStringToObject(root, "cur_playlist", mstat.cur_playlist.c_str());
        cJSON_AddNumberToObject(root, "offset", mstat.offset);
        cJSON_AddNumberToObject(root, "duration", mstat.duration);

        Settings xs("xiaoai", false);
        std::string srv = xs.GetString("base_url", XiaoAiMusicClient::kDefaultBaseUrl);
        if (srv.empty() || srv == "http://192.168.1.3:8090" || srv == "http://192.168.1.4:8090") {
            srv = XiaoAiMusicClient::kDefaultBaseUrl;
        }
        cJSON_AddStringToObject(root, "xiaoai_server", srv.c_str());

        char* raw = cJSON_PrintUnformatted(root);
        std::string out = raw ? raw : "{\"ok\":false}";
        if (raw) cJSON_free(raw);
        cJSON_Delete(root);
        return httpd_resp_send(req, out.c_str(), out.size());
    }

    static esp_err_t HandleSetAudioState(httpd_req_t* req) {
        auto* self = static_cast<NekoLedWebServer*>(req->user_ctx);
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        std::string body;
        if (!ReadSmallBody(req, body, 1024)) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"invalid body\"}");
        }
        cJSON* root = cJSON_Parse(body.c_str());
        if (!root || !cJSON_IsObject(root)) {
            if (root) cJSON_Delete(root);
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"invalid json\"}");
        }

        cJSON* resp = cJSON_CreateObject();
        cJSON_AddBoolToObject(resp, "ok", true);

        if (auto* item = cJSON_GetObjectItemCaseSensitive(root, "xiaozhi_volume"); cJSON_IsNumber(item)) {
            int v = std::clamp(static_cast<int>(item->valuedouble), 0, 100);
            if (auto* codec = Board::GetInstance().GetAudioCodec()) {
                codec->SetOutputVolume(v);
                cJSON_AddNumberToObject(resp, "xiaozhi_volume", codec->output_volume());
            }
        }
        if (auto* item = cJSON_GetObjectItemCaseSensitive(root, "xiaoai_max_volume"); cJSON_IsNumber(item)) {
            int cap = XiaoAiMusicClient::SetMaxSafeVolume(static_cast<int>(item->valuedouble));
            cJSON_AddNumberToObject(resp, "xiaoai_max_volume", cap);
        }
        if (auto* item = cJSON_GetObjectItemCaseSensitive(root, "xiaoai_volume"); cJSON_IsNumber(item)) {
            int applied = 0;
            XiaoAiMusicClient local_xm;
            XiaoAiMusicClient& xm = self->xiaoai_ ? *self->xiaoai_ : local_xm;
            bool ok = xm.SetVolume(static_cast<int>(item->valuedouble), false, applied, 4000);
            cJSON_AddBoolToObject(resp, "xiaoai_ok", ok);
            cJSON_AddNumberToObject(resp, "xiaoai_volume", applied);
        }
        cJSON_Delete(root);

        char* raw = cJSON_PrintUnformatted(resp);
        std::string out = raw ? raw : "{\"ok\":true}";
        if (raw) cJSON_free(raw);
        cJSON_Delete(resp);
        return httpd_resp_send(req, out.c_str(), out.size());
    }

    static std::string BuildCloudTelemetryJson(NekoLedWebServer* self) {
        std::string base = BuildFullStatusJson(self);
        cJSON* root = cJSON_Parse(base.c_str());
        if (root == nullptr) return base;
        if (self->display_ != nullptr) {
            AddRawJsonField(root, "pomodoro", self->display_->GetPomodoroStatusJson());
            AddRawJsonField(root, "alarms", self->display_->ManageAlarms("list", 0));
            AddRawJsonField(root, "memos", self->display_->ManageMemos("list", "", 0));
            AddRawJsonField(root, "neko", self->display_->GetNekoStatusJson());
            AddRawJsonField(root, "kittens", self->display_->ManageKittens("list", 0, "random", 0));
        }
        if (self->gimbal_ != nullptr) {
            AddRawJsonField(root, "gimbal", self->gimbal_->GetStateJson());
        }
        if (self->chassis_ != nullptr) {
            AddRawJsonField(root, "chassis", self->chassis_->GetStateJson());
        }
        char* raw = cJSON_PrintUnformatted(root);
        std::string out = raw ? raw : base;
        if (raw) cJSON_free(raw);
        cJSON_Delete(root);
        return out;
    }

    static void ExecuteCloudCommand(NekoLedWebServer* self, cJSON* cmd_obj) {
        if (!cmd_obj || !cJSON_IsObject(cmd_obj)) return;
        std::string type = GetStrField(cmd_obj, "type");
        cJSON* payload = cJSON_GetObjectItemCaseSensitive(cmd_obj, "payload");
        if (!payload || !cJSON_IsObject(payload)) return;

        if (type == "led") {
            char* raw = cJSON_PrintUnformatted(payload);
            if (raw) {
                self->ring_.ApplyJsonCommand(raw, true);
                cJSON_free(raw);
            }
        } else if (type == "audio") {
            if (auto* item = cJSON_GetObjectItemCaseSensitive(payload, "xiaozhi_volume"); cJSON_IsNumber(item)) {
                int v = std::clamp(static_cast<int>(item->valuedouble), 0, 100);
                if (auto* codec = Board::GetInstance().GetAudioCodec()) {
                    codec->SetOutputVolume(v);
                }
            }
            if (auto* item = cJSON_GetObjectItemCaseSensitive(payload, "xiaoai_max_volume"); cJSON_IsNumber(item)) {
                XiaoAiMusicClient::SetMaxSafeVolume(static_cast<int>(item->valuedouble));
            }
            if (auto* item = cJSON_GetObjectItemCaseSensitive(payload, "xiaoai_volume"); cJSON_IsNumber(item)) {
                int applied = 0;
                XiaoAiMusicClient local_xm;
                XiaoAiMusicClient& xm = self->xiaoai_ ? *self->xiaoai_ : local_xm;
                xm.SetVolume(static_cast<int>(item->valuedouble), false, applied, 4000);
            }
        } else if (type == "desk") {
            ExecuteDeskObj(self, payload);
        } else if (type == "ota_url") {
            std::string url = GetStrField(payload, "url");
            if (url.rfind("http://", 0) == 0 || url.rfind("https://", 0) == 0) {
                ESP_LOGI(kTag, "Cloud remote OTA triggered: %s", url.c_str());
                Application::GetInstance().Schedule([url]() {
                    Application::GetInstance().UpgradeFirmware(url, "CloudOTA");
                });
            }
        }
    }

    static void CloudBridgeTask(void* arg) {
        auto* self = static_cast<NekoLedWebServer*>(arg);
        vTaskDelay(pdMS_TO_TICKS(2500));
        while (true) {
            bool had_cmd = false;
            auto& wifi = WifiManager::GetInstance();
            if (wifi.IsConnected() && !wifi.IsConfigMode()) {
                std::string body = BuildCloudTelemetryJson(self);
                std::string resp;
                XiaoAiMusicClient xm;
                if (xm.PostHubJson("/api/esp32/poll", body, resp, 4000)) {
                    cJSON* parsed = cJSON_Parse(resp.c_str());
                    if (parsed && cJSON_IsObject(parsed)) {
                        cJSON* cmds = cJSON_GetObjectItemCaseSensitive(parsed, "commands");
                        if (cJSON_IsArray(cmds)) {
                            cJSON* item = nullptr;
                            cJSON_ArrayForEach(item, cmds) {
                                ExecuteCloudCommand(self, item);
                                had_cmd = true;
                            }
                        }
                    }
                    if (parsed) cJSON_Delete(parsed);
                }
            }
            vTaskDelay(pdMS_TO_TICKS(had_cmd ? 400 : 3000));
        }
    }

    static esp_err_t HandleGetDeskState(httpd_req_t* req) {
        auto* self = static_cast<NekoLedWebServer*>(req->user_ctx);
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        cJSON* root = cJSON_CreateObject();
        cJSON_AddBoolToObject(root, "ok", self->display_ != nullptr);
        if (auto* bl = Board::GetInstance().GetBacklight()) {
            cJSON_AddNumberToObject(root, "brightness", bl->brightness());
        }
        Settings disp_s("display", false);
        cJSON_AddStringToObject(root, "theme", disp_s.GetString("theme", "dark").c_str());

        if (self->display_ != nullptr) {
            cJSON_AddStringToObject(root, "page", PageToStr(self->display_->GetPage()));
            cJSON_AddBoolToObject(root, "night_mode", self->display_->IsNightMode());
            AddRawJsonField(root, "pomodoro", self->display_->GetPomodoroStatusJson());
            AddRawJsonField(root, "alarms", self->display_->ManageAlarms("list", 0));
            AddRawJsonField(root, "memos", self->display_->ManageMemos("list", "", 0));
            AddRawJsonField(root, "neko", self->display_->GetNekoStatusJson());
            AddRawJsonField(root, "kittens", self->display_->ManageKittens("list", 0, "random", 0));
        }
        if (self->gimbal_ != nullptr) {
            AddRawJsonField(root, "gimbal", self->gimbal_->GetStateJson());
        }
        if (self->chassis_ != nullptr) {
            AddRawJsonField(root, "chassis", self->chassis_->GetStateJson());
        }
        char* raw = cJSON_PrintUnformatted(root);
        std::string out = raw ? raw : "{\"ok\":false}";
        if (raw) cJSON_free(raw);
        cJSON_Delete(root);
        return httpd_resp_send(req, out.c_str(), out.size());
    }

    static std::string GetStrField(cJSON* obj, const char* key, const std::string& def = "") {
        auto* it = cJSON_GetObjectItemCaseSensitive(obj, key);
        return (cJSON_IsString(it) && it->valuestring != nullptr) ? std::string(it->valuestring) : def;
    }

    static int GetIntField(cJSON* obj, const char* key, int def = 0) {
        auto* it = cJSON_GetObjectItemCaseSensitive(obj, key);
        return cJSON_IsNumber(it) ? static_cast<int>(it->valuedouble) : def;
    }

    static bool GetBoolField(cJSON* obj, const char* key, bool def = false) {
        auto* it = cJSON_GetObjectItemCaseSensitive(obj, key);
        if (cJSON_IsBool(it)) return cJSON_IsTrue(it);
        return def;
    }

    static std::string ExecuteDeskObj(NekoLedWebServer* self, cJSON* root) {
        std::string cmd = GetStrField(root, "cmd");
        std::string res = "{\"ok\":true}";

        if (cmd == "sys_reboot") {
            esp_timer_handle_t rt = nullptr;
            esp_timer_create_args_t ta = {};
            ta.callback = [](void*) { esp_restart(); };
            ta.name = "web_reboot";
            if (esp_timer_create(&ta, &rt) == ESP_OK) {
                esp_timer_start_once(rt, 500 * 1000);
            } else {
                esp_restart();
            }
            return "{\"ok\":true,\"message\":\"rebooting\"}";
        } else if (cmd == "set_brightness") {
            int br = std::clamp(GetIntField(root, "brightness", 80), 0, 100);
            if (auto* bl = Board::GetInstance().GetBacklight()) {
                bl->SetBrightness(static_cast<uint8_t>(br), true);
            }
            res = "{\"ok\":true,\"brightness\":" + std::to_string(br) + "}";
        } else if (cmd == "set_theme" && self->display_) {
            std::string th = GetStrField(root, "theme", "dark");
            if (auto* theme = LvglThemeManager::GetInstance().GetTheme(th)) {
                self->display_->SetTheme(theme);
                Settings s("display", true);
                s.SetString("theme", th);
                res = "{\"ok\":true,\"theme\":\"" + th + "\"}";
            } else {
                res = "{\"ok\":false,\"error\":\"unknown theme\"}";
            }
        } else if (cmd == "switch_page" && self->display_) {
            std::string p = GetStrField(root, "page", "chat");
            if (p == "clock") self->display_->SetPage(DeskPage::kClock);
            else if (p == "pomodoro") self->display_->SetPage(DeskPage::kPomodoro);
            else if (p == "memo") self->display_->SetPage(DeskPage::kMemo);
            else if (p == "music") self->display_->SetPage(DeskPage::kMusic);
            else self->display_->SetPage(DeskPage::kChat);
            res = "{\"ok\":true,\"page\":\"" + p + "\"}";
        } else if (cmd == "night_mode" && self->display_) {
            res = self->display_->SetNightMode(GetBoolField(root, "enabled", false));
        } else if (cmd == "pomodoro_start" && self->display_) {
            self->display_->StartPomodoro(std::clamp(GetIntField(root, "minutes", 25), 1, 90));
            res = self->display_->GetPomodoroStatusJson();
        } else if (cmd == "pomodoro_stop" && self->display_) {
            self->display_->StopPomodoro();
            res = self->display_->GetPomodoroStatusJson();
        } else if (cmd == "pomodoro_reset" && self->display_) {
            self->display_->ResetPomodoro();
            res = self->display_->GetPomodoroStatusJson();
        } else if (cmd == "alarm_add" && self->display_) {
            res = self->display_->SetWallAlarm(
                std::clamp(GetIntField(root, "hour", 8), 0, 23),
                std::clamp(GetIntField(root, "minute", 0), 0, 59),
                GetStrField(root, "label", "起床"),
                GetBoolField(root, "repeat_daily", false));
        } else if (cmd == "alarm_countdown" && self->display_) {
            res = self->display_->SetCountdownAlarm(
                std::clamp(GetIntField(root, "seconds", 300), 5, 86400),
                GetStrField(root, "label", "提醒"));
        } else if (cmd == "alarm_delete" && self->display_) {
            res = self->display_->ManageAlarms("delete", GetIntField(root, "id", 0));
        } else if (cmd == "alarm_clear" && self->display_) {
            res = self->display_->ManageAlarms("clear_all", 0);
        } else if (cmd == "memo_add" && self->display_) {
            res = self->display_->ManageMemos("add", GetStrField(root, "text"), 0);
        } else if (cmd == "memo_delete" && self->display_) {
            res = self->display_->ManageMemos("delete", "", GetIntField(root, "id", 0));
        } else if (cmd == "memo_clear" && self->display_) {
            res = self->display_->ManageMemos("clear_all", "", 0);
        } else if (cmd == "neko_pat" && self->display_) {
            res = self->display_->PatNekoJson();
        } else if (cmd == "neko_feed" && self->display_) {
            res = self->display_->FeedNeko(GetStrField(root, "food", "小鱼干"));
        } else if (cmd == "neko_emote" && self->display_) {
            res = self->display_->TriggerNekoEmote(
                GetStrField(root, "emotion", "happy"),
                GetStrField(root, "message", ""));
        } else if (cmd == "neko_activity" && self->display_) {
            res = self->display_->StartActivity(
                GetStrField(root, "activity", "auto"),
                GetBoolField(root, "with_kittens", false),
                std::clamp(GetIntField(root, "duration_sec", 45), 10, 300));
        } else if (cmd == "kittens" && self->display_) {
            res = self->display_->ManageKittens(
                GetStrField(root, "action", "summon"),
                std::clamp(GetIntField(root, "count", 1), 1, 4),
                GetStrField(root, "color", "random"),
                std::clamp(GetIntField(root, "duration_sec", 180), 0, 3600));
        } else if (cmd == "xiaoai_cmd") {
            XiaoAiMusicClient local_xm;
            XiaoAiMusicClient& xm = self->xiaoai_ ? *self->xiaoai_ : local_xm;
            std::string action = GetStrField(root, "action", "status");
            std::string query = GetStrField(root, "query", "");
            int vol = GetIntField(root, "volume", -1);
            std::string toast;
            res = xm.Execute(action, query, vol, toast);
            if (self->display_ != nullptr) {
                self->display_->TriggerMusicPollSoon();
                if (!toast.empty()) {
                    self->display_->ShowNotification(toast, 3000);
                }
            }
        } else if (cmd == "gimbal_move" && self->gimbal_) {
            int pan = GetIntField(root, "pan", -1);
            int tilt = GetIntField(root, "tilt", -1);
            int speed = GetIntField(root, "speed", 180);
            self->gimbal_->MoveTo(pan, tilt, speed);
            res = self->gimbal_->GetStateJson();
        } else if (cmd == "gimbal_action" && self->gimbal_) {
            std::string act = GetStrField(root, "action", "center");
            bool ok = self->gimbal_->RunAction(act);
            res = ok ? self->gimbal_->GetStateJson() : "{\"ok\":false,\"error\":\"unknown gimbal action\"}";
        } else if (cmd == "car_drive" && self->chassis_) {
            int throttle = GetIntField(root, "throttle", 0);
            int steer = GetIntField(root, "steer", 0);
            self->chassis_->Drive(throttle, steer);
            res = self->chassis_->GetStateJson();
        } else if (cmd == "car_stop" && self->chassis_) {
            self->chassis_->Stop();
            res = self->chassis_->GetStateJson();
        } else if (cmd == "car_action" && self->chassis_) {
            std::string act = GetStrField(root, "action", "stop");
            int spd = GetIntField(root, "speed", -1);
            int dur = GetIntField(root, "duration_ms", -1);
            bool ok = self->chassis_->RunAction(act, spd, dur);
            res = ok ? self->chassis_->GetStateJson() : "{\"ok\":false,\"error\":\"unknown car action\"}";
        } else if (cmd == "car_config" && self->chassis_) {
            int inv_l = cJSON_HasObjectItem(root, "invert_left") ? (GetBoolField(root, "invert_left") ? 1 : 0) : -1;
            int inv_r = cJSON_HasObjectItem(root, "invert_right") ? (GetBoolField(root, "invert_right") ? 1 : 0) : -1;
            int swp = cJSON_HasObjectItem(root, "swap_lr") ? (GetBoolField(root, "swap_lr") ? 1 : 0) : -1;
            int msp = GetIntField(root, "max_speed", -1);
            self->chassis_->UpdateConfig(inv_l, inv_r, swp, msp);
            res = self->chassis_->GetStateJson();
        } else if (cmd == "car_reprobe" && self->chassis_) {
            self->chassis_->Reprobe();
            res = self->chassis_->GetStateJson();
        } else {
            res = "{\"ok\":false,\"error\":\"unknown cmd\"}";
        }
        return res;
    }

    static esp_err_t HandleDeskCmd(httpd_req_t* req) {
        auto* self = static_cast<NekoLedWebServer*>(req->user_ctx);
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        std::string body;
        if (!ReadSmallBody(req, body, 2048)) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"invalid body\"}");
        }
        cJSON* root = cJSON_Parse(body.c_str());
        if (!root || !cJSON_IsObject(root)) {
            if (root) cJSON_Delete(root);
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"invalid json\"}");
        }
        std::string res = ExecuteDeskObj(self, root);
        cJSON_Delete(root);
        return httpd_resp_send(req, res.c_str(), res.size());
    }

    static esp_err_t HandleOtaUrl(httpd_req_t* req) {
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        std::string body;
        if (!ReadSmallBody(req, body, 1024)) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"invalid body\"}");
        }
        cJSON* root = cJSON_Parse(body.c_str());
        std::string url = root ? GetStrField(root, "url") : "";
        if (root) cJSON_Delete(root);
        if (url.rfind("http://", 0) != 0 && url.rfind("https://", 0) != 0) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"url must start with http(s)://\"}");
        }
        ESP_LOGI(kTag, "Web OTA URL requested: %s", url.c_str());
        Application::GetInstance().Schedule([url]() {
            Application::GetInstance().UpgradeFirmware(url, "WebOTA");
        });
        return httpd_resp_sendstr(req, "{\"ok\":true,\"message\":\"OTA upgrade started\"}");
    }

    static esp_err_t HandleOtaUpload(httpd_req_t* req) {
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        int total = req->content_len;
        if (total < 65536 || total > 0x3f0000) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"invalid firmware size\"}");
        }
        const esp_partition_t* update_part = esp_ota_get_next_update_partition(nullptr);
        if (update_part == nullptr) {
            httpd_resp_set_status(req, "500 Internal Server Error");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"no ota partition\"}");
        }
        esp_ota_handle_t ota_handle = 0;
        if (esp_ota_begin(update_part, OTA_WITH_SEQUENTIAL_WRITES, &ota_handle) != ESP_OK) {
            httpd_resp_set_status(req, "500 Internal Server Error");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"esp_ota_begin failed\"}");
        }
        char* buf = static_cast<char*>(heap_caps_malloc(4096, MALLOC_CAP_INTERNAL));
        if (buf == nullptr) {
            esp_ota_abort(ota_handle);
            httpd_resp_set_status(req, "500 Internal Server Error");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"oom\"}");
        }
        ESP_LOGI(kTag, "Web OTA upload start: %d bytes -> %s", total, update_part->label);
        int remaining = total;
        bool ok = true;
        while (remaining > 0) {
            int want = remaining < 4096 ? remaining : 4096;
            int got = httpd_req_recv(req, buf, want);
            if (got <= 0) {
                if (got == HTTPD_SOCK_ERR_TIMEOUT) continue;
                ok = false;
                break;
            }
            if (esp_ota_write(ota_handle, buf, got) != ESP_OK) {
                ok = false;
                break;
            }
            remaining -= got;
        }
        heap_caps_free(buf);
        if (!ok) {
            esp_ota_abort(ota_handle);
            httpd_resp_set_status(req, "500 Internal Server Error");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"upload or write failed\"}");
        }
        if (esp_ota_end(ota_handle) != ESP_OK) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"image validation failed\"}");
        }
        if (esp_ota_set_boot_partition(update_part) != ESP_OK) {
            httpd_resp_set_status(req, "500 Internal Server Error");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"set boot partition failed\"}");
        }
        ESP_LOGI(kTag, "Web OTA upload OK (%d bytes), rebooting...", total);
        httpd_resp_sendstr(req, "{\"ok\":true,\"message\":\"OTA flashed, rebooting\"}");
        esp_timer_handle_t reboot_timer = nullptr;
        esp_timer_create_args_t targs = {};
        targs.callback = [](void*) { esp_restart(); };
        targs.name = "web_ota_reboot";
        if (esp_timer_create(&targs, &reboot_timer) == ESP_OK) {
            esp_timer_start_once(reboot_timer, 800 * 1000);
        } else {
            esp_restart();
        }
        return ESP_OK;
    }

    static constexpr const char kHtmlPage[] = R"NEKOHTML(<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>星瞳全能控制台 · ESP32-S3</title>
<style>
:root{--bg:#0b0a14;--card:rgba(25,22,42,.82);--bd:rgba(168,139,250,.22);--txt:#f3efff;--mut:#9c93bd;--acc:#ff69b4;--acc2:#a855f7;--ok:#34d399;--warn:#fbbf24;--err:#f43f5e}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;background:radial-gradient(circle at 15% 10%,rgba(255,105,180,.14),transparent 42%),radial-gradient(circle at 85% 90%,rgba(168,85,247,.16),transparent 45%),var(--bg);color:var(--txt);min-height:100vh;padding:14px 12px 32px}
.wrap{max-width:880px;margin:0 auto}
header{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:12px;padding:12px 16px;background:var(--card);border:1px solid var(--bd);border-radius:16px}
.brand{display:flex;align-items:center;gap:10px}
.brand-dot{width:11px;height:11px;border-radius:50%;background:var(--acc);box-shadow:0 0 12px var(--acc)}
h1{font-size:17px;font-weight:700;background:linear-gradient(90deg,#ffd1eb,#c4b5fd);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.sub{font-size:11px;color:var(--mut)}
.pill{display:inline-flex;align-items:center;gap:6px;padding:5px 11px;border-radius:999px;font-size:11px;background:rgba(255,255,255,.06);border:1px solid var(--bd);color:var(--mut)}
.pill i{width:7px;height:7px;border-radius:50%;background:var(--ok);display:inline-block}
.pill.off i{background:var(--err)}
.tabs{display:flex;gap:6px;overflow-x:auto;padding-bottom:6px;margin-bottom:12px}
.tab{flex:0 0 auto;border:1px solid var(--bd);background:rgba(255,255,255,.05);color:var(--mut);padding:8px 14px;border-radius:12px;font-size:13px;font-weight:600;cursor:pointer;transition:.15s}
.tab.active{background:linear-gradient(135deg,rgba(255,105,180,.28),rgba(168,85,247,.28));border-color:var(--acc);color:#fff}
.pane{display:none}.pane.active{display:block}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media(max-width:720px){.grid{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--bd);border-radius:16px;padding:16px;margin-bottom:14px}
.card-hd{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:12px}
.card-title{font-size:14px;font-weight:700;color:#e9d5ff}
.hint{font-size:11px;color:var(--mut)}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.btn{flex:1;min-width:70px;border:1px solid var(--bd);background:rgba(255,255,255,.07);color:var(--txt);padding:8px 11px;border-radius:10px;font-size:12px;font-weight:600;cursor:pointer;transition:.15s}
.btn:hover{background:rgba(255,255,255,.13)}
.btn.sm{flex:0 0 auto;min-width:auto;padding:5px 10px;font-size:11px}
.btn.pri{background:linear-gradient(135deg,#ec4899,#a855f7);border-color:transparent;color:#fff}
.btn.ok{background:rgba(52,211,153,.18);border-color:rgba(52,211,153,.45);color:#6ee7b7}
.btn.err{background:rgba(244,63,94,.18);border-color:rgba(244,63,94,.45);color:#fda4af}
.btn.act{border-color:var(--acc);background:rgba(255,105,180,.22);color:#fff}
input[type=text],input[type=number],input[type=time],select{background:rgba(0,0,0,.32);border:1px solid var(--bd);color:var(--txt);padding:7px 10px;border-radius:9px;font-size:13px;outline:none}
input[type=range]{-webkit-appearance:none;width:100%;height:7px;border-radius:99px;background:rgba(255,255,255,.12);outline:none}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:18px;height:18px;border-radius:50%;background:linear-gradient(135deg,#ff69b4,#a855f7);border:2px solid #fff;cursor:pointer}
.sbox{margin-bottom:12px}.stop{display:flex;justify-content:space-between;align-items:center;font-size:12px;margin-bottom:5px}.val{font-family:monospace;color:#f5d0fe;font-weight:700}
.list{display:flex;flex-direction:column;gap:8px}
.item{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:9px 11px;border-radius:10px;background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.07);font-size:12px}
.chips{display:grid;grid-template-columns:repeat(auto-fill,minmax(92px,1fr));gap:7px}
.bar{height:8px;border-radius:99px;background:rgba(255,255,255,.1);overflow:hidden;margin-top:4px}
.bar>div{height:100%;background:linear-gradient(90deg,#ff69b4,#a855f7)}
.stage-wrap{display:flex;flex-direction:column;align-items:center}
#ringSvg{width:100%;max-width:250px;height:auto;display:block;user-select:none}
.led-node{cursor:pointer}.led-node:hover circle.core{stroke:#fff;stroke-width:2.5}
.swatches{display:grid;grid-template-columns:repeat(5,1fr);gap:7px;margin-top:8px}
.sw{height:30px;border-radius:8px;border:2px solid rgba(255,255,255,.16);cursor:pointer;position:relative}
.sw span{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-size:10px;font-weight:700;color:#fff;text-shadow:0 1px 3px rgba(0,0,0,.8)}
.modes{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
@media(max-width:520px){.modes{grid-template-columns:repeat(2,1fr)}}
.mode-btn{border:1px solid var(--bd);background:rgba(255,255,255,.05);color:var(--txt);padding:10px 6px;border-radius:11px;cursor:pointer;display:flex;flex-direction:column;align-items:center;gap:4px}
.mode-btn.active{background:linear-gradient(135deg,rgba(255,105,180,.28),rgba(168,85,247,.28));border-color:var(--acc)}
.toast{position:fixed;left:50%;bottom:20px;transform:translateX(-50%) translateY(16px);background:rgba(20,16,36,.95);border:1px solid var(--acc);color:#fff;padding:8px 16px;border-radius:999px;font-size:12px;opacity:0;pointer-events:none;transition:.2s;z-index:99}
.toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
.joy-wrap{display:flex;flex-direction:column;align-items:center;gap:10px}
.joy-pad{width:190px;height:190px;border-radius:50%;position:relative;touch-action:none;user-select:none;background:radial-gradient(circle,rgba(168,85,247,.16),rgba(15,12,28,.9));border:2px solid var(--bd);box-shadow:inset 0 0 24px rgba(0,0,0,.5)}
.joy-pad::before,.joy-pad::after{content:'';position:absolute;background:rgba(168,85,247,.22);pointer-events:none}
.joy-pad::before{left:50%;top:12px;bottom:12px;width:1px;transform:translateX(-50%)}
.joy-pad::after{top:50%;left:12px;right:12px;height:1px;transform:translateY(-50%)}
.joy-knob{width:62px;height:62px;border-radius:50%;position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);background:linear-gradient(135deg,#ff69b4,#a855f7);box-shadow:0 4px 16px rgba(255,105,180,.5);border:2px solid rgba(255,255,255,.7);pointer-events:none}
.dpad{display:grid;grid-template-columns:repeat(3,64px);gap:8px;justify-content:center;user-select:none;touch-action:none}
.dpad .btn{height:54px;font-size:18px;padding:0;display:flex;align-items:center;justify-content:center}
.chk{display:inline-flex;align-items:center;gap:6px;padding:6px 10px;border-radius:10px;background:rgba(255,255,255,.05);border:1px solid var(--bd);font-size:12px;cursor:pointer}
.chk input{width:15px;height:15px;accent-color:var(--acc)}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <div class="brand-dot"></div>
      <div>
        <h1>🐱 星瞳全能控制台</h1>
        <div class="sub">ESP32-S3 桌宠 · 赛博四驱战车 · 阿里云小爱 · 9珠灯环 · 无线 OTA</div>
      </div>
    </div>
    <div class="pill" id="connPill"><i></i><span id="connTxt">连接中...</span></div>
  </header>

  <div class="tabs">
    <button class="tab active" onclick="showTab('desk',this)">🏠 桌面 & 音量</button>
    <button class="tab" onclick="showTab('alarm',this)">⏰ 闹钟 & 番茄</button>
    <button class="tab" onclick="showTab('neko',this)">🐱 猫娘互动</button>
    <button class="tab" onclick="showTab('led',this)">🌈 9珠灯环</button>
    <button class="tab" onclick="showTab('gimbal',this)">🤖 云台</button>
    <button class="tab" onclick="showTab('car',this)">🚗 战车</button>
    <button class="tab" onclick="showTab('sys',this)">⚙️ 系统 & OTA</button>
  </div>

  <!-- TAB 1: DESK & AUDIO & MINI XIAOAI -->
  <div id="pane-desk" class="pane active">
    <div class="grid">
      <section class="card">
        <div class="card-hd">
          <span class="card-title">🔊 双设备音量中心</span>
          <button class="btn sm" onclick="loadAudio(true)">刷新小爱</button>
        </div>
        <div class="sbox">
          <div class="stop"><span>🐱 小智本机喇叭</span><span class="row" style="gap:6px"><span class="val" id="xzVolVal">--%</span><button class="btn sm" onclick="setXzVol(0)">静音</button></span></div>
          <input type="range" id="xzVolSlider" min="0" max="100" value="70">
        </div>
        <div class="sbox">
          <div class="stop"><span>🎵 小爱音箱音量（云端）</span><span class="val" id="xaVolVal">--%</span></div>
          <input type="range" id="xaVolSlider" min="1" max="100" value="15">
        </div>
        <div class="sbox" style="margin-bottom:0">
          <div class="stop"><span>🔒 小爱语音安全上限</span><span class="val" id="xaMaxVal">15%</span></div>
          <input type="range" id="xaMaxSlider" min="1" max="100" value="15">
        </div>
      </section>

      <section class="card">
        <div class="card-hd">
          <span class="card-title">🖥️ 屏幕 & 桌面切换</span>
          <span class="hint" id="nightTag">日间模式</span>
        </div>
        <div class="sbox">
          <div class="stop"><span>☀️ 屏幕背光亮度</span><span class="val" id="lcdBrVal">80%</span></div>
          <input type="range" id="lcdBrSlider" min="0" max="100" value="80">
        </div>
        <div class="row" style="margin-bottom:10px">
          <button class="btn sm" id="pg-chat" onclick="deskCmd({cmd:'switch_page',page:'chat'},'切到猫娘页')">🐱 猫娘</button>
          <button class="btn sm" id="pg-clock" onclick="deskCmd({cmd:'switch_page',page:'clock'},'切到时钟页')">🕒 时钟</button>
          <button class="btn sm" id="pg-pomodoro" onclick="deskCmd({cmd:'switch_page',page:'pomodoro'},'切到番茄钟')">🍅 番茄</button>
          <button class="btn sm" id="pg-memo" onclick="deskCmd({cmd:'switch_page',page:'memo'},'切到便签闹钟')">📝 便签</button>
          <button class="btn sm" id="pg-music" onclick="deskCmd({cmd:'switch_page',page:'music'},'切到音乐页')">🎵 音乐</button>
        </div>
        <div class="row">
          <button class="btn" onclick="deskCmd({cmd:'set_theme',theme:'dark'},'已切深色主题')">🌑 深色</button>
          <button class="btn" onclick="deskCmd({cmd:'set_theme',theme:'light'},'已切浅色主题')">☀️ 浅色</button>
          <button class="btn err" id="btnNightOn" onclick="deskCmd({cmd:'night_mode',enabled:true},'晚安真息屏+停小爱')">🌙 晚安</button>
          <button class="btn ok" id="btnNightOff" onclick="deskCmd({cmd:'night_mode',enabled:false},'早安唤醒')">🌅 唤醒</button>
        </div>
      </section>
    </div>

    <section class="card">
      <div class="card-hd">
        <span class="card-title">🎵 小爱迷你播放器（直连阿里云）</span>
        <span class="hint" id="xaNowSong">读取中...</span>
      </div>
      <div class="row" style="margin-bottom:10px">
        <button class="btn" onclick="xaCmd('prev','','上一首')">⏮ 上一首</button>
        <button class="btn pri" onclick="xaCmd('resume','','继续播放')">▶ 播放</button>
        <button class="btn err" onclick="xaCmd('stop','','已停止')">⏹ 停止</button>
        <button class="btn" onclick="xaCmd('next','','下一首')">⏭ 下一首</button>
      </div>
      <div class="row" style="margin-bottom:10px">
        <input type="text" id="xaQuery" placeholder="输入歌名或歌单名（如 晴天 / 周杰伦）" style="flex:1;min-width:160px">
        <button class="btn sm pri" onclick="xaPlaySong()">点歌</button>
        <button class="btn sm ok" onclick="xaPlayList()">播歌单</button>
      </div>
      <div class="row">
        <button class="btn sm" onclick="xaCmd('mode','随机播放','随机播放')">🔀 随机</button>
        <button class="btn sm" onclick="xaCmd('mode','全部循环','全部循环')">🔁 全部循环</button>
        <button class="btn sm" onclick="xaCmd('mode','单曲循环','单曲循环')">🔂 单曲循环</button>
        <button class="btn sm" onclick="xaCmd('mode','顺序播放','顺序播放')">➡️ 顺序</button>
        <a class="btn sm" href="http://47.238.187.41:8090/" target="_blank" style="text-decoration:none;text-align:center">🌐 完整点歌台</a>
      </div>
    </section>
  </div>

  <!-- TAB 2: ALARMS & POMODORO & MEMOS -->
  <div id="pane-alarm" class="pane">
    <div class="grid">
      <section class="card">
        <div class="card-hd">
          <span class="card-title">🍅 番茄钟专注</span>
          <span class="val" id="pomoStat">待机</span>
        </div>
        <div class="row" style="margin-bottom:10px">
          <input type="number" id="pomoMin" min="1" max="90" value="25" style="width:76px">
          <span class="hint">分钟</span>
          <button class="btn pri" onclick="deskCmd({cmd:'pomodoro_start',minutes:+$('pomoMin').value||25},'番茄钟已开始',true)">▶ 开始</button>
          <button class="btn" onclick="deskCmd({cmd:'pomodoro_stop'},'已暂停',true)">⏸ 暂停</button>
          <button class="btn err" onclick="deskCmd({cmd:'pomodoro_reset'},'已重置',true)">↺ 重置</button>
        </div>
        <div class="row">
          <button class="btn sm" onclick="$('pomoMin').value=15;deskCmd({cmd:'pomodoro_start',minutes:15},'15分钟专注',true)">15m</button>
          <button class="btn sm" onclick="$('pomoMin').value=25;deskCmd({cmd:'pomodoro_start',minutes:25},'25分钟专注',true)">25m</button>
          <button class="btn sm" onclick="$('pomoMin').value=45;deskCmd({cmd:'pomodoro_start',minutes:45},'45分钟专注',true)">45m</button>
        </div>
      </section>

      <section class="card">
        <div class="card-hd">
          <span class="card-title">📝 桌面便签（最多 3 条）</span>
          <button class="btn sm err" onclick="deskCmd({cmd:'memo_clear'},'已清空便签',true)">清空</button>
        </div>
        <div class="row" style="margin-bottom:10px">
          <input type="text" id="memoTxt" placeholder="输入便签内容..." style="flex:1">
          <button class="btn sm pri" onclick="addMemo()">添加</button>
        </div>
        <div class="list" id="memoList"><div class="hint">暂无便签</div></div>
      </section>
    </div>

    <section class="card">
      <div class="card-hd">
        <span class="card-title">⏰ 猫娘语音叫醒闹钟 & 倒计时（最多 4 条）</span>
        <button class="btn sm" onclick="loadDesk()">刷新</button>
      </div>
      <div class="row" style="margin-bottom:10px">
        <input type="time" id="almTime" value="07:30">
        <input type="text" id="almLabel" value="起床" placeholder="标签" style="width:110px">
        <label class="hint" style="display:flex;align-items:center;gap:4px"><input type="checkbox" id="almRepeat" checked>每天重复</label>
        <button class="btn sm pri" onclick="addWallAlarm()">➕ 设闹钟</button>
      </div>
      <div class="row" style="margin-bottom:12px">
        <input type="number" id="cdMin" min="1" max="1440" value="5" style="width:76px">
        <span class="hint">分钟后提醒</span>
        <input type="text" id="cdLabel" value="喝水" placeholder="提醒内容" style="width:120px">
        <button class="btn sm ok" onclick="addCountdown()">⏱️ 设倒计时</button>
      </div>
      <div class="list" id="alarmList"><div class="hint">暂无闹钟</div></div>
    </section>
  </div>

  <!-- TAB 3: NEKO PET -->
  <div id="pane-neko" class="pane">
    <div class="grid">
      <section class="card">
        <div class="card-hd">
          <span class="card-title">🐱 星瞳养成状态</span>
          <span class="val" id="nekoLv">Lv.--</span>
        </div>
        <div class="sbox"><div class="stop"><span>💗 好感度</span><span class="val" id="nekoAff">--</span></div><div class="bar"><div id="barAff" style="width:0%"></div></div></div>
        <div class="sbox"><div class="stop"><span>🐟 饱食度</span><span class="val" id="nekoHun">--</span></div><div class="bar"><div id="barHun" style="width:0%"></div></div></div>
        <div class="sbox"><div class="stop"><span>✨ 心情值</span><span class="val" id="nekoMood">--</span></div><div class="bar"><div id="barMood" style="width:0%"></div></div></div>
        <div class="row" style="margin-top:10px">
          <button class="btn pri" onclick="deskCmd({cmd:'neko_pat'},'摸了摸星瞳头~',true)">🤚 摸头</button>
          <button class="btn ok" onclick="deskCmd({cmd:'neko_feed',food:'小鱼干'},'喂了小鱼干~',true)">🐟 小鱼干</button>
          <button class="btn" onclick="deskCmd({cmd:'neko_feed',food:'草莓蛋糕'},'喂了草莓蛋糕~',true)">🍰 蛋糕</button>
          <button class="btn" onclick="deskCmd({cmd:'neko_feed',food:'奶茶'},'喂了奶茶~',true)">🧋 奶茶</button>
        </div>
      </section>

      <section class="card">
        <div class="card-hd">
          <span class="card-title">🐾 6 色小猫串门召唤器</span>
          <span class="hint" id="kitCnt">0 只在场</span>
        </div>
        <div class="chips" style="margin-bottom:10px">
          <button class="btn sm" onclick="summonKit('sakura')">🌸 樱粉</button>
          <button class="btn sm" onclick="summonKit('mint')">🌿 薄荷</button>
          <button class="btn sm" onclick="summonKit('orange')">🍊 橘猫</button>
          <button class="btn sm" onclick="summonKit('sky')">☁️ 天蓝</button>
          <button class="btn sm" onclick="summonKit('cream')">🍮 奶油</button>
          <button class="btn sm" onclick="summonKit('hetero')">👁️ 异瞳</button>
        </div>
        <div class="row">
          <label class="hint" style="display:flex;align-items:center;gap:4px"><input type="checkbox" id="kitPerm">常驻不走</label>
          <button class="btn sm pri" onclick="summonKit('random')">🎲 随机来一只</button>
          <button class="btn sm err" onclick="deskCmd({cmd:'kittens',action:'dismiss_all'},'小猫回家啦',true)">👋 全部送回</button>
        </div>
      </section>
    </div>

    <section class="card">
      <div class="card-hd">
        <span class="card-title">🎭 16 组大猫娘表情 & 动作</span>
        <button class="btn sm" onclick="deskCmd({cmd:'neko_activity',activity:'auto'},'恢复自由慵懒模式')">🔄 自动巡游</button>
      </div>
      <div class="chips" id="emoteGrid"></div>
    </section>
  </div>

  <!-- TAB 4: LED RING -->
  <div id="pane-led" class="pane">
    <div class="grid">
      <section class="card stage-wrap">
        <div class="card-hd" style="width:100%">
          <span class="card-title">9 珠灯环实时预览</span>
          <div class="row" style="gap:4px">
            <button class="btn sm" id="layRing9" onclick="setLayout('ring9')">9珠环形</button>
            <button class="btn sm" id="lay8c1" onclick="setLayout('ring8c1')">8外+1中</button>
          </div>
        </div>
        <svg id="ringSvg" viewBox="-120 -120 240 240">
          <circle cx="0" cy="0" r="96" fill="none" stroke="rgba(168,139,250,.18)" stroke-width="26"/>
          <circle cx="0" cy="0" r="96" fill="none" stroke="rgba(255,255,255,.07)" stroke-width="1"/>
          <g id="ledsGroup"></g>
          <text id="centerHint" x="0" y="4" text-anchor="middle" fill="rgba(200,185,240,.5)" font-size="11">点灯珠手绘</text>
        </svg>
        <div class="row" style="width:100%;margin-top:8px">
          <button class="btn pri" id="powerBtn" onclick="togglePower()">开关灯环</button>
          <button class="btn" onclick="triggerTest()">逐珠焊接自检</button>
        </div>
      </section>

      <section class="card">
        <div class="card-hd"><span class="card-title">亮度 · 速度 · 调色</span></div>
        <div class="sbox"><div class="stop"><span>亮度</span><span class="val" id="brVal">45%</span></div><input type="range" id="brSlider" min="0" max="100" value="45"></div>
        <div class="sbox"><div class="stop"><span>动画速度</span><span class="val" id="spVal">50%</span></div><input type="range" id="spSlider" min="1" max="100" value="50"></div>
        <div class="row" style="margin-bottom:6px">
          <input type="color" id="colorPicker" value="#ff69b4" style="width:44px;height:32px;border:none;background:none;cursor:pointer">
          <span class="val" id="hexTag">#FF69B4</span>
        </div>
        <div class="swatches" id="swatches"></div>
      </section>
    </div>
    <section class="card">
      <div class="card-hd"><span class="card-title">灯效模式</span></div>
      <div class="modes" id="modesGrid"></div>
    </section>
  </div>

  <!-- TAB 4.5: GIMBAL (PAN17 / TILT18) -->
  <div id="pane-gimbal" class="pane">
    <div class="grid">
      <section class="card">
        <div class="card-hd">
          <span class="card-title">🤖 双 MG90S 云台角度</span>
          <span class="hint" id="gmbStat">90° / 90°</span>
        </div>
        <div class="sbox">
          <div class="stop"><span>↔️ 水平旋转 PAN (GPIO17)</span><span class="val" id="panVal">90°</span></div>
          <input type="range" id="panSlider" min="15" max="165" value="90">
        </div>
        <div class="sbox">
          <div class="stop"><span>↕️ 上下俯仰 TILT (GPIO18)</span><span class="val" id="tiltVal">90°</span></div>
          <input type="range" id="tiltSlider" min="45" max="140" value="90">
        </div>
        <div class="row" style="margin-top:8px">
          <button class="btn pri" onclick="gimbalAct('center_now','已锁定 90°/90° 装机中位')">🎯 一键 90° 归中（装支架用）</button>
          <button class="btn" onclick="gimbalAct('relax','舵机已松力静音')">💤 松力静音</button>
        </div>
        <div class="hint" style="margin-top:8px">⚠️ 组装云台支架前，先插舵机线并点「一键 90° 归中」，等舵机停稳在 90° 后再扣上摆臂拧紧螺丝，防止转到限位扫齿！</div>
      </section>

      <section class="card">
        <div class="card-hd"><span class="card-title">🐾 猫娘头部快捷动作</span></div>
        <div class="chips">
          <button class="btn sm pri" onclick="gimbalAct('nod','点头~')">😊 点头</button>
          <button class="btn sm pri" onclick="gimbalAct('shake','摇头~')">🙅 摇头</button>
          <button class="btn sm" onclick="gimbalAct('curious','歪头卖萌~')">🐱 歪头卖萌</button>
          <button class="btn sm" onclick="gimbalAct('scan','左右巡视~')">👀 巡视一圈</button>
          <button class="btn sm" onclick="gimbalAct('look_left','往左看')">⬅️ 左看</button>
          <button class="btn sm" onclick="gimbalAct('look_right','往右看')">➡️ 右看</button>
          <button class="btn sm" onclick="gimbalAct('look_up','抬头看')">⬆️ 抬头</button>
          <button class="btn sm" onclick="gimbalAct('look_down','低头看')">⬇️ 低头</button>
          <button class="btn sm" onclick="gimbalAct('center','平滑回正')">🎯 平滑回正</button>
        </div>
      </section>
    </div>
  </div>

  <!-- TAB 5: 4WD CAR -->
  <div id="pane-car" class="pane">
    <div class="grid">
      <section class="card">
        <div class="card-hd">
          <span class="card-title">🚗 四驱战车虚拟摇杆（拖动手柄 / WASD / 蓝牙手柄）</span>
          <span class="tag" id="carPcaTag">PCA9685 检测中...</span>
        </div>
        <div class="joy-wrap">
          <div class="joy-pad" id="joyPad"><div class="joy-knob" id="joyKnob"></div></div>
          <div class="hint" id="carTelemetry">左轮 0% · 右轮 0% · 松手自动急停</div>
          <div class="dpad" style="touch-action:none;user-select:none;-webkit-user-select:none">
            <div></div>
            <button class="btn pri" style="touch-action:none" onpointerdown="event.preventDefault();carHold(100,0)" onpointerup="carRelease()" onpointerleave="carRelease()" onpointercancel="carRelease()">⬆️</button>
            <div></div>
            <button class="btn pri" style="touch-action:none" onpointerdown="event.preventDefault();carHold(0,-85)" onpointerup="carRelease()" onpointerleave="carRelease()" onpointercancel="carRelease()">⬅️</button>
            <button class="btn err" style="touch-action:none" onclick="carStop(true)">🛑</button>
            <button class="btn pri" style="touch-action:none" onpointerdown="event.preventDefault();carHold(0,85)" onpointerup="carRelease()" onpointerleave="carRelease()" onpointercancel="carRelease()">➡️</button>
            <div></div>
            <button class="btn pri" style="touch-action:none" onpointerdown="event.preventDefault();carHold(-100,0)" onpointerup="carRelease()" onpointerleave="carRelease()" onpointercancel="carRelease()">⬇️</button>
            <div></div>
          </div>
        </div>
        <div class="hint" id="gpHint" style="margin-top:10px;text-align:center">🎮 蓝牙手柄未连接（连上手机/电脑后按任意键激活：左摇杆开车 · 右摇杆摇头 · B键急停）</div>
      </section>

      <section class="card">
        <div class="card-hd">
          <span class="card-title">⚙️ 底盘校准 & 快捷测试</span>
          <button class="btn sm" onclick="carReprobe()">🔍 重检 PCA9685</button>
        </div>
        <div class="sbox">
          <div class="stop"><span>🏎️ 最高限速（防 5V 欠压重启）</span><span class="val" id="carMaxVal">75%</span></div>
          <input type="range" id="carMaxSlider" min="25" max="100" value="75">
        </div>
        <div class="row" style="margin-top:8px;flex-wrap:wrap">
          <label class="chk"><input type="checkbox" id="chkInvL" onchange="saveCarCfg()"> 左轮反向</label>
          <label class="chk"><input type="checkbox" id="chkInvR" onchange="saveCarCfg()"> 右轮反向</label>
          <label class="chk"><input type="checkbox" id="chkSwapLR" onchange="saveCarCfg()"> 左右轮互换</label>
        </div>
        <div class="chips" style="margin-top:10px">
          <button class="btn sm" onclick="carAct('test_left','单测左轮 0.8s')">◀️ 单测左轮</button>
          <button class="btn sm" onclick="carAct('test_right','单测右轮 0.8s')">▶️ 单测右轮</button>
          <button class="btn sm pri" onclick="carAct('wiggle','猫娘开心扭一扭~')">💃 扭一扭</button>
          <button class="btn sm" onclick="carAct('spin_left','原地左转一圈')">🔄 左转圈</button>
          <button class="btn sm" onclick="carAct('spin_right','原地右转一圈')">🔁 右转圈</button>
          <button class="btn sm err" onclick="carStop(true)">🛑 紧急刹车</button>
        </div>
        <div class="hint" style="margin-top:10px">💡 硬件接线：I2C <code>GPIO8(SDA)/GPIO38(SCL)</code> → <code>PCA9685(0x40)</code> → <code>CH0..5</code> 接 <code>TB6612</code>。若前进时某侧轮子反了，直接勾选上方「反向」秒修，不用拆线！</div>
      </section>
    </div>
  </div>

  <!-- TAB 6: SYSTEM & OTA -->
  <div id="pane-sys" class="pane">
    <div class="grid">
      <section class="card">
        <div class="card-hd"><span class="card-title">📊 ESP32-S3 系统状态</span></div>
        <div class="list">
          <div class="item"><span>IP / Wi-Fi</span><strong id="sysIp">--</strong></div>
          <div class="item"><span>当前运行 OTA 分区</span><strong id="sysPart">--</strong></div>
          <div class="item"><span>剩余内存 (RAM / PSRAM)</span><strong id="sysMem">--</strong></div>
          <div class="item"><span>设备对话状态</span><strong id="sysState">--</strong></div>
        </div>
        <div class="row" style="margin-top:12px">
          <button class="btn err" onclick="if(confirm('确定重启 ESP32-S3？'))deskCmd({cmd:'sys_reboot'},'正在重启...')">🔄 远程重启 ESP32</button>
        </div>
      </section>

      <section class="card">
        <div class="card-hd"><span class="card-title">☁️ 小爱服务器地址</span></div>
        <div class="row" style="margin-bottom:10px">
          <input type="text" id="xaSrvInput" placeholder="http://47.238.187.41:8090" style="flex:1">
          <button class="btn sm pri" onclick="saveXaSrv()">保存</button>
        </div>
        <div class="hint">默认指向你的阿里云 47.238.187.41:8090（已内置 Token 鉴权）。</div>
      </section>
    </div>

    <section class="card">
      <div class="card-hd">
        <span class="card-title">📡 Wi-Fi 无线 OTA 远程刷机</span>
        <span class="hint" id="otaHint">免数据线 · 选择 xiaozhi.bin 上传</span>
      </div>
      <div class="row">
        <input type="file" id="otaFile" accept=".bin" style="flex:1;font-size:12px;color:#cbd5e1">
        <button class="btn sm pri" id="otaBtn" onclick="uploadOta()">上传刷机</button>
      </div>
    </section>
  </div>
</div>
<div class="toast" id="toast"></div>

<script>
const $ = id => document.getElementById(id);
const MODES = [
  {id:'rainbow',ico:'🌈',lbl:'彩虹流光'},{id:'breathe',ico:'💗',lbl:'呼吸灯'},
  {id:'solid',ico:'🎨',lbl:'纯色常亮'},{id:'chase',ico:'☄️',lbl:'彗星跑马'},
  {id:'sparkle',ico:'✨',lbl:'星光闪烁'},{id:'aurora',ico:'🌌',lbl:'极光流影'},
  {id:'follow_ai',ico:'🐱',lbl:'跟随猫娘'},{id:'custom',ico:'🖌️',lbl:'单珠手绘'}
];
const PRESETS = [
  {n:'樱粉',h:'#ff69b4'},{n:'星紫',h:'#a855f7'},{n:'赛博蓝',h:'#38bdf8'},{n:'薄荷',h:'#34d399'},{n:'极光青',h:'#22d3ee'},
  {n:'暖阳',h:'#fb923c'},{n:'蜜黄',h:'#facc15'},{n:'绯红',h:'#f43f5e'},{n:'暖白',h:'#ffecd2'},{n:'冷白',h:'#e2f1ff'}
];
const EMOTES = [
  ['neutral','😌 待机'],['happy','😊 开心'],['loving','😍 贴贴'],['laughing','😆 大笑'],
  ['delicious','😋 好吃'],['surprised','😲 惊讶'],['sad','🥺 委屈'],['sleepy','😴 困了'],
  ['eat_fish','🐟 吃鱼'],['eat_cake','🍰 蛋糕'],['milktea','🧋 奶茶'],['workout','💪 健身'],
  ['anime','📺 追番'],['gaming','🎮 游戏'],['music','🎧 听歌'],['stretch','🤸 伸懒腰']
];

let state = {power:true,mode:'rainbow',brightness:45,speed:50,color:'#ff69b4',pixels:Array(9).fill('#ff69b4'),live:Array(9).fill('#ff69b4')};
let layout = localStorage.getItem('neko_led_layout') || 'ring9';
let dragging = false, audioDragging = false, throttleTimer = null;

function showToast(m){const e=$('toast');e.textContent=m;e.classList.add('show');clearTimeout(e._t);e._t=setTimeout(()=>e.classList.remove('show'),2200);}
function showTab(name,btn){
  document.querySelectorAll('.pane').forEach(p=>p.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(b=>b.classList.remove('active'));
  $('pane-'+name).classList.add('active'); btn.classList.add('active');
  if(name==='alarm'||name==='neko'||name==='gimbal'||name==='car') loadDesk();
  if(name!=='car') carStop(false);
  if(name==='desk'||name==='sys') loadAudio(false);
}

let gmbTimer=null, gmbDragging=false;
function sendGimbalMove(pan,tilt){
  clearTimeout(gmbTimer);
  gmbTimer=setTimeout(()=>deskCmd({cmd:'gimbal_move',pan,tilt,speed:260}), 45);
}
async function gimbalAct(action, msg){
  const d = await deskCmd({cmd:'gimbal_action',action}, msg);
  if(d && typeof d.target_pan==='number'){
    $('panSlider').value=d.target_pan; $('panVal').textContent=d.target_pan+'°';
    $('tiltSlider').value=d.target_tilt; $('tiltVal').textContent=d.target_tilt+'°';
    $('gmbStat').textContent=d.relaxed?'已松力静音':`${d.target_pan}° / ${d.target_tilt}°`;
  }
}

async function deskCmd(payload, msg, refreshDesk){
  try{
    const r = await fetch('/api/desk/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    const d = await r.json();
    if(msg) showToast(msg);
    if(refreshDesk) loadDesk();
    return d;
  }catch(e){showToast('请求失败');}
}
async function xaCmd(action, query, msg){
  const d = await deskCmd({cmd:'xiaoai_cmd',action,query}, msg);
  setTimeout(()=>loadAudio(false), 700);
  return d;
}
function xaPlaySong(){const q=$('xaQuery').value.trim(); if(!q){showToast('请输入歌名');return;} xaCmd('play',q,'点歌: '+q);}
function xaPlayList(){const q=$('xaQuery').value.trim(); if(!q){showToast('请输入歌单名');return;} xaCmd('play_playlist',q,'歌单: '+q);}
function saveXaSrv(){const u=$('xaSrvInput').value.trim(); if(!u)return; xaCmd('set_server',u,'小爱服务器已保存');}

function addMemo(){const t=$('memoTxt').value.trim(); if(!t)return; $('memoTxt').value=''; deskCmd({cmd:'memo_add',text:t},'已添加便签',true);}
function addWallAlarm(){
  const [h,m] = ($('almTime').value||'07:30').split(':').map(Number);
  deskCmd({cmd:'alarm_add',hour:h,minute:m,label:$('almLabel').value.trim()||'起床',repeat_daily:$('almRepeat').checked},'闹钟已设置',true);
}
function addCountdown(){
  const mins = Math.max(1, Number($('cdMin').value)||5);
  deskCmd({cmd:'alarm_countdown',seconds:mins*60,label:$('cdLabel').value.trim()||'提醒'},mins+'分钟倒计时已设',true);
}
function summonKit(color){
  const dur = $('kitPerm').checked ? 0 : 180;
  deskCmd({cmd:'kittens',action:'summon',count:1,color,duration_sec:dur},'召唤小猫~',true);
}

async function loadDesk(){
  try{
    const r = await fetch('/api/desk/state'); if(!r.ok) return;
    const d = await r.json();
    const pm = d.pomodoro || {};
    const rem = pm.remaining_seconds || 0;
    $('pomoStat').textContent = pm.running ? `进行中 ${Math.floor(rem/60)}:${String(rem%60).padStart(2,'0')}` : (pm.finished ? '已完成!' : `待机 (${pm.preset_minutes||25}m)`);

    const alms = (d.alarms && d.alarms.alarms) || [];
    $('alarmList').innerHTML = !alms.length ? '<div class="hint">暂无闹钟</div>' : alms.map(a=>
      `<div class="item"><span>⏰ <b>${a.time||a.remaining||''}</b> · ${a.label||''} ${a.repeat_daily?'(每天)':''}</span><button class="btn sm err" onclick="deskCmd({cmd:'alarm_delete',id:${a.id}},'已删除闹钟',true)">删</button></div>`
    ).join('');

    const memos = (d.memos && d.memos.memos) || [];
    $('memoList').innerHTML = !memos.length ? '<div class="hint">暂无便签</div>' : memos.map(m=>
      `<div class="item"><span>📝 ${m.text||''}</span><button class="btn sm err" onclick="deskCmd({cmd:'memo_delete',id:${m.id}},'已删便签',true)">删</button></div>`
    ).join('');

    const nk = d.neko || {};
    $('nekoLv').textContent = `Lv.${nk.level??1} ${nk.title||''}`;
    $('nekoAff').textContent = nk.affection??'--'; $('barAff').style.width = Math.min(100,(nk.affection||0)%100 || (nk.affection?100:0))+'%';
    $('nekoHun').textContent = (nk.hunger??0)+'%'; $('barHun').style.width = Math.min(100,nk.hunger||0)+'%';
    $('nekoMood').textContent = (nk.mood??0)+'%'; $('barMood').style.width = Math.min(100,nk.mood||0)+'%';
    const ks = (d.kittens && d.kittens.kittens) || [];
    $('kitCnt').textContent = `${ks.length} 只在场`;
    const g = d.gimbal || {};
    if(!gmbDragging && typeof g.pan==='number'){
      $('panSlider').value=g.pan; $('panVal').textContent=g.pan+'°';
      $('tiltSlider').value=g.tilt; $('tiltVal').textContent=g.tilt+'°';
      $('gmbStat').textContent=g.relaxed?'已松力静音':`${g.pan}° / ${g.tilt}°`;
    }
    const c = d.chassis || {};
    if(typeof c.max_speed==='number'){
      syncCarUi(c);
    }
  }catch(e){}
}

/* 4WD Car Joystick, D-Pad, Keyboard & Gamepad (Single-Flight Low-Latency Engine) */
let carHoldTimer=null, carSendAt=0, carDriving=false, carMaxDragging=false, gpPan=90, gpTilt=90, gpActive=false;
let carInFlight=false, carPending=null, carLastRtt=0;
function syncCarUi(c){
  if(!c) return;
  const tag=$('carPcaTag');
  if(tag){
    tag.textContent = c.pca_online ? '✅ PCA9685 在线 (0x40)' : '⚠️ 未检测到 PCA9685 (GPIO8/38)';
    tag.style.color = c.pca_online ? 'var(--ok)' : 'var(--warn)';
  }
  if(!carMaxDragging && typeof c.max_speed==='number'){
    $('carMaxSlider').value=c.max_speed; $('carMaxVal').textContent=c.max_speed+'%';
  }
  if(typeof c.invert_left==='boolean') $('chkInvL').checked=c.invert_left;
  if(typeof c.invert_right==='boolean') $('chkInvR').checked=c.invert_right;
  if(typeof c.swap_lr==='boolean') $('chkSwapLR').checked=c.swap_lr;
  if(typeof c.left==='number'){
    const rttTxt = carLastRtt > 0 ? ` · ${carLastRtt}ms` : '';
    $('carTelemetry').textContent=`左轮 ${c.left}% · 右轮 ${c.right}% · ${c.action||'idle'}${rttTxt}`;
  }
}
async function carFlushQueue(){
  if(carInFlight || !carPending) return;
  carInFlight=true;
  while(carPending){
    const job=carPending;
    carPending=null;
    const t0=performance.now();
    try{
      const r=await fetch('/api/desk/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(job.payload)});
      const d=await r.json();
      carLastRtt=Math.round(performance.now()-t0);
      if(job.notify) showToast(job.notify);
      if(!carPending && d && typeof d.left==='number') syncCarUi(d);
    }catch(e){}
  }
  carInFlight=false;
}
function carSendDrive(throttle, steer, force){
  const now=Date.now();
  if(!force && now-carSendAt<45) return;
  carSendAt=now;
  $('carTelemetry').textContent=`油门 ${throttle}% · 转向 ${steer}%${carLastRtt>0?' · '+carLastRtt+'ms':''}`;
  carPending={payload:{cmd:'car_drive',throttle,steer}};
  carFlushQueue();
}
function carStop(notify){
  clearInterval(carHoldTimer); carHoldTimer=null; carDriving=false;
  const k=$('joyKnob'); if(k) k.style.transform='translate(-50%,-50%)';
  carPending={payload:{cmd:'car_stop'}, notify:notify?'🛑 战车已急停':''};
  carFlushQueue();
}
function carHold(th,st){
  clearInterval(carHoldTimer);
  carDriving=true;
  carSendDrive(th,st,true);
  carHoldTimer=setInterval(()=>carSendDrive(th,st,true), 280);
}
function carRelease(){
  if(carHoldTimer || carDriving){ clearInterval(carHoldTimer); carHoldTimer=null; carStop(false); }
}
async function carAct(action, msg){
  const d = await deskCmd({cmd:'car_action',action}, msg);
  if(d) syncCarUi(d);
}
async function carReprobe(){
  const d = await deskCmd({cmd:'car_reprobe'});
  if(d){ syncCarUi(d); showToast(d.pca_online?'✅ PCA9685 连接成功!':'⚠️ 未找到 0x40，检查 GPIO8/38 和 3.3V'); }
}
async function saveCarCfg(){
  const d = await deskCmd({
    cmd:'car_config',
    invert_left:$('chkInvL').checked,
    invert_right:$('chkInvR').checked,
    swap_lr:$('chkSwapLR').checked,
    max_speed:+$('carMaxSlider').value
  }, '底盘校准已保存');
  if(d) syncCarUi(d);
}
function initCarControls(){
  const pad=$('joyPad'), knob=$('joyKnob');
  if(pad && knob){
    const R=62;
    const updateJoy=(cx,cy)=>{
      const rect=pad.getBoundingClientRect();
      let dx=cx-(rect.left+rect.width/2), dy=cy-(rect.top+rect.height/2);
      const dist=Math.hypot(dx,dy);
      if(dist>R){dx=dx*R/dist; dy=dy*R/dist;}
      knob.style.transform=`translate(calc(-50% + ${dx.toFixed(1)}px), calc(-50% + ${dy.toFixed(1)}px))`;
      const th=Math.round((-dy/R)*100), st=Math.round((dx/R)*100);
      carSendDrive(Math.abs(th)<10?0:th, Math.abs(st)<10?0:st, false);
    };
    pad.addEventListener('pointerdown',e=>{carDriving=true;pad.setPointerCapture(e.pointerId);updateJoy(e.clientX,e.clientY);});
    pad.addEventListener('pointermove',e=>{if(carDriving)updateJoy(e.clientX,e.clientY);});
    const endJoy=()=>{if(carDriving){carDriving=false;carStop(false);}};
    pad.addEventListener('pointerup',endJoy);
    pad.addEventListener('pointercancel',endJoy);
  }
  $('carMaxSlider').oninput=()=>{carMaxDragging=true;$('carMaxVal').textContent=$('carMaxSlider').value+'%';};
  $('carMaxSlider').onchange=()=>{carMaxDragging=false;saveCarCfg();};

  const keys={};
  const syncKeys=()=>{
    if(!$('pane-car').classList.contains('active')) return;
    let th=0,st=0;
    if(keys['w']||keys['arrowup']) th+=100;
    if(keys['s']||keys['arrowdown']) th-=100;
    if(keys['a']||keys['arrowleft']) st-=85;
    if(keys['d']||keys['arrowright']) st+=85;
    if(th===0&&st===0) carStop(false); else carHold(th,st);
  };
  window.addEventListener('keydown',e=>{
    if(!$('pane-car').classList.contains('active')) return;
    if(e.target && (e.target.tagName==='INPUT'||e.target.tagName==='TEXTAREA')) return;
    const k=e.key.toLowerCase();
    if(k===' '){e.preventDefault();carStop(true);return;}
    if(['w','a','s','d','arrowup','arrowdown','arrowleft','arrowright'].includes(k)){
      e.preventDefault(); if(!keys[k]){keys[k]=true;syncKeys();}
    }
  });
  window.addEventListener('keyup',e=>{
    const k=e.key.toLowerCase();
    if(keys[k]){delete keys[k];syncKeys();}
  });

  // HTML5 Gamepad API (Bluetooth/USB controllers: Left stick=Drive, Right stick=Gimbal, B=Stop, A=Wiggle)
  let gpLastStop=false, gpLastBtnA=false;
  setInterval(()=>{
    const pads=navigator.getGamepads?navigator.getGamepads():[];
    let gp=null; for(let i=0;i<pads.length;i++){if(pads[i]&&pads[i].connected){gp=pads[i];break;}}
    if(!gp){if(gpActive){gpActive=false;$('gpHint').textContent='🎮 蓝牙手柄已断开';}return;}
    if(!gpActive){gpActive=true;$('gpHint').textContent='🎮 手柄已连接: '+gp.id.slice(0,32);}
    if(!$('pane-car').classList.contains('active')) return;
    const dead=v=>Math.abs(v)<0.16?0:v;
    const th=Math.round(-dead(gp.axes[1]||0)*100);
    const st=Math.round(dead(gp.axes[0]||0)*100);
    if(gp.buttons[1]&&gp.buttons[1].pressed){if(!gpLastStop){gpLastStop=true;carStop(true);}return;}
    gpLastStop=false;
    if(gp.buttons[0]&&gp.buttons[0].pressed){if(!gpLastBtnA){gpLastBtnA=true;carAct('wiggle','手柄触发扭一扭~');}}else gpLastBtnA=false;
    if(th!==0||st!==0) carSendDrive(th,st,false);
    else if(carSendAt>0 && Date.now()-carSendAt<500) carStop(false);
    const rx=dead(gp.axes[2]||0), ry=dead(gp.axes[3]||0);
    if(rx!==0||ry!==0){
      gpPan=Math.max(15,Math.min(165,Math.round(gpPan-rx*6)));
      gpTilt=Math.max(45,Math.min(140,Math.round(gpTilt-ry*5)));
      sendGimbalMove(gpPan,gpTilt);
    }
  }, 95);
}

async function loadAudio(notify){
  try{
    const r = await fetch('/api/audio/state'); if(!r.ok) return;
    const d = await r.json();
    if(!audioDragging){
      if(typeof d.xiaozhi_volume==='number'){$('xzVolSlider').value=d.xiaozhi_volume;$('xzVolVal').textContent=d.xiaozhi_volume+'%';}
      if(typeof d.xiaoai_max_volume==='number'){$('xaMaxSlider').value=d.xiaoai_max_volume;$('xaMaxVal').textContent=d.xiaoai_max_volume+'%';}
      if(d.xiaoai_online && d.xiaoai_volume>=0){$('xaVolSlider').value=Math.max(1,d.xiaoai_volume);$('xaVolVal').textContent=d.xiaoai_volume+'%';}
    }
    if(d.xiaoai_server && !$('xaSrvInput').value) $('xaSrvInput').value = d.xiaoai_server;
    $('xaNowSong').textContent = d.cur_music ? ((d.is_playing?'▶ ':'⏸ ')+d.cur_music+(d.cur_playlist?` [${d.cur_playlist}]`:'')) : (d.xiaoai_online?'小爱在线 · 空闲':'小爱离线');
    if(notify) showToast(d.xiaoai_online ? ('小爱音量 '+d.xiaoai_volume+'%') : '小爱连接失败');
  }catch(e){if(notify) showToast('网络异常');}
}
async function postAudio(p,m){
  try{const r=await fetch('/api/audio/set',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(p)});const d=await r.json();if(d.ok&&m)showToast(m);}catch(e){showToast('调节失败');}
}
function setXzVol(v){$('xzVolSlider').value=v;$('xzVolVal').textContent=v+'%';postAudio({xiaozhi_volume:v},v===0?'小智已静音':'小智音量 '+v+'%');}

/* LED SVG Studio */
function getLedCoords(){
  const pts=[];
  if(layout==='ring8c1'){for(let i=0;i<8;i++){const a=(-90+i*45)*Math.PI/180;pts.push({x:Math.cos(a)*84,y:Math.sin(a)*84});}pts.push({x:0,y:0});}
  else{for(let i=0;i<9;i++){const a=(-90+i*40)*Math.PI/180;pts.push({x:Math.cos(a)*84,y:Math.sin(a)*84});}}
  return pts;
}
function buildRingSvg(){
  const g=$('ledsGroup'), pts=getLedCoords();
  $('centerHint').style.display = layout==='ring8c1'?'none':''; g.innerHTML='';
  pts.forEach((p,idx)=>{
    const ng=document.createElementNS('http://www.w3.org/2000/svg','g'); ng.setAttribute('class','led-node'); ng.onclick=()=>paintPixel(idx);
    const h=document.createElementNS('http://www.w3.org/2000/svg','circle'); h.setAttribute('cx',p.x);h.setAttribute('cy',p.y);h.setAttribute('r',16);h.setAttribute('id','ledH'+idx);h.setAttribute('opacity','0.45');
    const c=document.createElementNS('http://www.w3.org/2000/svg','circle'); c.setAttribute('class','core');c.setAttribute('cx',p.x);c.setAttribute('cy',p.y);c.setAttribute('r',10);c.setAttribute('id','ledC'+idx);c.setAttribute('stroke','rgba(255,255,255,.35)');c.setAttribute('stroke-width','1.2');
    const t=document.createElementNS('http://www.w3.org/2000/svg','text'); t.setAttribute('x',p.x);t.setAttribute('y',p.y+3.5);t.setAttribute('text-anchor','middle');t.setAttribute('font-size','9');t.setAttribute('fill','#fff');t.textContent=idx+1;
    ng.append(h,c,t); g.appendChild(ng);
  });
}
function setLayout(l){layout=l;localStorage.setItem('neko_led_layout',l);$('layRing9').classList.toggle('act',l==='ring9');$('lay8c1').classList.toggle('act',l==='ring8c1');buildRingSvg();renderLeds();}
function renderLeds(){const arr=state.live||state.pixels||[];for(let i=0;i<9;i++){const c=arr[i]||'#111';const hc=$('ledH'+i),cc=$('ledC'+i);if(hc)hc.setAttribute('fill',c);if(cc)cc.setAttribute('fill',c);}}
async function sendLed(p){try{const r=await fetch('/api/led/set',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(p)});if(r.ok){state=await r.json();syncUi();}}catch(e){}}
function sendLedThrottled(p){clearTimeout(throttleTimer);throttleTimer=setTimeout(()=>sendLed(p),60);}
function paintPixel(idx){const col=$('colorPicker').value;const px=(state.pixels||Array(9).fill('#ff69b4')).slice();px[idx]=col;sendLed({mode:'custom',power:true,pixels:px,save:true});showToast('已涂色第'+(idx+1)+'珠');}
function togglePower(){sendLed({power:!state.power,save:true});}
async function triggerTest(){await fetch('/api/led/test',{method:'POST'});showToast('开始逐珠焊接自检');}

function syncUi(){
  renderLeds();
  $('powerBtn').textContent = state.power ? '💡 灯环已开（点关）' : '🌑 灯环已关（点开）';
  if(!dragging){
    $('brSlider').value=state.brightness??45;$('brVal').textContent=(state.brightness??45)+'%';
    $('spSlider').value=state.speed??50;$('spVal').textContent=(state.speed??50)+'%';
    if(state.color){$('colorPicker').value=state.color;$('hexTag').textContent=state.color.toUpperCase();}
  }
  document.querySelectorAll('.mode-btn').forEach(b=>b.classList.toggle('active',b.dataset.mode===state.mode));
  if(!audioDragging){
    if(typeof state.xiaozhi_volume==='number'){$('xzVolSlider').value=state.xiaozhi_volume;$('xzVolVal').textContent=state.xiaozhi_volume+'%';}
    if(typeof state.xiaoai_max_volume==='number'){$('xaMaxSlider').value=state.xiaoai_max_volume;$('xaMaxVal').textContent=state.xiaoai_max_volume+'%';}
    if(typeof state.brightness_lcd==='number'){$('lcdBrSlider').value=state.brightness_lcd;$('lcdBrVal').textContent=state.brightness_lcd+'%';}
  }
  ['chat','clock','pomodoro','memo','music'].forEach(p=>{const b=$('pg-'+p);if(b)b.classList.toggle('act',state.page===p);});
  $('nightTag').textContent = state.night_mode ? '🌙 晚安息屏中' : '☀️ 日间模式';
  $('sysIp').textContent = `${state.ip||'--'} (${state.ssid||'--'} ${state.rssi||'--'}dBm)`;
  $('sysPart').textContent = state.ota_partition || '--';
  $('sysMem').textContent = `${state.free_heap_kb||'--'} KB / ${state.free_psram_kb||'--'} KB`;
  $('sysState').textContent = state.device_state || '--';
}
async function pollState(){
  if(dragging||audioDragging||carDriving||carInFlight||carHoldTimer) return;
  if($('pane-car') && $('pane-car').classList.contains('active')) return;
  try{
    const r = await fetch('/api/led/state');
    if(r.ok){state=await r.json();$('connPill').classList.remove('off');$('connTxt').textContent=`${state.ip||'在线'} (${state.rssi||'--'}dBm)`;syncUi();}
  }catch(e){$('connPill').classList.add('off');$('connTxt').textContent='离线重连中';}
}
function uploadOta(){
  const inp=$('otaFile'),btn=$('otaBtn'),hint=$('otaHint');
  if(!inp.files||!inp.files[0]){showToast('请先选择 xiaozhi.bin');return;}
  btn.disabled=true;
  const xhr=new XMLHttpRequest();
  xhr.open('POST','/api/ota/upload',true);
  xhr.setRequestHeader('Content-Type','application/octet-stream');
  xhr.upload.onprogress=e=>{if(e.lengthComputable)hint.textContent='上传写入 '+Math.round(e.loaded*100/e.total)+'%...';};
  xhr.onload=()=>{btn.disabled=false;if(xhr.status===200){hint.textContent='✅ 刷机成功，重启中...';showToast('OTA 成功，重启中');}else{hint.textContent='❌ '+xhr.responseText;showToast('OTA 失败');}};
  xhr.onerror=()=>{btn.disabled=false;hint.textContent='❌ 网络中断';};
  xhr.send(inp.files[0]);
}

function init(){
  MODES.forEach(m=>{const b=document.createElement('button');b.className='mode-btn';b.dataset.mode=m.id;b.innerHTML=`<span>${m.ico}</span><span style="font-size:11px">${m.lbl}</span>`;b.onclick=()=>sendLed({mode:m.id,power:true,save:true});$('modesGrid').appendChild(b);});
  PRESETS.forEach(p=>{const b=document.createElement('button');b.className='sw';b.style.background=p.h;b.innerHTML=`<span>${p.n}</span>`;b.onclick=()=>{$('colorPicker').value=p.h;$('hexTag').textContent=p.h.toUpperCase();sendLed({color:p.h,mode:(state.mode==='rainbow'||state.mode==='aurora'||state.mode==='test')?'solid':state.mode,power:true,save:true});};$('swatches').appendChild(b);});
  EMOTES.forEach(([id,lbl])=>{const b=document.createElement('button');b.className='btn sm';b.textContent=lbl;b.onclick=()=>deskCmd({cmd:'neko_emote',emotion:id},'切换表情: '+lbl);$('emoteGrid').appendChild(b);});

  $('brSlider').oninput=()=>{dragging=true;$('brVal').textContent=$('brSlider').value+'%';sendLedThrottled({brightness:+$('brSlider').value,power:true,save:false});};
  $('brSlider').onchange=()=>{dragging=false;sendLed({brightness:+$('brSlider').value,power:true,save:true});};
  $('spSlider').oninput=()=>{dragging=true;$('spVal').textContent=$('spSlider').value+'%';sendLedThrottled({speed:+$('spSlider').value,save:false});};
  $('spSlider').onchange=()=>{dragging=false;sendLed({speed:+$('spSlider').value,save:true});};
  $('colorPicker').oninput=()=>{dragging=true;$('hexTag').textContent=$('colorPicker').value.toUpperCase();sendLedThrottled({color:$('colorPicker').value,power:true,save:false});};
  $('colorPicker').onchange=()=>{dragging=false;sendLed({color:$('colorPicker').value,power:true,save:true});};

  $('xzVolSlider').oninput=()=>{audioDragging=true;$('xzVolVal').textContent=$('xzVolSlider').value+'%';};
  $('xzVolSlider').onchange=()=>{audioDragging=false;postAudio({xiaozhi_volume:+$('xzVolSlider').value},'小智音量 '+$('xzVolSlider').value+'%');};
  $('xaVolSlider').oninput=()=>{audioDragging=true;$('xaVolVal').textContent=$('xaVolSlider').value+'%';};
  $('xaVolSlider').onchange=()=>{audioDragging=false;postAudio({xiaoai_volume:+$('xaVolSlider').value},'小爱音量 '+$('xaVolSlider').value+'%');};
  $('xaMaxSlider').oninput=()=>{audioDragging=true;$('xaMaxVal').textContent=$('xaMaxSlider').value+'%';};
  $('xaMaxSlider').onchange=()=>{audioDragging=false;postAudio({xiaoai_max_volume:+$('xaMaxSlider').value},'安全上限已保存: '+$('xaMaxSlider').value+'%');};
  $('lcdBrSlider').oninput=()=>{audioDragging=true;$('lcdBrVal').textContent=$('lcdBrSlider').value+'%';};
  $('lcdBrSlider').onchange=()=>{audioDragging=false;deskCmd({cmd:'set_brightness',brightness:+$('lcdBrSlider').value},'屏幕亮度 '+$('lcdBrSlider').value+'%');};

  $('panSlider').oninput=()=>{gmbDragging=true;$('panVal').textContent=$('panSlider').value+'°';$('gmbStat').textContent=$('panSlider').value+'° / '+$('tiltSlider').value+'°';sendGimbalMove(+$('panSlider').value,+$('tiltSlider').value);};
  $('panSlider').onchange=()=>{gmbDragging=false;deskCmd({cmd:'gimbal_move',pan:+$('panSlider').value,tilt:+$('tiltSlider').value,speed:220});};
  $('tiltSlider').oninput=()=>{gmbDragging=true;$('tiltVal').textContent=$('tiltSlider').value+'°';$('gmbStat').textContent=$('panSlider').value+'° / '+$('tiltSlider').value+'°';sendGimbalMove(+$('panSlider').value,+$('tiltSlider').value);};
  $('tiltSlider').onchange=()=>{gmbDragging=false;deskCmd({cmd:'gimbal_move',pan:+$('panSlider').value,tilt:+$('tiltSlider').value,speed:220});};

  setLayout(layout);
  initCarControls();
  pollState();
  loadAudio(false);
  setInterval(pollState, 1500);
}
init();
</script>
</body>
</html>)NEKOHTML";
};

#endif  // NEKO_LED_WEB_H
