#ifndef NEKO_LED_WEB_H
#define NEKO_LED_WEB_H

#include "application.h"
#include "audio_codec.h"
#include "neko_led_ring.h"
#include "xiaoai_music_client.h"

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
            esp_timer_start_periodic(watch_timer_, 2000 * 1000);  // check every 2s until started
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
        config.max_uri_handlers = 18;
        config.lru_purge_enable = true;
        config.recv_wait_timeout = 30;
        config.send_wait_timeout = 15;

        esp_err_t err = httpd_start(&server_, &config);
        if (err != ESP_OK) {
            ESP_LOGE(kTag, "Failed to start LED Web server on port %u: %s",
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
            {"/api/ota/upload", HTTP_POST, HandleOtaUpload, this},
            {"/api/ota/url", HTTP_POST, HandleOtaUrl, this},
            {"/api/led/state", HTTP_OPTIONS, HandleOptions, this},
            {"/api/led/set", HTTP_OPTIONS, HandleOptions, this},
            {"/api/led/test", HTTP_OPTIONS, HandleOptions, this},
            {"/api/audio/state", HTTP_OPTIONS, HandleOptions, this},
            {"/api/audio/set", HTTP_OPTIONS, HandleOptions, this},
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
        ESP_LOGI(kTag, "Neko 9-LED Ring Visual Studio ready: %s", url.c_str());
        ESP_LOGI(kTag, "====================================================");
        if (on_ready_) {
            on_ready_(url);
        }
        return true;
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
    static constexpr const char* kTag = "NekoLedWeb";

    NekoLedRing& ring_;
    httpd_handle_t server_ = nullptr;
    esp_timer_handle_t watch_timer_ = nullptr;
    std::atomic<bool> start_scheduled_{false};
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

    static void AddCorsHeaders(httpd_req_t* req) {
        httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
        httpd_resp_set_hdr(req, "Access-Control-Allow-Methods", "GET, POST, OPTIONS");
        httpd_resp_set_hdr(req, "Access-Control-Allow-Headers", "Content-Type");
        httpd_resp_set_hdr(req, "Cache-Control", "no-store");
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
        cJSON_AddStringToObject(root, "ip", wifi.GetIpAddress().c_str());
        cJSON_AddStringToObject(root, "ssid", wifi.GetSsid().c_str());
        cJSON_AddNumberToObject(root, "rssi", wifi.GetRssi());
        cJSON_AddNumberToObject(root, "port", kPort);
        if (auto* codec = Board::GetInstance().GetAudioCodec()) {
            cJSON_AddNumberToObject(root, "xiaozhi_volume", codec->output_volume());
        }
        cJSON_AddNumberToObject(root, "xiaoai_max_volume", XiaoAiMusicClient::GetMaxSafeVolume());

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
        if (raw) {
            cJSON_free(raw);
        }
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

        int total = req->content_len;
        if (total <= 0 || total > 2048) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"error\":\"invalid body length\"}");
        }

        std::string body;
        body.reserve(total);
        char chunk[256];
        int remaining = total;
        while (remaining > 0) {
            int want = remaining < static_cast<int>(sizeof(chunk))
                           ? remaining
                           : static_cast<int>(sizeof(chunk));
            int got = httpd_req_recv(req, chunk, want);
            if (got <= 0) {
                if (got == HTTPD_SOCK_ERR_TIMEOUT) {
                    continue;
                }
                httpd_resp_set_status(req, "408 Request Timeout");
                return httpd_resp_sendstr(req, "{\"error\":\"recv failed\"}");
            }
            body.append(chunk, got);
            remaining -= got;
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
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        int xz_vol = 0;
        if (auto* codec = Board::GetInstance().GetAudioCodec()) {
            xz_vol = codec->output_volume();
        }
        int xa_vol = -1;
        XiaoAiMusicClient xm;
        bool xa_ok = xm.GetVolume(xa_vol, 3500);
        int xa_max = XiaoAiMusicClient::GetMaxSafeVolume();

        cJSON* root = cJSON_CreateObject();
        cJSON_AddBoolToObject(root, "ok", true);
        cJSON_AddNumberToObject(root, "xiaozhi_volume", xz_vol);
        cJSON_AddNumberToObject(root, "xiaoai_volume", xa_vol);
        cJSON_AddBoolToObject(root, "xiaoai_online", xa_ok);
        cJSON_AddNumberToObject(root, "xiaoai_max_volume", xa_max);
        char* raw = cJSON_PrintUnformatted(root);
        std::string out = raw ? raw : "{\"ok\":false}";
        if (raw) cJSON_free(raw);
        cJSON_Delete(root);
        return httpd_resp_send(req, out.c_str(), out.size());
    }

    static esp_err_t HandleSetAudioState(httpd_req_t* req) {
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        int total = req->content_len;
        if (total <= 0 || total > 1024) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"invalid body\"}");
        }
        std::string body(total, '\0');
        int off = 0;
        while (off < total) {
            int got = httpd_req_recv(req, body.data() + off, total - off);
            if (got <= 0) {
                if (got == HTTPD_SOCK_ERR_TIMEOUT) continue;
                httpd_resp_set_status(req, "408 Request Timeout");
                return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"recv timeout\"}");
            }
            off += got;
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
            XiaoAiMusicClient xm;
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

    static esp_err_t HandleOtaUrl(httpd_req_t* req) {
        AddCorsHeaders(req);
        httpd_resp_set_type(req, "application/json");
        int total = req->content_len;
        if (total <= 0 || total > 1024) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"invalid body length\"}");
        }
        std::string body(total, '\0');
        int off = 0;
        while (off < total) {
            int got = httpd_req_recv(req, body.data() + off, total - off);
            if (got <= 0) {
                if (got == HTTPD_SOCK_ERR_TIMEOUT) continue;
                httpd_resp_set_status(req, "408 Request Timeout");
                return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"recv timeout\"}");
            }
            off += got;
        }
        cJSON* root = cJSON_Parse(body.c_str());
        std::string url;
        if (root != nullptr) {
            cJSON* item = cJSON_GetObjectItemCaseSensitive(root, "url");
            if (cJSON_IsString(item) && item->valuestring != nullptr) {
                url = item->valuestring;
            }
            cJSON_Delete(root);
        }
        if (url.rfind("http://", 0) != 0 && url.rfind("https://", 0) != 0) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"url must start with http:// or https://\"}");
        }
        ESP_LOGI(kTag, "Web OTA URL requested: %s", url.c_str());
        Application::GetInstance().Schedule([url]() {
            Application::GetInstance().UpgradeFirmware(url, "WebOTA");
        });
        return httpd_resp_sendstr(req, "{\"ok\":true,\"message\":\"OTA upgrade started, device will reboot\"}");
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
        esp_err_t err = esp_ota_begin(update_part, OTA_WITH_SEQUENTIAL_WRITES, &ota_handle);
        if (err != ESP_OK) {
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
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"upload or flash write failed\"}");
        }
        if (esp_ota_end(ota_handle) != ESP_OK) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"firmware validation failed\"}");
        }
        if (esp_ota_set_boot_partition(update_part) != ESP_OK) {
            httpd_resp_set_status(req, "500 Internal Server Error");
            return httpd_resp_sendstr(req, "{\"ok\":false,\"error\":\"set boot partition failed\"}");
        }
        ESP_LOGI(kTag, "Web OTA upload OK (%d bytes), rebooting...", total);
        httpd_resp_sendstr(req, "{\"ok\":true,\"message\":\"OTA flashed, rebooting now\"}");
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
<title>星瞳猫娘 · 9灯环视觉控制台</title>
<style>
:root{
  --bg:#0d0b18;--card:#171329;--card2:#201a38;--border:rgba(255,255,255,.09);
  --text:#f5f2ff;--muted:#a49bc2;--accent:#ff69b4;--accent2:#6ee7d8;
}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
body{
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  background:radial-gradient(circle at 20% 0%,#261844 0%,var(--bg) 52%);
  color:var(--text);min-height:100vh;padding:16px 14px 36px;
}
.wrap{max-width:760px;margin:0 auto;display:grid;gap:14px}
header{
  display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;
  background:var(--card);border:1px solid var(--border);border-radius:18px;padding:14px 18px;
}
.brand{display:flex;align-items:center;gap:11px}
.logo{
  width:40px;height:40px;border-radius:12px;display:grid;place-items:center;font-size:21px;
  background:linear-gradient(135deg,#ff69b4,#7c5cff);box-shadow:0 4px 18px rgba(255,105,180,.35);
}
h1{font-size:17px;font-weight:700;letter-spacing:.3px}
.sub{font-size:12px;color:var(--muted);margin-top:2px}
.pills{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.pill{
  font-size:11px;color:var(--muted);background:var(--card2);border:1px solid var(--border);
  padding:5px 10px;border-radius:999px;display:flex;align-items:center;gap:6px;
}
.dot{width:7px;height:7px;border-radius:50%;background:#4ade80;box-shadow:0 0 8px #4ade80}
.dot.off{background:#f87171;box-shadow:0 0 8px #f87171}

.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media(max-width:680px){.grid{grid-template-columns:1fr}}

.card{
  background:var(--card);border:1px solid var(--border);border-radius:18px;padding:16px;
}
.card-hd{display:flex;align-items:center;justify-content:space-between;margin-bottom:12px}
.card-title{font-size:14px;font-weight:600;color:#e7e0ff}
.hint{font-size:11px;color:var(--muted)}

.stage{
  position:relative;display:flex;flex-direction:column;align-items:center;justify-content:center;
  padding:10px 0 6px;
}
.halo{
  position:absolute;width:210px;height:210px;border-radius:50%;filter:blur(42px);
  opacity:.32;pointer-events:none;transition:background .35s,opacity .35s;
}
svg#ringSvg{width:236px;height:236px;position:relative;z-index:2;overflow:visible}
.led-node{cursor:pointer;transition:transform .14s ease}
.led-node:hover{filter:brightness(1.18)}
.ring-tools{
  display:flex;gap:8px;flex-wrap:wrap;justify-content:center;margin-top:10px;z-index:2;
}
.mini-btn{
  border:1px solid var(--border);background:var(--card2);color:var(--text);
  font-size:12px;padding:6px 11px;border-radius:10px;cursor:pointer;transition:.16s;
}
.mini-btn:hover{border-color:rgba(255,105,180,.55);background:#292149}
.mini-btn.active{border-color:var(--accent);background:rgba(255,105,180,.2);color:#ffd2ea}

.power-row{display:flex;gap:10px;margin-bottom:14px}
.btn-main{
  flex:1;padding:12px 14px;border-radius:14px;border:none;font-size:14px;font-weight:700;
  cursor:pointer;transition:.18s;display:flex;align-items:center;justify-content:center;gap:7px;
}
.btn-power{background:linear-gradient(135deg,#ff5fa8,#9b6bff);color:#fff;box-shadow:0 6px 20px rgba(255,95,168,.3)}
.btn-power.is-off{background:#27223e;color:var(--muted);box-shadow:none}
.btn-test{background:#241e3d;color:#7cece0;border:1px solid rgba(110,231,216,.35)}
.btn-test:hover{background:#2d2550}

.slider-box{margin-bottom:14px}
.slider-top{display:flex;justify-content:space-between;font-size:13px;margin-bottom:7px}
.val{color:var(--accent2);font-weight:700;font-variant-numeric:tabular-nums}
input[type=range]{
  width:100%;height:7px;border-radius:999px;background:#2a2346;outline:none;-webkit-appearance:none;
}
input[type=range]::-webkit-slider-thumb{
  -webkit-appearance:none;width:20px;height:20px;border-radius:50%;
  background:linear-gradient(135deg,#ff77bc,#7cece0);cursor:pointer;
  box-shadow:0 0 12px rgba(255,119,188,.6);border:2px solid #fff;
}

.color-row{display:flex;align-items:center;gap:12px;margin-bottom:12px}
input[type=color]{
  width:52px;height:40px;border:none;border-radius:12px;background:none;cursor:pointer;padding:0;
}
.hex-tag{
  font-family:ui-monospace,Consolas,monospace;font-size:14px;background:var(--card2);
  border:1px solid var(--border);padding:8px 12px;border-radius:10px;color:#fff;letter-spacing:.5px;
}
.swatches{display:grid;grid-template-columns:repeat(5,1fr);gap:8px}
.sw{
  height:32px;border-radius:10px;border:2px solid rgba(255,255,255,.15);cursor:pointer;
  transition:transform .14s,border-color .14s;position:relative;
}
.sw:hover{transform:translateY(-2px);border-color:#fff}
.sw span{
  position:absolute;inset:0;display:grid;place-items:center;font-size:10px;
  color:#fff;text-shadow:0 1px 3px rgba(0,0,0,.85);font-weight:600;
}

.modes{display:grid;grid-template-columns:repeat(4,1fr);gap:9px}
@media(max-width:520px){.modes{grid-template-columns:repeat(2,1fr)}}
.mode-btn{
  background:var(--card2);border:1px solid var(--border);border-radius:14px;
  padding:11px 8px;color:var(--text);cursor:pointer;transition:.16s;
  display:flex;flex-direction:column;align-items:center;gap:4px;
}
.mode-btn .ico{font-size:20px}
.mode-btn .lbl{font-size:12px;font-weight:600}
.mode-btn:hover{border-color:rgba(255,105,180,.5);transform:translateY(-1px)}
.mode-btn.active{
  background:linear-gradient(135deg,rgba(255,105,180,.26),rgba(124,92,255,.26));
  border-color:#ff79be;box-shadow:0 0 16px rgba(255,105,180,.24);
}

.toast{
  position:fixed;bottom:18px;left:50%;transform:translateX(-50%) translateY(20px);
  background:rgba(24,20,44,.95);border:1px solid rgba(255,105,180,.45);color:#fff;
  padding:9px 16px;border-radius:999px;font-size:13px;opacity:0;pointer-events:none;
  transition:.22s;z-index:99;box-shadow:0 8px 28px rgba(0,0,0,.45);
}
.toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <div class="logo">🐾</div>
      <div>
        <h1>星瞳猫娘 · 9灯环视觉控制台</h1>
        <div class="sub">ESP32-S3 · GPIO 9 · WS2812B × 9 实时光效中枢</div>
      </div>
    </div>
    <div class="pills">
      <div class="pill"><span class="dot" id="connDot"></span><span id="connText">连接中...</span></div>
      <div class="pill" id="aiPill">AI: idle</div>
    </div>
  </header>

  <div class="grid">
    <section class="card">
      <div class="card-hd">
        <span class="card-title">实时灯环预览（点击单珠可涂色）</span>
        <span class="hint" id="modeBadge">rainbow</span>
      </div>
      <div class="stage">
        <div class="halo" id="halo"></div>
        <svg id="ringSvg" viewBox="-120 -120 240 240">
          <defs>
            <filter id="glow" x="-60%" y="-60%" width="220%" height="220%">
              <feGaussianBlur stdDeviation="5" result="blur"/>
              <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>
            </filter>
          </defs>
          <circle cx="0" cy="0" r="88" fill="#120f22" stroke="rgba(255,255,255,.12)" stroke-width="20"/>
          <circle cx="0" cy="0" r="88" fill="none" stroke="rgba(255,255,255,.08)" stroke-width="1"/>
          <text x="0" y="-4" text-anchor="middle" fill="#a49bc2" font-size="11">WS2812B</text>
          <text x="0" y="13" text-anchor="middle" fill="#6f6690" font-size="10" id="centerHint">9 LEDs</text>
          <g id="ledsGroup"></g>
        </svg>
        <div class="ring-tools">
          <button class="mini-btn active" id="lay9" onclick="setLayout('ring9')">环形 9 珠</button>
          <button class="mini-btn" id="lay81" onclick="setLayout('ring8c1')">8外 + 1中心</button>
          <button class="mini-btn" onclick="fillAllCustom()">全环涂当前色</button>
          <button class="mini-btn" onclick="fillRainbowCustom()">彩虹单珠</button>
        </div>
      </div>
    </section>

    <section class="card">
      <div class="card-hd">
        <span class="card-title">开关 · 亮度 · 颜色</span>
        <span class="hint">安全限流 70%</span>
      </div>
      <div class="power-row">
        <button class="btn-main btn-power" id="powerBtn" onclick="togglePower()">⚡ 开灯中</button>
        <button class="btn-main btn-test" onclick="runSolderTest()">🔍 逐珠焊接自检</button>
      </div>

      <div class="slider-box">
        <div class="slider-top"><span>亮度</span><span class="val" id="brVal">45%</span></div>
        <input type="range" id="brSlider" min="0" max="100" value="45">
      </div>
      <div class="slider-box">
        <div class="slider-top"><span>动画速度</span><span class="val" id="spVal">50%</span></div>
        <input type="range" id="spSlider" min="1" max="100" value="50">
      </div>

      <div class="color-row">
        <input type="color" id="colorPicker" value="#ff69b4">
        <span class="hex-tag" id="hexTag">#FF69B4</span>
        <span class="hint">选色同时作用于纯色/呼吸/跑马/手绘</span>
      </div>
      <div class="swatches" id="swatches"></div>
    </section>
  </div>

  <section class="card">
    <div class="card-hd">
      <span class="card-title">灯效模式</span>
      <span class="hint">也可语音对星瞳说「把灯环调成粉色呼吸灯」</span>
    </div>
    <div class="modes" id="modesGrid"></div>
  </section>

  <section class="card" style="margin-top:16px">
    <div class="card-hd">
      <span class="card-title">🔊 小智 & 小爱双音量控制台</span>
      <button class="btn" onclick="loadAudio(true)" style="flex:0 0 auto;padding:5px 10px;font-size:12px">刷新小爱</button>
    </div>
    <div class="slider-box">
      <div class="slider-top">
        <span>🐱 小智本机喇叭</span>
        <span style="display:flex;align-items:center;gap:8px">
          <span class="val" id="xzVolVal">--%</span>
          <button class="btn" onclick="setXzVol(0)" style="padding:3px 8px;font-size:11px;flex:0 0 auto">静音</button>
        </span>
      </div>
      <input type="range" id="xzVolSlider" min="0" max="100" value="70">
    </div>
    <div class="slider-box">
      <div class="slider-top"><span>🎵 小爱音箱实时音量（云端直控）</span><span class="val" id="xaVolVal">--%</span></div>
      <input type="range" id="xaVolSlider" min="1" max="100" value="15">
    </div>
    <div class="slider-box" style="margin-bottom:0">
      <div class="slider-top"><span>🔒 小爱语音安全音量上限（默认15，可自由放开）</span><span class="val" id="xaMaxVal">15%</span></div>
      <input type="range" id="xaMaxSlider" min="1" max="100" value="15">
    </div>
  </section>

  <section class="card" style="margin-top:16px">
    <div class="card-hd">
      <span class="card-title">📡 Wi-Fi 无线 OTA 刷机</span>
      <span class="hint" id="otaHint">免数据线 · 选 xiaozhi.bin 直接上传</span>
    </div>
    <div class="btn-row" style="align-items:center">
      <input type="file" id="otaFile" accept=".bin" style="flex:1;font-size:12px;color:#cbd5e1">
      <button class="btn primary" id="otaBtn" onclick="uploadOta()" style="flex:0 0 auto">上传刷机</button>
    </div>
  </section>
</div>
<div class="toast" id="toast"></div>

<script>
const MODES = [
  {id:'rainbow', ico:'🌈', lbl:'彩虹流光'},
  {id:'breathe', ico:'💗', lbl:'呼吸灯'},
  {id:'solid',   ico:'🎨', lbl:'纯色常亮'},
  {id:'chase',   ico:'☄️', lbl:'彗星跑马'},
  {id:'sparkle', ico:'✨', lbl:'星光闪烁'},
  {id:'aurora',  ico:'🌌', lbl:'极光流影'},
  {id:'follow_ai',ico:'🐱',lbl:'跟随猫娘'},
  {id:'custom',  ico:'🖌️', lbl:'单珠手绘'},
];
const PRESETS = [
  {name:'樱粉', hex:'#ff69b4'},{name:'星紫', hex:'#a855f7'},
  {name:'赛博蓝',hex:'#38bdf8'},{name:'薄荷', hex:'#34d399'},
  {name:'极光青',hex:'#22d3ee'},{name:'暖阳', hex:'#fb923c'},
  {name:'蜜黄', hex:'#facc15'},{name:'绯红', hex:'#f43f5e'},
  {name:'暖白', hex:'#ffecd2'},{name:'冷白', hex:'#e2f1ff'},
];

let state = {
  power:true, mode:'rainbow', brightness:45, speed:50, color:'#ff69b4',
  pixels:Array(9).fill('#ff69b4'), live:Array(9).fill('#ff69b4'), device_state:'idle'
};
let layout = localStorage.getItem('neko_led_layout') || 'ring9';
let throttleTimer = null;
let dragging = false;

function showToast(msg){
  const el = document.getElementById('toast');
  el.textContent = msg; el.classList.add('show');
  clearTimeout(el._t); el._t = setTimeout(()=>el.classList.remove('show'), 2200);
}

function getLedCoords(){
  const pts = [];
  if(layout === 'ring8c1'){
    for(let i=0;i<8;i++){
      const a = (-90 + i*45) * Math.PI / 180;
      pts.push({x: Math.cos(a)*86, y: Math.sin(a)*86});
    }
    pts.push({x:0, y:0});
  } else {
    for(let i=0;i<9;i++){
      const a = (-90 + i*(360/9)) * Math.PI / 180;
      pts.push({x: Math.cos(a)*86, y: Math.sin(a)*86});
    }
  }
  return pts;
}

function buildRingSvg(){
  const g = document.getElementById('ledsGroup');
  const pts = getLedCoords();
  document.getElementById('centerHint').style.display = layout==='ring8c1' ? 'none' : '';
  g.innerHTML = '';
  pts.forEach((p, idx)=>{
    const ng = document.createElementNS('http://www.w3.org/2000/svg','g');
    ng.setAttribute('class','led-node');
    ng.onclick = ()=>paintPixel(idx);

    const halo = document.createElementNS('http://www.w3.org/2000/svg','circle');
    halo.setAttribute('cx', p.x); halo.setAttribute('cy', p.y); halo.setAttribute('r', 17);
    halo.setAttribute('id', 'ledH'+idx); halo.setAttribute('opacity', '0.45');
    halo.setAttribute('filter', 'url(#glow)');

    const c = document.createElementNS('http://www.w3.org/2000/svg','circle');
    c.setAttribute('cx', p.x); c.setAttribute('cy', p.y); c.setAttribute('r', 13);
    c.setAttribute('stroke','rgba(255,255,255,.55)'); c.setAttribute('stroke-width','1.6');
    c.setAttribute('id', 'ledC'+idx);

    const t = document.createElementNS('http://www.w3.org/2000/svg','text');
    t.setAttribute('x', p.x); t.setAttribute('y', p.y+4);
    t.setAttribute('text-anchor','middle'); t.setAttribute('font-size','10');
    t.setAttribute('font-weight','700'); t.setAttribute('fill','#fff');
    t.setAttribute('style','pointer-events:none;text-shadow:0 1px 2px #000');
    t.textContent = idx;

    ng.append(halo, c, t);
    g.appendChild(ng);
  });
  updateRingColors();
}

function setLayout(l){
  layout = l; localStorage.setItem('neko_led_layout', l);
  document.getElementById('lay9').classList.toggle('active', l==='ring9');
  document.getElementById('lay81').classList.toggle('active', l==='ring8c1');
  buildRingSvg();
}

function updateRingColors(){
  const live = state.live || state.pixels;
  const off = !state.power || state.night_suppressed || state.brightness === 0;
  let avgR=0, avgG=0, avgB=0;
  for(let i=0;i<9;i++){
    const hex = off ? '#1b172c' : (live[i] || '#1b172c');
    const c = document.getElementById('ledC'+i);
    const h = document.getElementById('ledH'+i);
    if(c) c.setAttribute('fill', hex);
    if(h){ h.setAttribute('fill', hex); h.setAttribute('opacity', off ? '0' : '0.6'); }
    if(!off && hex.length===7){
      avgR += parseInt(hex.slice(1,3),16);
      avgG += parseInt(hex.slice(3,5),16);
      avgB += parseInt(hex.slice(5,7),16);
    }
  }
  const halo = document.getElementById('halo');
  if(off){
    halo.style.opacity = '0.05';
  } else {
    halo.style.background = `rgb(${Math.round(avgR/9)},${Math.round(avgG/9)},${Math.round(avgB/9)})`;
    halo.style.opacity = String(0.15 + (state.brightness/100)*0.35);
  }
}

function syncUi(){
  const pb = document.getElementById('powerBtn');
  pb.classList.toggle('is-off', !state.power);
  pb.textContent = state.power ? '⚡ 灯环开启中' : '🌙 已关灯（点击开启）';

  if(!dragging){
    document.getElementById('brSlider').value = state.brightness;
    document.getElementById('brVal').textContent = state.brightness + '%';
    document.getElementById('spSlider').value = state.speed;
    document.getElementById('spVal').textContent = state.speed + '%';
    document.getElementById('colorPicker').value = state.color;
    document.getElementById('hexTag').textContent = state.color.toUpperCase();
  }
  document.getElementById('modeBadge').textContent = state.mode;
  document.getElementById('aiPill').textContent = 'AI: ' + (state.device_state || 'idle');
  document.querySelectorAll('.mode-btn').forEach(b=>{
    b.classList.toggle('active', b.dataset.mode === state.mode);
  });
  updateRingColors();
}

async function sendCmd(payload){
  try{
    const res = await fetch('/api/led/set',{
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(payload)
    });
    if(res.ok){
      state = await res.json();
      setConn(true); syncUi(); syncAudioFromState();
    }
  }catch(e){ setConn(false); }
}

function sendThrottled(payload){
  clearTimeout(throttleTimer);
  throttleTimer = setTimeout(()=>sendCmd(payload), 65);
}

function togglePower(){
  sendCmd({power: !state.power, save:true});
}

async function runSolderTest(){
  showToast('🔍 开始逐珠自检：红 → 绿 → 蓝 → 白 (0~8号灯珠)');
  try{
    const res = await fetch('/api/led/test', {method:'POST'});
    if(res.ok){ state = await res.json(); syncUi(); }
  }catch(e){ showToast('请求失败，请检查网络'); }
}

function paintPixel(idx){
  const hex = document.getElementById('colorPicker').value;
  sendCmd({pixel:{index:idx, color:hex}, save:true});
  showToast(`已将 #${idx} 号灯珠设为 ${hex.toUpperCase()}`);
}

function fillAllCustom(){
  const hex = document.getElementById('colorPicker').value;
  sendCmd({mode:'custom', power:true, pixels:Array(9).fill(hex), save:true});
  showToast('已将 9 颗灯珠全部涂色');
}

function fillRainbowCustom(){
  const cols = ['#ff3b6b','#ff8c3b','#ffe03b','#44e87a','#2ce8d8','#3b9eff','#7f5cff','#df4cff','#ffffff'];
  sendCmd({mode:'custom', power:true, pixels:cols, save:true});
  showToast('已填充 9 色彩虹单珠');
}

function setConn(ok){
  document.getElementById('connDot').classList.toggle('off', !ok);
  document.getElementById('connText').textContent = ok
    ? `${state.ip || '在线'} (${state.rssi || '--'}dBm)`
    : '离线重连中';
}

async function pollState(){
  if(dragging) return;
  try{
    const res = await fetch('/api/led/state');
    if(res.ok){
      state = await res.json();
      setConn(true); syncUi(); syncAudioFromState();
    }
  }catch(e){ setConn(false); }
}

function init(){
  // Build mode cards
  const mg = document.getElementById('modesGrid');
  MODES.forEach(m=>{
    const b = document.createElement('button');
    b.className = 'mode-btn'; b.dataset.mode = m.id;
    b.innerHTML = `<span class="ico">${m.ico}</span><span class="lbl">${m.lbl}</span>`;
    b.onclick = ()=>sendCmd({mode:m.id, power:true, save:true});
    mg.appendChild(b);
  });

  // Build color swatches
  const sw = document.getElementById('swatches');
  PRESETS.forEach(p=>{
    const d = document.createElement('button');
    d.className = 'sw'; d.style.background = p.hex;
    d.innerHTML = `<span>${p.name}</span>`;
    d.onclick = ()=>{
      document.getElementById('colorPicker').value = p.hex;
      document.getElementById('hexTag').textContent = p.hex.toUpperCase();
      const nextMode = (state.mode==='rainbow'||state.mode==='aurora'||state.mode==='test') ? 'solid' : state.mode;
      sendCmd({color:p.hex, mode:nextMode, power:true, save:true});
    };
    sw.appendChild(d);
  });

  // Sliders
  const br = document.getElementById('brSlider');
  br.addEventListener('input', ()=>{
    dragging = true;
    document.getElementById('brVal').textContent = br.value + '%';
    sendThrottled({brightness: parseInt(br.value,10), power:true, save:false});
  });
  br.addEventListener('change', ()=>{
    dragging = false;
    sendCmd({brightness: parseInt(br.value,10), power:true, save:true});
  });

  const sp = document.getElementById('spSlider');
  sp.addEventListener('input', ()=>{
    dragging = true;
    document.getElementById('spVal').textContent = sp.value + '%';
    sendThrottled({speed: parseInt(sp.value,10), save:false});
  });
  sp.addEventListener('change', ()=>{
    dragging = false;
    sendCmd({speed: parseInt(sp.value,10), save:true});
  });

  const cp = document.getElementById('colorPicker');
  cp.addEventListener('input', ()=>{
    dragging = true;
    document.getElementById('hexTag').textContent = cp.value.toUpperCase();
    sendThrottled({color: cp.value, power:true, save:false});
  });
  cp.addEventListener('change', ()=>{
    dragging = false;
    sendCmd({color: cp.value, power:true, save:true});
  });

  setLayout(layout);
  bindAudioSliders();
  pollState();
  loadAudio(false);
  setInterval(pollState, 320);
}
let audioDragging = false;
function syncAudioFromState(){
  if(audioDragging) return;
  if(typeof state.xiaozhi_volume === 'number'){
    document.getElementById('xzVolSlider').value = state.xiaozhi_volume;
    document.getElementById('xzVolVal').textContent = state.xiaozhi_volume + '%';
  }
  if(typeof state.xiaoai_max_volume === 'number'){
    document.getElementById('xaMaxSlider').value = state.xiaoai_max_volume;
    document.getElementById('xaMaxVal').textContent = state.xiaoai_max_volume + '%';
  }
}
async function loadAudio(notify){
  try{
    const r = await fetch('/api/audio/state');
    if(!r.ok) return;
    const d = await r.json();
    if(typeof d.xiaozhi_volume === 'number'){
      document.getElementById('xzVolSlider').value = d.xiaozhi_volume;
      document.getElementById('xzVolVal').textContent = d.xiaozhi_volume + '%';
    }
    if(typeof d.xiaoai_max_volume === 'number'){
      document.getElementById('xaMaxSlider').value = d.xiaoai_max_volume;
      document.getElementById('xaMaxVal').textContent = d.xiaoai_max_volume + '%';
    }
    if(d.xiaoai_online && d.xiaoai_volume >= 0){
      document.getElementById('xaVolSlider').value = Math.max(1, d.xiaoai_volume);
      document.getElementById('xaVolVal').textContent = d.xiaoai_volume + '%';
      if(notify) showToast('小爱当前音量 ' + d.xiaoai_volume + '%');
    } else if(notify){
      showToast('读取小爱音量失败');
    }
  }catch(e){ if(notify) showToast('网络异常'); }
}
async function postAudio(payload, msg){
  try{
    const r = await fetch('/api/audio/set', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    const d = await r.json();
    if(d.ok){
      if(msg) showToast(msg);
    } else showToast('调节失败');
  }catch(e){ showToast('请求失败'); }
}
function setXzVol(v){
  document.getElementById('xzVolSlider').value = v;
  document.getElementById('xzVolVal').textContent = v + '%';
  postAudio({xiaozhi_volume: v}, v===0 ? '小智已静音' : ('小智音量 ' + v + '%'));
}
function bindAudioSliders(){
  const xz = document.getElementById('xzVolSlider');
  xz.addEventListener('input', ()=>{ audioDragging=true; document.getElementById('xzVolVal').textContent = xz.value + '%'; });
  xz.addEventListener('change', ()=>{ audioDragging=false; postAudio({xiaozhi_volume: parseInt(xz.value,10)}, '小智音量 ' + xz.value + '%'); });
  const xa = document.getElementById('xaVolSlider');
  xa.addEventListener('input', ()=>{ audioDragging=true; document.getElementById('xaVolVal').textContent = xa.value + '%'; });
  xa.addEventListener('change', ()=>{ audioDragging=false; postAudio({xiaoai_volume: parseInt(xa.value,10)}, '小爱音量 ' + xa.value + '%'); });
  const xm = document.getElementById('xaMaxSlider');
  xm.addEventListener('input', ()=>{ audioDragging=true; document.getElementById('xaMaxVal').textContent = xm.value + '%'; });
  xm.addEventListener('change', ()=>{ audioDragging=false; postAudio({xiaoai_max_volume: parseInt(xm.value,10)}, '小爱安全上限已保存: ' + xm.value + '%'); });
}
function uploadOta(){
  const inp = document.getElementById('otaFile');
  const btn = document.getElementById('otaBtn');
  const hint = document.getElementById('otaHint');
  if(!inp.files || !inp.files[0]){ showToast('请先选择 xiaozhi.bin'); return; }
  const f = inp.files[0];
  btn.disabled = true;
  const xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/ota/upload', true);
  xhr.setRequestHeader('Content-Type', 'application/octet-stream');
  xhr.upload.onprogress = (e)=>{
    if(e.lengthComputable){
      const pct = Math.round(e.loaded * 100 / e.total);
      hint.textContent = '上传写入中 ' + pct + '%...';
    }
  };
  xhr.onload = ()=>{
    btn.disabled = false;
    if(xhr.status === 200){
      hint.textContent = '✅ 刷机成功，设备重启中...';
      showToast('OTA 刷机成功，正在重启');
    } else {
      hint.textContent = '❌ 失败: ' + xhr.responseText;
      showToast('OTA 失败');
    }
  };
  xhr.onerror = ()=>{ btn.disabled = false; hint.textContent = '❌ 网络中断'; };
  xhr.send(f);
}
init();
</script>
</body>
</html>)NEKOHTML";
};

#endif  // NEKO_LED_WEB_H
