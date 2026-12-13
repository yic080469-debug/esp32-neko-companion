#pragma once

#include "board.h"
#include "cjson_utils.h"
#include "settings.h"

#include <cJSON.h>
#include <esp_log.h>

#include <algorithm>
#include <cctype>
#include <string>

#if __has_include("xiaoai_token_local.h")
#include "xiaoai_token_local.h"
#endif
#ifndef XIAOAI_DEFAULT_API_TOKEN
#define XIAOAI_DEFAULT_API_TOKEN ""
#endif

struct XiaoAiMusicStatus {
    bool online = false;
    bool is_playing = false;
    std::string cur_music;
    std::string cur_playlist;
    int offset = 0;
    int duration = 0;
};

class XiaoAiMusicClient {
public:
    static constexpr const char* kDefaultBaseUrl = "http://47.238.187.41:8090";
    static constexpr const char* kDefaultDid = "2120882838";
    static constexpr const char* kDefaultApiToken = XIAOAI_DEFAULT_API_TOKEN;
    static constexpr int kMaxSafeVolume = 15;

    static int GetMaxSafeVolume() {
        Settings settings("xiaoai", false);
        int cap = settings.GetInt("max_vol", kMaxSafeVolume);
        return std::clamp(cap, 1, 100);
    }

    static int SetMaxSafeVolume(int cap) {
        int clamped = std::clamp(cap, 1, 100);
        Settings settings("xiaoai", true);
        settings.SetInt("max_vol", clamped);
        return clamped;
    }

    bool GetVolume(int& out_vol, int timeout_ms = 3500) {
        out_vol = -1;
        std::string resp;
        int status = 0;
        if (!HttpRequest("GET", GetBaseUrl() + "/getvolume?did=" + GetDid(), "", resp, status, timeout_ms)) {
            return false;
        }
        CJsonUniquePtr parsed(cJSON_Parse(resp.c_str()));
        if (!parsed || !cJSON_IsObject(parsed.get())) {
            return false;
        }
        if (auto* v = cJSON_GetObjectItemCaseSensitive(parsed.get(), "volume"); cJSON_IsNumber(v)) {
            out_vol = std::clamp(static_cast<int>(v->valuedouble), 0, 100);
            return true;
        }
        return false;
    }

    bool SetVolume(int volume, bool enforce_cap, int& applied_out, int timeout_ms = 4000) {
        int cap = enforce_cap ? GetMaxSafeVolume() : 100;
        applied_out = std::clamp(volume, 1, cap);
        CJsonUniquePtr body(cJSON_CreateObject());
        if (!body) {
            return false;
        }
        cJSON_AddStringToObject(body.get(), "did", GetDid().c_str());
        cJSON_AddNumberToObject(body.get(), "volume", applied_out);
        CJsonStringUniquePtr body_str(cJSON_PrintUnformatted(body.get()));
        std::string resp;
        int status = 0;
        return HttpRequest("POST", GetBaseUrl() + "/setvolume",
                           body_str ? body_str.get() : "{}", resp, status, timeout_ms);
    }

    static std::string GetHubBaseUrl() {
        std::string url = GetBaseUrl();
        size_t scheme_end = url.find("://");
        size_t host_start = (scheme_end == std::string::npos) ? 0 : (scheme_end + 3);
        size_t path_pos = url.find('/', host_start);
        std::string authority = (path_pos == std::string::npos)
                                    ? url.substr(host_start)
                                    : url.substr(host_start, path_pos - host_start);
        size_t colon = authority.rfind(':');
        std::string host = (colon == std::string::npos) ? authority : authority.substr(0, colon);
        if (host.empty()) {
            return std::string(kDefaultBaseUrl) + "/hub";
        }
        // Private LAN host keeps legacy :8091 direct neko-hub port; public cloud host routes via /hub on :8090.
        if (host.rfind("192.168.", 0) == 0 || host.rfind("10.", 0) == 0 || host == "127.0.0.1") {
            return "http://" + host + ":8091";
        }
        return url + "/hub";
    }

    bool FetchMorningBrief(std::string& out_brief, int timeout_ms = 4000) {
        out_brief.clear();
        std::string resp;
        int status = 0;
        if (!HttpRequest("GET", GetHubBaseUrl() + "/api/morning-brief?compact=1", "", resp, status, timeout_ms)) {
            return false;
        }
        CJsonUniquePtr parsed(cJSON_Parse(resp.c_str()));
        if (!parsed || !cJSON_IsObject(parsed.get())) {
            return false;
        }
        if (auto* brief = cJSON_GetObjectItemCaseSensitive(parsed.get(), "brief");
            cJSON_IsString(brief) && brief->valuestring != nullptr) {
            out_brief = brief->valuestring;
            return !out_brief.empty();
        }
        return false;
    }

    bool TriggerAlarmWakeup(int delay_sec = 12, int timeout_ms = 4000) {
        CJsonUniquePtr body(cJSON_CreateObject());
        if (!body) {
            return false;
        }
        cJSON_AddNumberToObject(body.get(), "delay_sec", std::clamp(delay_sec, 0, 60));
        CJsonStringUniquePtr body_str(cJSON_PrintUnformatted(body.get()));
        std::string resp;
        int status = 0;
        return HttpRequest("POST", GetHubBaseUrl() + "/api/alarm/wakeup",
                           body_str ? body_str.get() : "{}", resp, status, timeout_ms);
    }

    bool ReportEsp32WebUrl(const std::string& web_url, int timeout_ms = 4000) {
        if (web_url.empty()) return false;
        CJsonUniquePtr body(cJSON_CreateObject());
        if (!body) return false;
        cJSON_AddStringToObject(body.get(), "esp32_web_url", web_url.c_str());
        CJsonStringUniquePtr body_str(cJSON_PrintUnformatted(body.get()));
        std::string resp;
        int status = 0;
        return HttpRequest("POST", GetHubBaseUrl() + "/api/device/checkin",
                           body_str ? body_str.get() : "{}", resp, status, timeout_ms);
    }

    bool PostHubJson(const std::string& path, const std::string& json_body,
                     std::string& resp_out, int timeout_ms = 4000) {
        int status = 0;
        return HttpRequest("POST", GetHubBaseUrl() + path, json_body, resp_out, status, timeout_ms);
    }

    bool StopPlayback(int timeout_ms = 3000) {
        CJsonUniquePtr body(cJSON_CreateObject());
        if (!body) {
            return false;
        }
        cJSON_AddStringToObject(body.get(), "did", GetDid().c_str());
        CJsonStringUniquePtr body_str(cJSON_PrintUnformatted(body.get()));
        std::string resp;
        int status = 0;
        return HttpRequest("POST", GetBaseUrl() + "/device/stop",
                           body_str ? body_str.get() : "{}", resp, status, timeout_ms);
    }

    bool FetchStatus(XiaoAiMusicStatus& out, int timeout_ms = 3500) {
        out = XiaoAiMusicStatus{};
        const std::string base_url = GetBaseUrl();
        const std::string did = GetDid();
        std::string resp;
        int status = 0;
        if (!HttpRequest("GET", base_url + "/playingmusic?did=" + did, "", resp, status, timeout_ms)) {
            return false;
        }
        CJsonUniquePtr parsed(cJSON_Parse(resp.c_str()));
        if (!parsed || !cJSON_IsObject(parsed.get())) {
            return false;
        }
        auto* ret = cJSON_GetObjectItemCaseSensitive(parsed.get(), "ret");
        if (!cJSON_IsString(ret) || ret->valuestring == nullptr || std::string(ret->valuestring) != "OK") {
            return false;
        }
        out.online = true;
        if (auto* item = cJSON_GetObjectItemCaseSensitive(parsed.get(), "is_playing")) {
            out.is_playing = cJSON_IsTrue(item);
        }
        if (auto* item = cJSON_GetObjectItemCaseSensitive(parsed.get(), "cur_music");
            cJSON_IsString(item) && item->valuestring != nullptr) {
            out.cur_music = item->valuestring;
        }
        if (auto* item = cJSON_GetObjectItemCaseSensitive(parsed.get(), "cur_playlist");
            cJSON_IsString(item) && item->valuestring != nullptr) {
            out.cur_playlist = item->valuestring;
        }
        if (auto* item = cJSON_GetObjectItemCaseSensitive(parsed.get(), "offset"); cJSON_IsNumber(item)) {
            out.offset = std::max(0, static_cast<int>(item->valuedouble));
        }
        if (auto* item = cJSON_GetObjectItemCaseSensitive(parsed.get(), "duration"); cJSON_IsNumber(item)) {
            out.duration = std::max(0, static_cast<int>(item->valuedouble));
        }
        return true;
    }

    std::string Execute(const std::string& action, const std::string& query, int volume,
                        std::string& toast_out) {
        toast_out.clear();

        if (action == "set_server") {
            std::string normalized = NormalizeBaseUrl(query);
            if (normalized.empty()) {
                return MakeErrorJson("invalid server address; example: 192.168.1.3 or http://192.168.1.3:8090");
            }
            Settings settings("xiaoai", true);
            settings.SetString("base_url", normalized);
            toast_out = "小爱服务: " + normalized;
            return MakeOkJson("set_server", normalized, GetDid());
        }

        const std::string base_url = GetBaseUrl();
        const std::string did = GetDid();

        if (action == "play") {
            std::string cmd = query.empty() ? "播放歌曲" : ("播放歌曲 " + query);
            std::string resp;
            if (!SendCmd(base_url, did, cmd, resp)) {
                return resp;
            }
            toast_out = query.empty() ? "小爱继续播放" : ("小爱点歌: " + query);
            return BuildCmdResultJson("play", query, resp);
        }

        if (action == "play_playlist") {
            if (query.empty()) {
                return MakeErrorJson("query (playlist name) is required for play_playlist");
            }
            std::string resp;
            if (!SendCmd(base_url, did, "播放列表 " + query, resp)) {
                return resp;
            }
            toast_out = "小爱歌单: " + query;
            return BuildCmdResultJson("play_playlist", query, resp);
        }

        if (action == "next") {
            std::string resp;
            if (!SendCmd(base_url, did, "下一首", resp)) {
                return resp;
            }
            toast_out = "小爱: 下一首";
            return BuildCmdResultJson("next", "", resp);
        }

        if (action == "prev") {
            std::string resp;
            if (!SendCmd(base_url, did, "上一首", resp)) {
                return resp;
            }
            toast_out = "小爱: 上一首";
            return BuildCmdResultJson("prev", "", resp);
        }

        if (action == "pause" || action == "stop") {
            CJsonUniquePtr body(cJSON_CreateObject());
            if (!body) {
                return MakeErrorJson("oom");
            }
            cJSON_AddStringToObject(body.get(), "did", did.c_str());
            CJsonStringUniquePtr body_str(cJSON_PrintUnformatted(body.get()));
            std::string resp;
            int status = 0;
            if (!HttpRequest("POST", base_url + "/device/stop", body_str ? body_str.get() : "{}", resp, status)) {
                return resp;
            }
            toast_out = "小爱: 已停止播放";
            return BuildCmdResultJson("stop", "", resp);
        }

        if (action == "resume") {
            std::string resp;
            if (!SendCmd(base_url, did, "播放歌曲", resp)) {
                return resp;
            }
            toast_out = "小爱: 继续播放";
            return BuildCmdResultJson("resume", "", resp);
        }

        if (action == "mode") {
            std::string mapped = MapPlayMode(query);
            if (mapped.empty()) {
                return MakeErrorJson("mode query must be 单曲循环, 全部循环, 随机播放, or 顺序播放");
            }
            std::string resp;
            if (!SendCmd(base_url, did, mapped, resp)) {
                return resp;
            }
            toast_out = "小爱模式: " + mapped;
            return BuildCmdResultJson("mode", mapped, resp);
        }

        if (action == "volume") {
            if (volume < 1 || volume > 100) {
                return MakeErrorJson("volume must be between 1 and 100");
            }
            int cap = GetMaxSafeVolume();
            int safe_vol = std::min(volume, cap);
            CJsonUniquePtr body(cJSON_CreateObject());
            if (!body) {
                return MakeErrorJson("oom");
            }
            cJSON_AddStringToObject(body.get(), "did", did.c_str());
            cJSON_AddNumberToObject(body.get(), "volume", safe_vol);
            CJsonStringUniquePtr body_str(cJSON_PrintUnformatted(body.get()));
            std::string resp;
            int status = 0;
            if (!HttpRequest("POST", base_url + "/setvolume", body_str ? body_str.get() : "{}", resp, status)) {
                return resp;
            }
            toast_out = "小爱音量: " + std::to_string(safe_vol);
            CJsonUniquePtr out(cJSON_CreateObject());
            if (!out) {
                return "{}";
            }
            cJSON_AddBoolToObject(out.get(), "ok", true);
            cJSON_AddStringToObject(out.get(), "action", "volume");
            cJSON_AddNumberToObject(out.get(), "volume", safe_vol);
            cJSON_AddNumberToObject(out.get(), "max_safe_volume", cap);
            CJsonStringUniquePtr json(cJSON_PrintUnformatted(out.get()));
            return json ? std::string(json.get()) : "{}";
        }

        if (action == "status") {
            std::string resp;
            int status = 0;
            if (!HttpRequest("GET", base_url + "/playingmusic?did=" + did, "", resp, status)) {
                return resp;
            }
            CJsonUniquePtr parsed(cJSON_Parse(resp.c_str()));
            if (!parsed || !cJSON_IsObject(parsed.get())) {
                return MakeErrorJson("invalid status json from xiaomusic");
            }
            CJsonUniquePtr out(cJSON_CreateObject());
            if (!out) {
                return "{}";
            }
            cJSON_AddBoolToObject(out.get(), "ok", true);
            if (auto* item = cJSON_GetObjectItemCaseSensitive(parsed.get(), "is_playing")) {
                cJSON_AddBoolToObject(out.get(), "is_playing", cJSON_IsTrue(item));
            }
            if (auto* item = cJSON_GetObjectItemCaseSensitive(parsed.get(), "cur_music");
                cJSON_IsString(item) && item->valuestring != nullptr) {
                cJSON_AddStringToObject(out.get(), "cur_music", item->valuestring);
            }
            if (auto* item = cJSON_GetObjectItemCaseSensitive(parsed.get(), "cur_playlist");
                cJSON_IsString(item) && item->valuestring != nullptr) {
                cJSON_AddStringToObject(out.get(), "cur_playlist", item->valuestring);
            }
            if (auto* item = cJSON_GetObjectItemCaseSensitive(parsed.get(), "offset");
                cJSON_IsNumber(item)) {
                cJSON_AddNumberToObject(out.get(), "offset", item->valuedouble);
            }
            if (auto* item = cJSON_GetObjectItemCaseSensitive(parsed.get(), "duration");
                cJSON_IsNumber(item)) {
                cJSON_AddNumberToObject(out.get(), "duration", item->valuedouble);
            }
            CJsonStringUniquePtr json(cJSON_PrintUnformatted(out.get()));
            return json ? std::string(json.get()) : "{}";
        }

        if (action == "list_playlists") {
            std::string resp;
            int status = 0;
            if (!HttpRequest("GET", base_url + "/musiclist", "", resp, status)) {
                return resp;
            }
            CJsonUniquePtr parsed(cJSON_Parse(resp.c_str()));
            if (!parsed || !cJSON_IsObject(parsed.get())) {
                return MakeErrorJson("invalid musiclist json from xiaomusic");
            }
            CJsonUniquePtr out(cJSON_CreateObject());
            cJSON* arr = cJSON_CreateArray();
            if (!out || !arr) {
                return MakeErrorJson("oom");
            }
            cJSON_AddBoolToObject(out.get(), "ok", true);
            cJSON_AddItemToObject(out.get(), "playlists", arr);

            int count = 0;
            cJSON* child = nullptr;
            cJSON_ArrayForEach(child, parsed.get()) {
                if (count >= 15) {
                    break;
                }
                if (child->string == nullptr || !cJSON_IsArray(child)) {
                    continue;
                }
                cJSON* entry = cJSON_CreateObject();
                if (!entry) {
                    continue;
                }
                cJSON_AddStringToObject(entry, "name", child->string);
                cJSON_AddNumberToObject(entry, "count", cJSON_GetArraySize(child));
                cJSON_AddItemToArray(arr, entry);
                ++count;
            }
            CJsonStringUniquePtr json(cJSON_PrintUnformatted(out.get()));
            return json ? std::string(json.get()) : "{}";
        }

        return MakeErrorJson(
            "unknown action; must be play, play_playlist, next, prev, stop, resume, mode, volume, status, list_playlists, or set_server");
    }

private:
    static constexpr const char* kTag = "XiaoAiMusic";

    static std::string GetBaseUrl() {
        Settings settings("xiaoai", false);
        std::string url = settings.GetString("base_url", kDefaultBaseUrl);
        if (url.empty() || url == "http://192.168.1.3:8090" || url == "http://192.168.1.4:8090") {
            return std::string(kDefaultBaseUrl);
        }
        return url;
    }

    static std::string GetApiToken() {
        Settings settings("xiaoai", false);
        std::string tok = settings.GetString("api_token", kDefaultApiToken);
        return tok.empty() ? std::string(kDefaultApiToken) : tok;
    }

    static std::string GetDid() {
        Settings settings("xiaoai", false);
        std::string did = settings.GetString("did", kDefaultDid);
        return did.empty() ? std::string(kDefaultDid) : did;
    }

    static std::string Trim(const std::string& s) {
        size_t first = s.find_first_not_of(" \t\r\n");
        if (first == std::string::npos) {
            return "";
        }
        size_t last = s.find_last_not_of(" \t\r\n");
        return s.substr(first, last - first + 1);
    }

    static std::string NormalizeBaseUrl(const std::string& raw) {
        std::string s = Trim(raw);
        if (s.empty()) {
            return "";
        }
        for (char c : s) {
            if (static_cast<unsigned char>(c) <= ' ') {
                return "";
            }
        }
        if (s.rfind("http://", 0) != 0 && s.rfind("https://", 0) != 0) {
            s = "http://" + s;
        }
        while (s.size() > 8 && s.back() == '/') {
            s.pop_back();
        }
        size_t scheme_end = s.find("://");
        std::string host_part = (scheme_end == std::string::npos) ? s : s.substr(scheme_end + 3);
        if (host_part.empty() || host_part.find('/') != std::string::npos) {
            return "";
        }
        if (host_part.find(':') == std::string::npos) {
            s += ":8090";
        }
        return s;
    }

    static std::string MapPlayMode(const std::string& raw) {
        std::string s = Trim(raw);
        if (s == "单曲循环" || s == "全部循环" || s == "随机播放" || s == "顺序播放") {
            return s;
        }
        std::string lower = s;
        std::transform(lower.begin(), lower.end(), lower.begin(),
                       [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
        if (lower == "single" || lower == "repeat_one") return "单曲循环";
        if (lower == "all" || lower == "loop" || lower == "repeat_all") return "全部循环";
        if (lower == "random" || lower == "shuffle") return "随机播放";
        if (lower == "sequence" || lower == "order") return "顺序播放";
        return "";
    }

    static std::string MakeErrorJson(const std::string& err) {
        CJsonUniquePtr obj(cJSON_CreateObject());
        if (!obj) {
            return "{\"ok\":false}";
        }
        cJSON_AddBoolToObject(obj.get(), "ok", false);
        cJSON_AddStringToObject(obj.get(), "error", err.c_str());
        CJsonStringUniquePtr json(cJSON_PrintUnformatted(obj.get()));
        return json ? std::string(json.get()) : "{\"ok\":false}";
    }

    static std::string MakeOkJson(const std::string& action, const std::string& base_url,
                                  const std::string& did) {
        CJsonUniquePtr obj(cJSON_CreateObject());
        if (!obj) {
            return "{\"ok\":true}";
        }
        cJSON_AddBoolToObject(obj.get(), "ok", true);
        cJSON_AddStringToObject(obj.get(), "action", action.c_str());
        cJSON_AddStringToObject(obj.get(), "base_url", base_url.c_str());
        cJSON_AddStringToObject(obj.get(), "did", did.c_str());
        CJsonStringUniquePtr json(cJSON_PrintUnformatted(obj.get()));
        return json ? std::string(json.get()) : "{\"ok\":true}";
    }

    static std::string BuildCmdResultJson(const std::string& action, const std::string& query,
                                          const std::string& server_resp) {
        CJsonUniquePtr out(cJSON_CreateObject());
        if (!out) {
            return "{\"ok\":true}";
        }
        cJSON_AddBoolToObject(out.get(), "ok", true);
        cJSON_AddStringToObject(out.get(), "action", action.c_str());
        if (!query.empty()) {
            cJSON_AddStringToObject(out.get(), "query", query.c_str());
        }
        CJsonUniquePtr parsed(cJSON_Parse(server_resp.c_str()));
        if (parsed && cJSON_IsObject(parsed.get())) {
            if (auto* ret = cJSON_GetObjectItemCaseSensitive(parsed.get(), "ret");
                cJSON_IsString(ret) && ret->valuestring != nullptr) {
                cJSON_AddStringToObject(out.get(), "server_ret", ret->valuestring);
            }
        }
        CJsonStringUniquePtr json(cJSON_PrintUnformatted(out.get()));
        return json ? std::string(json.get()) : "{\"ok\":true}";
    }

    bool SendCmd(const std::string& base_url, const std::string& did, const std::string& cmd,
                 std::string& resp_out) {
        CJsonUniquePtr body(cJSON_CreateObject());
        if (!body) {
            resp_out = MakeErrorJson("oom");
            return false;
        }
        cJSON_AddStringToObject(body.get(), "did", did.c_str());
        cJSON_AddStringToObject(body.get(), "cmd", cmd.c_str());
        CJsonStringUniquePtr body_str(cJSON_PrintUnformatted(body.get()));
        int status = 0;
        return HttpRequest("POST", base_url + "/cmd", body_str ? body_str.get() : "{}", resp_out, status);
    }

    bool HttpRequest(const std::string& method, const std::string& url, std::string body,
                     std::string& resp_out, int& status_out, int timeout_ms = 6000) {
        auto network = Board::GetInstance().GetNetwork();
        if (network == nullptr) {
            resp_out = MakeErrorJson("network not initialized");
            return false;
        }
        auto http = network->CreateHttp(0);
        if (!http) {
            resp_out = MakeErrorJson("failed to create http client");
            return false;
        }
        http->SetTimeout(timeout_ms);
        std::string api_token = GetApiToken();
        if (!api_token.empty()) {
            http->SetHeader("X-Neko-Token", api_token);
        }
        if (method == "POST") {
            http->SetHeader("Content-Type", "application/json");
            http->SetContent(std::move(body));
        }

        auto opened = http->Open(method, url);
        if (!opened) {
            ESP_LOGW(kTag, "HTTP Open failed (%s): %s", url.c_str(), opened.error().ToString().c_str());
            http->Close();
            resp_out = MakeErrorJson("xiaomusic server unreachable (" + opened.error().ToString() + ")");
            return false;
        }

        auto code = http->GetStatusCode();
        if (!code) {
            ESP_LOGW(kTag, "HTTP status failed (%s): %s", url.c_str(), code.error().ToString().c_str());
            http->Close();
            resp_out = MakeErrorJson("xiaomusic response failed (" + code.error().ToString() + ")");
            return false;
        }
        status_out = *code;
        resp_out = http->ReadAll();
        http->Close();

        if (status_out < 200 || status_out >= 300) {
            ESP_LOGW(kTag, "HTTP %d from %s", status_out, url.c_str());
            resp_out = MakeErrorJson("xiaomusic HTTP status " + std::to_string(status_out));
            return false;
        }
        return true;
    }
};
