#pragma once

#include "cjson_utils.h"
#include "settings.h"

#include <cJSON.h>

#include <algorithm>
#include <cstdio>
#include <ctime>
#include <string>
#include <vector>

inline std::string Utf8Truncate(const std::string& s, size_t max_bytes) {
    if (s.size() <= max_bytes) {
        return s;
    }
    size_t end = max_bytes;
    while (end > 0 && (static_cast<unsigned char>(s[end]) & 0xC0) == 0x80) {
        --end;
    }
    return s.substr(0, end);
}

inline std::string SanitizeAlarmPromptLabel(const std::string& s, size_t max_bytes = 24) {
    std::string cleaned;
    cleaned.reserve(s.size());
    for (unsigned char c : s) {
        if (c == '\r' || c == '\n' || c == '"' || c == '\\' || c < 0x20) {
            continue;
        }
        cleaned.push_back(static_cast<char>(c));
    }
    size_t first = cleaned.find_first_not_of(" \t");
    if (first == std::string::npos) {
        return "";
    }
    size_t last = cleaned.find_last_not_of(" \t");
    return Utf8Truncate(cleaned.substr(first, last - first + 1), max_bytes);
}

inline std::string BuildAlarmWakePrompt(const std::string& label) {
    std::string clean = SanitizeAlarmPromptLabel(label, 24);
    if (clean.empty() ||
        clean.find("起床") != std::string::npos ||
        clean.find("早起") != std::string::npos ||
        clean.find("醒") != std::string::npos) {
        return "闹钟响了快叫我起床";
    }
    return "闹钟到了提醒我" + clean;
}

struct DeskAlarm {
    int id = 0;
    bool is_countdown = false;
    int hour = 7;
    int minute = 30;
    bool repeat_daily = false;
    bool enabled = true;
    int64_t trigger_epoch = 0;
    int remaining_sec = 0;
    int last_fired_yday = -1;
    int last_fired_hm = -1;
    std::string label;
};

struct DeskMemo {
    int id = 0;
    std::string text;
};

struct NekoPetStats {
    int pats = 0;
    int feeds = 0;
    int affection = 0;
    int hunger = 80;
    int mood = 80;

    int Level() const {
        if (affection >= 300) return 5;
        if (affection >= 150) return 4;
        if (affection >= 60) return 3;
        if (affection >= 20) return 2;
        return 1;
    }

    const char* LevelTitle() const {
        switch (Level()) {
            case 5: return "羁绊满级";
            case 4: return "专属星瞳";
            case 3: return "粘人小猫";
            case 2: return "傲娇同桌";
            default: return "初见猫娘";
        }
    }
};

class NekoDeskState {
public:
    static constexpr size_t kMaxAlarms = 4;
    static constexpr size_t kMaxMemos = 3;
    static constexpr size_t kMaxKittens = 4;

    static bool IsValidKittenColor(const std::string& color) {
        return color == "sakura" || color == "mint" || color == "orange" ||
               color == "sky" || color == "cream" || color == "hetero";
    }

    void LoadFromNvs() {
        saved_kittens_.clear();
        {
            Settings neko_settings("neko", false);
            pet_.pats = std::max<int>(0, neko_settings.GetInt("pats", 0));
            pet_.feeds = std::max<int>(0, neko_settings.GetInt("feeds", 0));
            int aff = neko_settings.GetInt("affection", -1);
            if (aff < 0) {
                aff = pet_.pats * 2;
            }
            pet_.affection = aff;
            pet_.hunger = std::clamp<int>(neko_settings.GetInt("hunger", 80), 0, 100);
            pet_.mood = std::clamp<int>(neko_settings.GetInt("mood", 80), 0, 100);

            std::string raw_kittens = neko_settings.GetString("kittens");
            size_t pos = 0;
            while (pos < raw_kittens.size() && saved_kittens_.size() < kMaxKittens) {
                size_t comma = raw_kittens.find(',', pos);
                std::string tok = (comma == std::string::npos)
                                      ? raw_kittens.substr(pos)
                                      : raw_kittens.substr(pos, comma - pos);
                if (IsValidKittenColor(tok)) {
                    saved_kittens_.push_back(std::move(tok));
                }
                if (comma == std::string::npos) break;
                pos = comma + 1;
            }
        }

        LoadMemosFromNvs();
        LoadAlarmsFromNvs();
    }

    void SaveKittensToNvs(const std::vector<std::string>& colors) {
        saved_kittens_.clear();
        std::string joined;
        for (const auto& c : colors) {
            if (!IsValidKittenColor(c)) continue;
            if (saved_kittens_.size() >= kMaxKittens) break;
            if (!joined.empty()) joined += ",";
            joined += c;
            saved_kittens_.push_back(c);
        }
        Settings neko_settings("neko", true);
        neko_settings.SetString("kittens", joined);
    }

    const std::vector<std::string>& saved_kittens() const { return saved_kittens_; }

    void SavePetToNvs() const {
        Settings neko_settings("neko", true);
        neko_settings.SetInt("pats", pet_.pats);
        neko_settings.SetInt("feeds", pet_.feeds);
        neko_settings.SetInt("affection", pet_.affection);
        neko_settings.SetInt("hunger", pet_.hunger);
        neko_settings.SetInt("mood", pet_.mood);
    }

    void SaveMemosToNvs() const {
        CJsonUniquePtr arr(cJSON_CreateArray());
        if (!arr) return;
        for (const auto& m : memos_) {
            cJSON* obj = cJSON_CreateObject();
            if (!obj) continue;
            cJSON_AddNumberToObject(obj, "id", m.id);
            cJSON_AddStringToObject(obj, "text", m.text.c_str());
            cJSON_AddItemToArray(arr.get(), obj);
        }
        CJsonStringUniquePtr json(cJSON_PrintUnformatted(arr.get()));
        if (json) {
            Settings memo_settings("memos", true);
            memo_settings.SetString("data", json.get());
        }
    }

    void SaveAlarmsToNvs() const {
        CJsonUniquePtr arr(cJSON_CreateArray());
        if (!arr) return;
        for (const auto& a : alarms_) {
            cJSON* obj = cJSON_CreateObject();
            if (!obj) continue;
            cJSON_AddNumberToObject(obj, "id", a.id);
            cJSON_AddBoolToObject(obj, "cd", a.is_countdown);
            cJSON_AddNumberToObject(obj, "h", a.hour);
            cJSON_AddNumberToObject(obj, "m", a.minute);
            cJSON_AddBoolToObject(obj, "rep", a.repeat_daily);
            cJSON_AddBoolToObject(obj, "en", a.enabled);
            cJSON_AddNumberToObject(obj, "ep", static_cast<double>(a.trigger_epoch));
            cJSON_AddNumberToObject(obj, "rem", a.remaining_sec);
            cJSON_AddNumberToObject(obj, "fy", a.last_fired_yday);
            cJSON_AddNumberToObject(obj, "fhm", a.last_fired_hm);
            cJSON_AddStringToObject(obj, "lbl", a.label.c_str());
            cJSON_AddItemToArray(arr.get(), obj);
        }
        CJsonStringUniquePtr json(cJSON_PrintUnformatted(arr.get()));
        if (json) {
            Settings alarm_settings("alarms", true);
            alarm_settings.SetString("data", json.get());
        }
    }

    int AddWallAlarm(int hour, int minute, const std::string& label, bool repeat_daily) {
        hour = std::clamp(hour, 0, 23);
        minute = std::clamp(minute, 0, 59);
        EvictAlarmIfFull();

        DeskAlarm alarm;
        alarm.id = next_alarm_id_++;
        alarm.is_countdown = false;
        alarm.hour = hour;
        alarm.minute = minute;
        alarm.repeat_daily = repeat_daily;
        alarm.enabled = true;
        alarm.label = SanitizeAlarmPromptLabel(label, 30);
        if (alarm.label.empty()) {
            alarm.label = "起床";
        }
        alarms_.push_back(alarm);
        return alarm.id;
    }

    int AddCountdownAlarm(int seconds, const std::string& label) {
        seconds = std::clamp(seconds, 5, 86400);
        EvictAlarmIfFull();

        DeskAlarm alarm;
        alarm.id = next_alarm_id_++;
        alarm.is_countdown = true;
        alarm.enabled = true;
        alarm.remaining_sec = seconds;
        if (IsLocalTimeSynced()) {
            alarm.trigger_epoch = static_cast<int64_t>(time(nullptr)) + seconds;
        }
        alarm.label = SanitizeAlarmPromptLabel(label, 30);
        if (alarm.label.empty()) {
            alarm.label = "提醒";
        }
        alarms_.push_back(alarm);
        return alarm.id;
    }

    bool DeleteAlarm(int id) {
        auto it = std::find_if(alarms_.begin(), alarms_.end(),
                               [id](const DeskAlarm& a) { return a.id == id; });
        if (it == alarms_.end()) {
            return false;
        }
        alarms_.erase(it);
        return true;
    }

    void ClearAlarms() {
        alarms_.clear();
    }

    void TickAlarms1Hz(std::vector<DeskAlarm>& fired_out, bool& nvs_dirty_out) {
        fired_out.clear();
        nvs_dirty_out = false;

        time_t now = time(nullptr);
        struct tm tm_now {};
        localtime_r(&now, &tm_now);
        const bool synced = (tm_now.tm_year >= 2025 - 1900);

        for (auto it = alarms_.begin(); it != alarms_.end();) {
            if (it->is_countdown) {
                if (it->trigger_epoch == 0 && synced && it->remaining_sec > 0) {
                    it->trigger_epoch = static_cast<int64_t>(now) + it->remaining_sec;
                    nvs_dirty_out = true;
                }
                if (it->remaining_sec > 0) {
                    it->remaining_sec--;
                }
                if (it->remaining_sec <= 0) {
                    fired_out.push_back(*it);
                    it = alarms_.erase(it);
                    nvs_dirty_out = true;
                    continue;
                }
            } else if (synced && it->enabled) {
                const int hm = it->hour * 60 + it->minute;
                if (tm_now.tm_hour == it->hour && tm_now.tm_min == it->minute &&
                    tm_now.tm_sec <= 5 &&
                    (it->last_fired_yday != tm_now.tm_yday || it->last_fired_hm != hm)) {
                    it->last_fired_yday = tm_now.tm_yday;
                    it->last_fired_hm = hm;
                    fired_out.push_back(*it);
                    if (!it->repeat_daily) {
                        it = alarms_.erase(it);
                        nvs_dirty_out = true;
                        continue;
                    }
                    nvs_dirty_out = true;
                }
            }
            ++it;
        }
    }

    std::string GetAlarmsJson() const {
        CJsonUniquePtr root(cJSON_CreateObject());
        if (!root) return "{}";

        time_t now = time(nullptr);
        struct tm tm_now {};
        localtime_r(&now, &tm_now);
        const bool synced = (tm_now.tm_year >= 2025 - 1900);
        if (synced) {
            char tbuf[16];
            snprintf(tbuf, sizeof(tbuf), "%02d:%02d:%02d",
                     tm_now.tm_hour, tm_now.tm_min, tm_now.tm_sec);
            cJSON_AddStringToObject(root.get(), "current_time", tbuf);
        } else {
            cJSON_AddStringToObject(root.get(), "current_time", "unsynced");
        }
        cJSON_AddBoolToObject(root.get(), "time_synced", synced);
        cJSON_AddNumberToObject(root.get(), "count", static_cast<double>(alarms_.size()));

        cJSON* arr = cJSON_AddArrayToObject(root.get(), "alarms");
        if (arr) {
            for (const auto& a : alarms_) {
                cJSON* obj = cJSON_CreateObject();
                if (!obj) continue;
                cJSON_AddNumberToObject(obj, "id", a.id);
                cJSON_AddStringToObject(obj, "type", a.is_countdown ? "countdown" : "wall_clock");
                cJSON_AddStringToObject(obj, "label", a.label.c_str());
                if (a.is_countdown) {
                    cJSON_AddNumberToObject(obj, "remaining_seconds", a.remaining_sec);
                } else {
                    char hm[8];
                    snprintf(hm, sizeof(hm), "%02d:%02d", a.hour, a.minute);
                    cJSON_AddStringToObject(obj, "time", hm);
                    cJSON_AddBoolToObject(obj, "repeat_daily", a.repeat_daily);
                }
                cJSON_AddBoolToObject(obj, "enabled", a.enabled);
                cJSON_AddItemToArray(arr, obj);
            }
        }
        CJsonStringUniquePtr json(cJSON_PrintUnformatted(root.get()));
        return json ? std::string(json.get()) : "{}";
    }

    std::string GetNextAlarmSummary() const {
        if (alarms_.empty()) {
            return "";
        }
        const DeskAlarm* best_cd = nullptr;
        const DeskAlarm* first_wall = nullptr;
        for (const auto& a : alarms_) {
            if (!a.enabled) continue;
            if (a.is_countdown) {
                if (best_cd == nullptr || a.remaining_sec < best_cd->remaining_sec) {
                    best_cd = &a;
                }
            } else if (first_wall == nullptr) {
                first_wall = &a;
            }
        }
        char buf[64];
        if (best_cd != nullptr) {
            int rem = best_cd->remaining_sec;
            if (rem >= 3600) {
                snprintf(buf, sizeof(buf), "提醒 %dh%02dm %s",
                         rem / 3600, (rem % 3600) / 60,
                         Utf8Truncate(best_cd->label, 12).c_str());
            } else {
                snprintf(buf, sizeof(buf), "提醒 %02d:%02d %s",
                         rem / 60, rem % 60,
                         Utf8Truncate(best_cd->label, 12).c_str());
            }
            return std::string(buf);
        }
        if (first_wall != nullptr) {
            snprintf(buf, sizeof(buf), "闹钟 %02d:%02d %s",
                     first_wall->hour, first_wall->minute,
                     Utf8Truncate(first_wall->label, 12).c_str());
            return std::string(buf);
        }
        return "";
    }

    int AddMemo(const std::string& text) {
        std::string clean = Utf8Truncate(SanitizeAlarmPromptLabel(text, 60), 60);
        if (clean.empty()) {
            return 0;
        }
        if (memos_.size() >= kMaxMemos) {
            memos_.erase(memos_.begin());
        }
        DeskMemo memo;
        memo.id = next_memo_id_++;
        memo.text = std::move(clean);
        memos_.push_back(memo);
        return memo.id;
    }

    bool DeleteMemo(int id) {
        auto it = std::find_if(memos_.begin(), memos_.end(),
                               [id](const DeskMemo& m) { return m.id == id; });
        if (it == memos_.end()) {
            return false;
        }
        memos_.erase(it);
        return true;
    }

    void ClearMemos() {
        memos_.clear();
    }

    std::vector<DeskMemo> GetMemosCopy() const {
        return memos_;
    }

    std::string GetMemosJson() const {
        CJsonUniquePtr root(cJSON_CreateObject());
        if (!root) return "{}";
        cJSON_AddNumberToObject(root.get(), "count", static_cast<double>(memos_.size()));
        cJSON* arr = cJSON_AddArrayToObject(root.get(), "memos");
        if (arr) {
            for (const auto& m : memos_) {
                cJSON* obj = cJSON_CreateObject();
                if (!obj) continue;
                cJSON_AddNumberToObject(obj, "id", m.id);
                cJSON_AddStringToObject(obj, "text", m.text.c_str());
                cJSON_AddItemToArray(arr, obj);
            }
        }
        CJsonStringUniquePtr json(cJSON_PrintUnformatted(root.get()));
        return json ? std::string(json.get()) : "{}";
    }

    NekoPetStats OnPat(bool& leveled_up_out) {
        int prev_level = pet_.Level();
        pet_.pats++;
        pet_.affection += 3;
        pet_.mood = std::min(100, pet_.mood + 8);
        leveled_up_out = (pet_.Level() > prev_level);
        return pet_;
    }

    NekoPetStats OnFeed(bool& leveled_up_out) {
        int prev_level = pet_.Level();
        pet_.feeds++;
        pet_.affection += 5;
        pet_.hunger = std::min(100, pet_.hunger + 25);
        pet_.mood = std::min(100, pet_.mood + 12);
        leveled_up_out = (pet_.Level() > prev_level);
        return pet_;
    }

    void TickPetDecay1Hz(bool& nvs_dirty_out) {
        nvs_dirty_out = false;
        pet_decay_ticks_++;
        if (pet_decay_ticks_ < 1200) {
            return;
        }
        pet_decay_ticks_ = 0;
        if (pet_.hunger > 10) {
            pet_.hunger--;
            nvs_dirty_out = true;
        }
        if (pet_.hunger < 30 && pet_.mood > 20) {
            pet_.mood--;
            nvs_dirty_out = true;
        }
    }

    const NekoPetStats& pet() const { return pet_; }

    std::string GetPetStatusJson(const std::string& extra_event = "") const {
        CJsonUniquePtr root(cJSON_CreateObject());
        if (!root) return "{}";
        cJSON_AddNumberToObject(root.get(), "pats", pet_.pats);
        cJSON_AddNumberToObject(root.get(), "feeds", pet_.feeds);
        cJSON_AddNumberToObject(root.get(), "affection", pet_.affection);
        cJSON_AddNumberToObject(root.get(), "level", pet_.Level());
        cJSON_AddStringToObject(root.get(), "title", pet_.LevelTitle());
        cJSON_AddNumberToObject(root.get(), "hunger", pet_.hunger);
        cJSON_AddNumberToObject(root.get(), "mood", pet_.mood);
        if (!extra_event.empty()) {
            cJSON_AddStringToObject(root.get(), "event", extra_event.c_str());
        }
        CJsonStringUniquePtr json(cJSON_PrintUnformatted(root.get()));
        return json ? std::string(json.get()) : "{}";
    }

private:
    NekoPetStats pet_;
    std::vector<std::string> saved_kittens_;
    std::vector<DeskAlarm> alarms_;
    std::vector<DeskMemo> memos_;
    int next_alarm_id_ = 1;
    int next_memo_id_ = 1;
    int pet_decay_ticks_ = 0;

    static bool IsLocalTimeSynced() {
        time_t now = time(nullptr);
        struct tm tm_now {};
        localtime_r(&now, &tm_now);
        return tm_now.tm_year >= 2025 - 1900;
    }

    void EvictAlarmIfFull() {
        while (alarms_.size() >= kMaxAlarms) {
            auto disabled = std::find_if(alarms_.begin(), alarms_.end(),
                                         [](const DeskAlarm& a) { return !a.enabled; });
            if (disabled != alarms_.end()) {
                alarms_.erase(disabled);
            } else {
                alarms_.erase(alarms_.begin());
            }
        }
    }

    void LoadMemosFromNvs() {
        memos_.clear();
        next_memo_id_ = 1;
        Settings memo_settings("memos", false);
        std::string raw = memo_settings.GetString("data");
        if (raw.empty()) {
            return;
        }
        CJsonUniquePtr arr(cJSON_Parse(raw.c_str()));
        if (!arr || !cJSON_IsArray(arr.get())) {
            return;
        }
        cJSON* item = nullptr;
        cJSON_ArrayForEach(item, arr.get()) {
            if (memos_.size() >= kMaxMemos) break;
            auto id = cJSON_GetObjectItemCaseSensitive(item, "id");
            auto text = cJSON_GetObjectItemCaseSensitive(item, "text");
            if (!cJSON_IsNumber(id) || !cJSON_IsString(text)) continue;
            DeskMemo m;
            m.id = id->valueint > 0 ? id->valueint : next_memo_id_;
            m.text = Utf8Truncate(text->valuestring, 60);
            if (m.id >= next_memo_id_) {
                next_memo_id_ = m.id + 1;
            }
            if (!m.text.empty()) {
                memos_.push_back(std::move(m));
            }
        }
    }

    void LoadAlarmsFromNvs() {
        alarms_.clear();
        next_alarm_id_ = 1;
        Settings alarm_settings("alarms", false);
        std::string raw = alarm_settings.GetString("data");
        if (raw.empty()) {
            return;
        }
        CJsonUniquePtr arr(cJSON_Parse(raw.c_str()));
        if (!arr || !cJSON_IsArray(arr.get())) {
            return;
        }
        const bool synced = IsLocalTimeSynced();
        const int64_t now_epoch = static_cast<int64_t>(time(nullptr));
        bool needs_resave = false;

        cJSON* item = nullptr;
        cJSON_ArrayForEach(item, arr.get()) {
            if (alarms_.size() >= kMaxAlarms) break;
            auto id = cJSON_GetObjectItemCaseSensitive(item, "id");
            auto cd = cJSON_GetObjectItemCaseSensitive(item, "cd");
            auto h = cJSON_GetObjectItemCaseSensitive(item, "h");
            auto m = cJSON_GetObjectItemCaseSensitive(item, "m");
            auto rep = cJSON_GetObjectItemCaseSensitive(item, "rep");
            auto en = cJSON_GetObjectItemCaseSensitive(item, "en");
            auto ep = cJSON_GetObjectItemCaseSensitive(item, "ep");
            auto rem = cJSON_GetObjectItemCaseSensitive(item, "rem");
            auto fy = cJSON_GetObjectItemCaseSensitive(item, "fy");
            auto fhm = cJSON_GetObjectItemCaseSensitive(item, "fhm");
            auto lbl = cJSON_GetObjectItemCaseSensitive(item, "lbl");

            DeskAlarm a;
            a.id = cJSON_IsNumber(id) && id->valueint > 0 ? id->valueint : next_alarm_id_;
            a.is_countdown = cJSON_IsBool(cd) && cJSON_IsTrue(cd);
            a.hour = cJSON_IsNumber(h) ? std::clamp(h->valueint, 0, 23) : 7;
            a.minute = cJSON_IsNumber(m) ? std::clamp(m->valueint, 0, 59) : 30;
            a.repeat_daily = cJSON_IsBool(rep) && cJSON_IsTrue(rep);
            a.enabled = !cJSON_IsBool(en) || cJSON_IsTrue(en);
            a.trigger_epoch = cJSON_IsNumber(ep) ? static_cast<int64_t>(ep->valuedouble) : 0;
            a.remaining_sec = cJSON_IsNumber(rem) ? std::max<int>(0, rem->valueint) : 0;
            a.last_fired_yday = cJSON_IsNumber(fy) ? fy->valueint : -1;
            a.last_fired_hm = cJSON_IsNumber(fhm) ? fhm->valueint : -1;
            a.label = cJSON_IsString(lbl) ? Utf8Truncate(lbl->valuestring, 30) : "";

            if (a.id >= next_alarm_id_) {
                next_alarm_id_ = a.id + 1;
            }
            if (a.is_countdown) {
                if (a.trigger_epoch > 0 && synced) {
                    int64_t diff = a.trigger_epoch - now_epoch;
                    if (diff <= 0) {
                        needs_resave = true;
                        continue;
                    }
                    a.remaining_sec = static_cast<int>(diff);
                } else if (a.remaining_sec <= 0) {
                    needs_resave = true;
                    continue;
                }
            }
            alarms_.push_back(std::move(a));
        }
        if (needs_resave) {
            SaveAlarmsToNvs();
        }
    }
};
