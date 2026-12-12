#pragma once

#include "application.h"
#include "assets.h"
#include "assets/lang_config.h"
#include "audio_codec.h"
#include "board.h"
#include "display/lcd_display.h"
#include "lvgl_theme.h"
#include "neko_desk_state.h"
#include "settings.h"
#include "xiaoai_music_client.h"

#include <esp_random.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

enum class DeskPage : int {
    kChat = 0,
    kClock = 1,
    kPomodoro = 2,
    kMemo = 3,
    kMusic = 4,
};

class NekoDeskDisplay : public SpiLcdDisplay {
public:
    NekoDeskDisplay(esp_lcd_panel_io_handle_t panel_io, esp_lcd_panel_handle_t panel,
                    int width, int height, int offset_x, int offset_y,
                    bool mirror_x, bool mirror_y, bool swap_xy)
        : SpiLcdDisplay(panel_io, panel, width, height, offset_x, offset_y,
                        mirror_x, mirror_y, swap_xy) {}

    ~NekoDeskDisplay() override {
        if (desk_timer_ != nullptr) {
            lv_timer_delete(desk_timer_);
            desk_timer_ = nullptr;
        }
        if (pet_motion_timer_ != nullptr) {
            lv_timer_delete(pet_motion_timer_);
            pet_motion_timer_ = nullptr;
        }
        for (auto& k : kittens_) {
            k.gif.reset();
            if (k.img != nullptr) {
                lv_obj_del(k.img);
                k.img = nullptr;
            }
            k.raw_img.reset();
        }
        kittens_.clear();
    }

    void SetupUI() override {
        SpiLcdDisplay::SetupUI();

        std::vector<std::string> saved_kittens;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            state_.LoadFromNvs();
            saved_kittens = state_.saved_kittens();
            pending_restore_kittens_ = saved_kittens;
            kittens_restored_ = saved_kittens.empty();
            next_auto_action_sec_ = kAutoActionIntervalSec;
        }

        DisplayLockGuard lock(this);
        lv_obj_t* screen = lv_screen_active();
        auto lvgl_theme = static_cast<LvglTheme*>(current_theme_);
        const lv_font_t* text_font = lvgl_theme && lvgl_theme->text_font()
                                         ? lvgl_theme->text_font()->font()
                                         : LV_FONT_DEFAULT;

        CreateKittenLayerLocked(screen);
        CreateClockPageLocked(screen, text_font);
        CreatePomodoroPageLocked(screen, text_font);
        CreateMemoPageLocked(screen, text_font);
        CreateMusicPageLocked(screen, text_font);
        ApplyPageVisibilityLocked();

        if (desk_timer_ == nullptr) {
            desk_timer_ = lv_timer_create(
                [](lv_timer_t* t) {
                    auto* self = static_cast<NekoDeskDisplay*>(lv_timer_get_user_data(t));
                    if (self != nullptr) {
                        self->Tick1Hz();
                    }
                },
                1000, this);
        }
        if (pet_motion_timer_ == nullptr) {
            pet_motion_timer_ = lv_timer_create(
                [](lv_timer_t* t) {
                    auto* self = static_cast<NekoDeskDisplay*>(lv_timer_get_user_data(t));
                    if (self != nullptr) {
                        self->TickMotionLocked();
                    }
                },
                80, this);
        }
    }

    bool SetEmotion(const char* emotion) override {
        if (emotion == nullptr) {
            return false;
        }
        int64_t now_ms = esp_timer_get_time() / 1000;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            if (last_emotion_ == emotion) {
                return true;
            }
            if (strcmp(emotion, "neutral") != 0 &&
                (now_ms - last_emotion_ms_) < kEmotionCooldownMs) {
                return true;
            }
            last_emotion_ = emotion;
            last_emotion_ms_ = now_ms;
        }
        return SpiLcdDisplay::SetEmotion(emotion);
    }

    bool SetEmotionImmediate(const char* emotion, bool force = false) {
        if (emotion == nullptr) {
            return false;
        }
        int64_t now_ms = esp_timer_get_time() / 1000;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            if (!force && last_emotion_ == emotion) {
                return true;
            }
            last_emotion_ = emotion;
            last_emotion_ms_ = now_ms;
        }
        return SpiLcdDisplay::SetEmotion(emotion);
    }

    void SetTheme(Theme* theme) override {
        SpiLcdDisplay::SetTheme(theme);
        if (theme == nullptr) {
            return;
        }
        DisplayLockGuard lock(this);
        auto lvgl_theme = static_cast<LvglTheme*>(theme);
        if (lvgl_theme->text_font() == nullptr) {
            return;
        }
        const lv_font_t* text_font = lvgl_theme->text_font()->font();
        if (clock_date_label_ != nullptr) {
            lv_obj_set_style_text_font(clock_date_label_, text_font, 0);
        }
        if (clock_sub_label_ != nullptr) {
            lv_obj_set_style_text_font(clock_sub_label_, text_font, 0);
        }
        if (pomo_status_label_ != nullptr) {
            lv_obj_set_style_text_font(pomo_status_label_, text_font, 0);
        }
        if (pomo_hint_label_ != nullptr) {
            lv_obj_set_style_text_font(pomo_hint_label_, text_font, 0);
        }
        if (memo_title_label_ != nullptr) {
            lv_obj_set_style_text_font(memo_title_label_, text_font, 0);
        }
        if (memo_alarm_label_ != nullptr) {
            lv_obj_set_style_text_font(memo_alarm_label_, text_font, 0);
        }
        if (memo_body_label_ != nullptr) {
            lv_obj_set_style_text_font(memo_body_label_, text_font, 0);
        }
        if (memo_hint_label_ != nullptr) {
            lv_obj_set_style_text_font(memo_hint_label_, text_font, 0);
        }
        if (music_status_label_ != nullptr) {
            lv_obj_set_style_text_font(music_status_label_, text_font, 0);
        }
        if (music_title_label_ != nullptr) {
            lv_obj_set_style_text_font(music_title_label_, text_font, 0);
        }
        if (music_hint_label_ != nullptr) {
            lv_obj_set_style_text_font(music_hint_label_, text_font, 0);
        }
    }

    DeskPage GetPage() const { return current_page_.load(); }

    void SetPage(DeskPage page) {
        DisplayLockGuard lock(this);
        current_page_.store(page);
        if (page != DeskPage::kChat) {
            suppress_auto_chat_return_ = true;
            suppress_auto_chat_until_ms_ = esp_timer_get_time() / 1000 + 5000;
        } else {
            suppress_auto_chat_return_ = false;
            suppress_auto_chat_until_ms_ = 0;
        }
        if (page == DeskPage::kMusic) {
            music_poll_countdown_ = 0;
            StartMusicPollAsync();
        }
        ApplyPageVisibilityLocked();
        RefreshCurrentPageLocked();
    }

    void TriggerMusicPollSoon() {
        music_poll_countdown_ = 0;
        if (current_page_.load() == DeskPage::kMusic) {
            StartMusicPollAsync();
        }
    }

    const char* NextPage() {
        int next = (static_cast<int>(current_page_.load()) + 1) % 5;
        auto target = static_cast<DeskPage>(next);
        SetPage(target);
        switch (target) {
            case DeskPage::kClock:
                return "大字时钟";
            case DeskPage::kPomodoro:
                return "番茄钟";
            case DeskPage::kMemo:
                return "便签闹钟";
            case DeskPage::kMusic:
                return "小爱音乐";
            case DeskPage::kChat:
            default:
                return "AI猫娘";
        }
    }

    void AdjustPomodoroMinutes(int delta_min) {
        DisplayLockGuard lock(this);
        if (pomodoro_running_) {
            return;
        }
        pomodoro_preset_min_ += delta_min;
        if (pomodoro_preset_min_ < 1) {
            pomodoro_preset_min_ = 1;
        } else if (pomodoro_preset_min_ > 90) {
            pomodoro_preset_min_ = 90;
        }
        pomodoro_remaining_sec_ = pomodoro_preset_min_ * 60;
        pomodoro_finished_ = false;
        UpdatePomodoroLocked();
    }

    bool TogglePomodoro() {
        DisplayLockGuard lock(this);
        if (pomodoro_running_) {
            pomodoro_running_ = false;
        } else {
            if (pomodoro_finished_ || pomodoro_remaining_sec_ <= 0) {
                pomodoro_remaining_sec_ = pomodoro_preset_min_ * 60;
                pomodoro_finished_ = false;
            }
            pomodoro_running_ = true;
        }
        UpdatePomodoroLocked();
        UpdateClockLocked();
        return pomodoro_running_;
    }

    void StartPomodoro(int minutes) {
        DisplayLockGuard lock(this);
        if (minutes < 1) {
            minutes = 1;
        } else if (minutes > 90) {
            minutes = 90;
        }
        pomodoro_preset_min_ = minutes;
        pomodoro_remaining_sec_ = minutes * 60;
        pomodoro_running_ = true;
        pomodoro_finished_ = false;
        current_page_.store(DeskPage::kPomodoro);
        suppress_auto_chat_return_ = true;
        suppress_auto_chat_until_ms_ = esp_timer_get_time() / 1000 + 5000;
        ApplyPageVisibilityLocked();
        UpdatePomodoroLocked();
        UpdateClockLocked();
    }

    void StopPomodoro() {
        DisplayLockGuard lock(this);
        pomodoro_running_ = false;
        UpdatePomodoroLocked();
        UpdateClockLocked();
    }

    void ResetPomodoro() {
        DisplayLockGuard lock(this);
        pomodoro_running_ = false;
        pomodoro_finished_ = false;
        pomodoro_remaining_sec_ = pomodoro_preset_min_ * 60;
        UpdatePomodoroLocked();
        UpdateClockLocked();
    }

    std::string GetPomodoroStatusJson() {
        DisplayLockGuard lock(this);
        char buf[160];
        snprintf(buf, sizeof(buf),
                 "{\"running\":%s,\"finished\":%s,\"preset_minutes\":%d,\"remaining_seconds\":%d}",
                 pomodoro_running_ ? "true" : "false",
                 pomodoro_finished_ ? "true" : "false",
                 pomodoro_preset_min_, pomodoro_remaining_sec_);
        return std::string(buf);
    }

    std::string PatNekoJson() {
        bool leveled_up = false;
        NekoPetStats stats;
        std::string json;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            stats = state_.OnPat(leveled_up);
            state_.SavePetToNvs();
            activity_lock_sec_ = 16;
            active_auto_remaining_sec_ = 0;
            idle_sec_ = 0;
            json = state_.GetPetStatusJson(leveled_up ? "level_up" : "patted");
        }
        if (GetPage() != DeskPage::kChat) {
            SetPage(DeskPage::kChat);
        } else {
            DisplayLockGuard lock(this);
            UpdateClockLocked();
        }
        {
            DisplayLockGuard lock(this);
            current_activity_ = leveled_up ? "loving" : "happy";
            main_target_x_ = 0.0f;
            main_hop_ticks_ = 18;
            ExciteAllKittensLocked(30);
        }
        if (leveled_up) {
            SetEmotionImmediate("loving", true);
            ShowNotification(std::string("好感升级 Lv.") + std::to_string(stats.Level()) + " " +
                                 stats.LevelTitle(),
                             4000);
        } else {
            bool is_bonus = (stats.pats % 5 == 0);
            SetEmotionImmediate(is_bonus ? "happy" : "laughing", true);
            ShowNotification(std::string("摸摸猫娘 x") + std::to_string(stats.pats) +
                             " · 好感 " + std::to_string(stats.affection));
        }
        bool play_success = leveled_up || (stats.pats % 5 == 0);
        Application::GetInstance().Schedule([play_success]() {
            Application::GetInstance().PlaySound(play_success ? Lang::Sounds::OGG_SUCCESS
                                                              : Lang::Sounds::OGG_POPUP);
        });
        return json;
    }

    int PatNeko() {
        PatNekoJson();
        std::lock_guard<std::mutex> slock(state_mutex_);
        return state_.pet().pats;
    }

    std::string FeedNeko(const std::string& food) {
        bool leveled_up = false;
        NekoPetStats stats;
        std::string json;
        std::string clean_food = Utf8Truncate(SanitizeAlarmPromptLabel(food, 20), 20);
        if (clean_food.empty()) {
            clean_food = "小鱼干";
        }
        std::string emo = "eat_fish";
        if (clean_food.find("奶茶") != std::string::npos ||
            clean_food.find("茶") != std::string::npos ||
            clean_food.find("咖啡") != std::string::npos ||
            clean_food.find("果汁") != std::string::npos ||
            clean_food.find("可乐") != std::string::npos ||
            clean_food.find("奶") != std::string::npos) {
            emo = "milktea";
        } else if (clean_food.find("蛋糕") != std::string::npos ||
                   clean_food.find("草莓") != std::string::npos ||
                   clean_food.find("布丁") != std::string::npos ||
                   clean_food.find("甜") != std::string::npos ||
                   clean_food.find("冰") != std::string::npos ||
                   clean_food.find("糖") != std::string::npos ||
                   clean_food.find("饼") != std::string::npos) {
            emo = "eat_cake";
        }
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            stats = state_.OnFeed(leveled_up);
            state_.SavePetToNvs();
            activity_lock_sec_ = 25;
            active_auto_remaining_sec_ = 0;
            idle_sec_ = 0;
            json = state_.GetPetStatusJson(leveled_up ? "level_up" : "fed");
        }
        if (GetPage() != DeskPage::kChat) {
            SetPage(DeskPage::kChat);
        } else {
            DisplayLockGuard lock(this);
            UpdateClockLocked();
        }
        {
            DisplayLockGuard lock(this);
            current_activity_ = emo;
            main_target_x_ = 0.0f;
            main_hop_ticks_ = 16;
            ExciteAllKittensLocked(32);
        }
        SetEmotionImmediate(leveled_up ? "loving" : emo.c_str(), true);
        if (leveled_up) {
            ShowNotification(std::string("投喂") + clean_food + " · 升级 Lv." +
                                 std::to_string(stats.Level()),
                             4000);
        } else {
            ShowNotification(std::string("投喂 ") + clean_food + " · 饱食 " +
                             std::to_string(stats.hunger) + "%");
        }
        Application::GetInstance().Schedule([leveled_up]() {
            Application::GetInstance().PlaySound(leveled_up ? Lang::Sounds::OGG_SUCCESS
                                                            : Lang::Sounds::OGG_POPUP);
        });
        return json;
    }

    std::string GetNekoStatusJson() {
        std::lock_guard<std::mutex> slock(state_mutex_);
        return state_.GetPetStatusJson();
    }

    std::string TriggerNekoEmote(const std::string& emotion, const std::string& message) {
        std::string clean_emo = SanitizeAlarmPromptLabel(emotion, 24);
        if (clean_emo.empty()) {
            clean_emo = "happy";
        }
        if (GetPage() != DeskPage::kChat) {
            SetPage(DeskPage::kChat);
        }
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            activity_lock_sec_ = 25;
            active_auto_remaining_sec_ = 0;
            idle_sec_ = 0;
        }
        {
            DisplayLockGuard lock(this);
            current_activity_ = clean_emo;
            main_target_x_ = 0.0f;
        }
        bool accepted = SetEmotionImmediate(clean_emo.c_str());
        std::string clean_msg = Utf8Truncate(SanitizeAlarmPromptLabel(message, 48), 48);
        if (!clean_msg.empty()) {
            ShowNotification(clean_msg, 4000);
        }
        CJsonUniquePtr root(cJSON_CreateObject());
        if (!root) return "{}";
        cJSON_AddBoolToObject(root.get(), "accepted", accepted);
        cJSON_AddStringToObject(root.get(), "emotion", clean_emo.c_str());
        if (!clean_msg.empty()) {
            cJSON_AddStringToObject(root.get(), "message", clean_msg.c_str());
        }
        CJsonStringUniquePtr json(cJSON_PrintUnformatted(root.get()));
        return json ? std::string(json.get()) : "{}";
    }

    std::string StartActivity(const std::string& activity, bool with_kittens, int duration_sec) {
        if (activity == "auto") {
            {
                std::lock_guard<std::mutex> slock(state_mutex_);
                activity_lock_sec_ = 0;
                active_auto_remaining_sec_ = 0;
                idle_sec_ = next_auto_action_sec_;
            }
            return "{\"mode\":\"auto\"}";
        }

        const char* emo = nullptr;
        const char* banner = nullptr;
        if (activity == "eat_fish") {
            emo = "eat_fish";
            banner = "开吃香喷喷小鱼干~";
        } else if (activity == "eat_cake") {
            emo = "eat_cake";
            banner = "品尝草莓小蛋糕~";
        } else if (activity == "milktea") {
            emo = "milktea";
            banner = "吨吨喝珍珠奶茶~";
        } else if (activity == "workout") {
            emo = "workout";
            banner = "举哑铃锻炼中!";
        } else if (activity == "anime") {
            emo = "anime";
            banner = "快乐追番看动漫~";
        } else if (activity == "gaming") {
            emo = "gaming";
            banner = "打游戏上分中!";
        } else if (activity == "music") {
            emo = "music";
            banner = "听歌摇摆中♪";
        } else if (activity == "stretch") {
            emo = "stretch";
            banner = "伸个大懒腰~";
        } else if (activity == "sleepy") {
            emo = "sleepy";
            banner = "犯困打盹中...";
        } else if (activity == "idle") {
            emo = "neutral";
            banner = "自在散步中~";
        } else {
            return "{\"error\":\"unknown activity\"}";
        }

        if (night_mode_.load()) {
            SetNightMode(false);
        } else if (GetPage() != DeskPage::kChat) {
            SetPage(DeskPage::kChat);
        }

        int lock_sec = std::clamp(duration_sec, 10, 300);
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            activity_lock_sec_ = lock_sec;
            active_auto_remaining_sec_ = 0;
            idle_sec_ = 0;
        }

        std::vector<std::string> spawned;
        {
            DisplayLockGuard lock(this);
            current_activity_ = activity;
            main_target_x_ = 0.0f;
            main_hop_ticks_ = 14;
            if (with_kittens) {
                int target_guests = (activity == "gaming" || activity == "music" || activity == "anime") ? 2 : 1;
                for (int i = 0; i < target_guests && kittens_.size() < kMaxKittens; ++i) {
                    std::string col = SpawnKittenLocked("random", true, lock_sec);
                    if (!col.empty()) {
                        spawned.push_back(col);
                    }
                }
            }
            ExciteAllKittensLocked(32);
        }

        SetEmotionImmediate(emo);
        std::string msg = banner;
        if (!spawned.empty()) {
            msg += " (+";
            msg += std::to_string(spawned.size());
            msg += "小猫)";
        }
        ShowNotification(msg, 3500);
        Application::GetInstance().Schedule([]() {
            Application::GetInstance().PlaySound(Lang::Sounds::OGG_POPUP);
        });

        CJsonUniquePtr root(cJSON_CreateObject());
        if (!root) return "{}";
        cJSON_AddStringToObject(root.get(), "activity", activity.c_str());
        cJSON_AddNumberToObject(root.get(), "duration_sec", lock_sec);
        cJSON_AddNumberToObject(root.get(), "kittens_total", static_cast<double>(GetKittenCount()));
        CJsonStringUniquePtr json(cJSON_PrintUnformatted(root.get()));
        return json ? std::string(json.get()) : "{}";
    }

    std::string ManageKittens(const std::string& action, int count, const std::string& color,
                              int duration_sec = 180) {
        if (action == "list") {
            return BuildKittensJson();
        }
        if (action == "dismiss_all") {
            {
                DisplayLockGuard lock(this);
                ClearAllKittensLocked();
            }
            PersistUserKittens();
            ShowNotification("小猫们都回家啦~", 3000);
            return BuildKittensJson();
        }
        if (action == "dismiss_one") {
            bool removed = false;
            {
                DisplayLockGuard lock(this);
                if (!kittens_.empty()) {
                    int idx = -1;
                    for (int i = static_cast<int>(kittens_.size()) - 1; i >= 0; --i) {
                        if (kittens_[i].auto_summoned) {
                            idx = i;
                            break;
                        }
                    }
                    if (idx < 0) {
                        idx = static_cast<int>(kittens_.size()) - 1;
                    }
                    RemoveKittenAtLocked(static_cast<size_t>(idx));
                    removed = true;
                }
            }
            if (removed) {
                PersistUserKittens();
                ShowNotification("送走了一只小猫", 2500);
            }
            return BuildKittensJson();
        }
        if (action == "summon") {
            if (night_mode_.load()) {
                SetNightMode(false);
            } else if (GetPage() != DeskPage::kChat) {
                SetPage(DeskPage::kChat);
            }
            int want = std::clamp(count, 1, static_cast<int>(kMaxKittens));
            int ttl = (duration_sec <= 0) ? -1 : std::clamp(duration_sec, 15, 3600);
            std::vector<std::string> spawned;
            {
                DisplayLockGuard lock(this);
                for (int i = 0; i < want; ++i) {
                    if (kittens_.size() >= kMaxKittens) {
                        bool replaced_auto = false;
                        for (size_t j = 0; j < kittens_.size(); ++j) {
                            if (kittens_[j].auto_summoned) {
                                RemoveKittenAtLocked(j);
                                replaced_auto = true;
                                break;
                            }
                        }
                        if (!replaced_auto) {
                            break;
                        }
                    }
                    std::string col = SpawnKittenLocked(color, false, ttl);
                    if (!col.empty()) {
                        spawned.push_back(col);
                    }
                }
                ExciteAllKittensLocked(32);
            }
            PersistUserKittens();
            if (!spawned.empty()) {
                std::string note = "召唤了 " + std::to_string(spawned.size()) + " 只小猫";
                if (ttl > 0) {
                    note += " (" + std::to_string((ttl + 59) / 60) + "分钟后回家)";
                }
                ShowNotification(note, 3500);
                Application::GetInstance().Schedule([]() {
                    Application::GetInstance().PlaySound(Lang::Sounds::OGG_POPUP);
                });
            } else {
                ShowNotification("屏幕已经有 4 只小猫啦~", 2500);
            }
            return BuildKittensJson();
        }
        return "{\"error\":\"action must be summon, dismiss_one, dismiss_all, or list\"}";
    }

    std::string SetWallAlarm(int hour, int minute, const std::string& label, bool repeat_daily) {
        int alarm_id = 0;
        std::string result_json;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            alarm_id = state_.AddWallAlarm(hour, minute, label, repeat_daily);
            state_.SaveAlarmsToNvs();
            result_json = state_.GetAlarmsJson();
        }
        {
            DisplayLockGuard lock(this);
            RefreshCurrentPageLocked();
            UpdateClockLocked();
            UpdateMemoLocked();
        }
        char buf[40];
        snprintf(buf, sizeof(buf), "已设闹钟 %02d:%02d (#%d)",
                 std::clamp(hour, 0, 23), std::clamp(minute, 0, 59), alarm_id);
        ShowNotification(buf, 3500);
        return result_json;
    }

    std::string SetCountdownAlarm(int seconds, const std::string& label) {
        int sec = std::clamp(seconds, 5, 86400);
        int alarm_id = 0;
        std::string result_json;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            alarm_id = state_.AddCountdownAlarm(sec, label);
            state_.SaveAlarmsToNvs();
            result_json = state_.GetAlarmsJson();
        }
        {
            DisplayLockGuard lock(this);
            RefreshCurrentPageLocked();
            UpdateClockLocked();
            UpdateMemoLocked();
        }
        char buf[48];
        if (sec >= 60) {
            snprintf(buf, sizeof(buf), "已设 %d分%02d秒后提醒 (#%d)", sec / 60, sec % 60, alarm_id);
        } else {
            snprintf(buf, sizeof(buf), "已设 %d秒后提醒 (#%d)", sec, alarm_id);
        }
        ShowNotification(buf, 3500);
        return result_json;
    }

    std::string ManageAlarms(const std::string& action, int id) {
        bool mutated = false;
        bool deleted = false;
        std::string result_json;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            if (action == "delete") {
                deleted = state_.DeleteAlarm(id);
                mutated = deleted;
            } else if (action == "clear_all") {
                state_.ClearAlarms();
                mutated = true;
            }
            if (mutated) {
                state_.SaveAlarmsToNvs();
            }
            result_json = state_.GetAlarmsJson();
        }
        if (mutated) {
            DisplayLockGuard lock(this);
            UpdateClockLocked();
            UpdateMemoLocked();
        }
        if (action == "delete" && !deleted) {
            return "{\"error\":\"alarm id not found\",\"alarms\":" + result_json + "}";
        }
        return result_json;
    }

    std::string ManageMemos(const std::string& action, const std::string& text, int id) {
        bool mutated = false;
        bool deleted = false;
        int added_id = 0;
        std::string result_json;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            if (action == "add") {
                added_id = state_.AddMemo(text);
                mutated = (added_id > 0);
            } else if (action == "delete") {
                deleted = state_.DeleteMemo(id);
                mutated = deleted;
            } else if (action == "clear_all") {
                state_.ClearMemos();
                mutated = true;
            }
            if (mutated) {
                state_.SaveMemosToNvs();
            }
            result_json = state_.GetMemosJson();
        }
        if (mutated) {
            DisplayLockGuard lock(this);
            UpdateMemoLocked();
        }
        if (action == "add") {
            if (added_id <= 0) {
                return "{\"error\":\"memo text is empty\"}";
            }
            ShowNotification("已记便签 #" + std::to_string(added_id), 3000);
        } else if (action == "delete" && !deleted) {
            return "{\"error\":\"memo id not found\",\"memos\":" + result_json + "}";
        }
        return result_json;
    }

    bool IsNightMode() const { return night_mode_.load(); }

    void ClearNightModeFlag() { night_mode_.store(false); }

    void SetNightModeCallback(std::function<void(bool)> cb) {
        night_mode_callback_ = std::move(cb);
    }

    std::string SetNightMode(bool enabled) {
        auto& board = Board::GetInstance();
        auto* bl = board.GetBacklight();
        auto* codec = board.GetAudioCodec();

        uint8_t target_brightness = 80;
        int target_volume = 70;

        if (enabled) {
            if (bl != nullptr && bl->brightness() > 20) {
                saved_brightness_ = bl->brightness();
            }
            if (codec != nullptr && codec->output_volume() > 35) {
                saved_volume_ = codec->output_volume();
            }
            night_mode_.store(true);
            target_brightness = 0;
            if (bl != nullptr) {
                bl->SetBrightness(target_brightness, false);
            }
            target_volume = codec != nullptr ? std::min(codec->output_volume(), 35) : 35;
            if (codec != nullptr) {
                codec->SetOutputVolume(target_volume);
            }
            if (auto* dark = LvglThemeManager::GetInstance().GetTheme("dark")) {
                SetTheme(dark);
                Settings settings("display", true);
                settings.SetString("theme", "dark");
            }
            SetEmotionImmediate("sleepy");
            SetPage(DeskPage::kClock);
            ShowNotification("晚安，星瞳去睡觉啦~", 2500);
            StartNightStopXiaoAiAsync();
        } else {
            night_mode_.store(false);
            target_brightness = std::max<uint8_t>(saved_brightness_, 70);
            if (bl != nullptr) {
                bl->SetBrightness(target_brightness, true);
            }
            target_volume = std::max(saved_volume_, 65);
            if (codec != nullptr) {
                codec->SetOutputVolume(target_volume);
            }
            SetPage(DeskPage::kChat);
            SetEmotionImmediate("happy");
            ShowNotification("早安！星瞳醒来啦~", 3500);
        }

        if (night_mode_callback_) {
            night_mode_callback_(enabled);
        }

        char buf[128];
        snprintf(buf, sizeof(buf),
                 "{\"night_mode\":%s,\"brightness\":%u,\"volume\":%d}",
                 enabled ? "true" : "false",
                 static_cast<unsigned>(target_brightness), target_volume);
        return std::string(buf);
    }

private:
    static constexpr uint32_t kBgColorHex = 0x12101E;
    static constexpr uint32_t kTrackColorHex = 0x272242;
    static constexpr uint32_t kAccentColorHex = 0xB388FF;
    static constexpr uint32_t kSubTextColorHex = 0xC4B5FD;
    static constexpr uint32_t kWarnColorHex = 0xFBBF24;
    static constexpr uint32_t kDoneColorHex = 0x34D399;
    static constexpr uint32_t kMusicColorHex = 0x38BDF8;
    static constexpr uint32_t kOfflineColorHex = 0x64748B;
    static constexpr size_t kMaxKittens = 4;
    static constexpr int kAutoActionIntervalSec = 180;
    static constexpr int64_t kEmotionCooldownMs = 2500;

    struct KittenSprite {
        lv_obj_t* img = nullptr;
        std::unique_ptr<LvglRawImage> raw_img;
        std::unique_ptr<LvglGif> gif;
        std::string color;
        float x = 16.0f;
        float base_y = 180.0f;
        float vx = 0.65f;
        float hop_phase = 0.0f;
        float hop_speed = 0.22f;
        bool auto_summoned = false;
        int excited_ticks = 0;
        int ttl_sec = 180;
        int pause_ticks = 0;
    };

    std::atomic<DeskPage> current_page_{DeskPage::kChat};
    std::atomic<bool> night_mode_{false};
    uint8_t saved_brightness_ = 80;
    int saved_volume_ = 70;
    DeviceState last_device_state_ = kDeviceStateUnknown;
    bool suppress_auto_chat_return_ = false;
    int64_t suppress_auto_chat_until_ms_ = 0;
    lv_timer_t* desk_timer_ = nullptr;

    static bool IsVoiceActiveState(DeviceState s) {
        return s == kDeviceStateConnecting || s == kDeviceStateListening ||
               s == kDeviceStateSpeaking;
    }
    lv_timer_t* pet_motion_timer_ = nullptr;

    // Kitten overlay layer & main-cat motion (guarded by LVGL lock)
    lv_obj_t* kitten_layer_ = nullptr;
    std::vector<KittenSprite> kittens_;
    float main_x_ = 0.0f;
    float main_y_ = 0.0f;
    float main_target_x_ = 0.0f;
    float main_bob_phase_ = 0.0f;
    int main_hop_ticks_ = 0;
    int last_applied_mx_ = 0;
    int last_applied_my_ = 0;
    std::string current_activity_ = "idle";

    // Clock page widgets
    lv_obj_t* clock_page_ = nullptr;
    lv_obj_t* clock_arc_ = nullptr;
    lv_obj_t* clock_date_label_ = nullptr;
    lv_obj_t* clock_time_label_ = nullptr;
    lv_obj_t* clock_sec_label_ = nullptr;
    lv_obj_t* clock_sub_label_ = nullptr;

    // Pomodoro page widgets
    lv_obj_t* pomodoro_page_ = nullptr;
    lv_obj_t* pomo_arc_ = nullptr;
    lv_obj_t* pomo_status_label_ = nullptr;
    lv_obj_t* pomo_time_label_ = nullptr;
    lv_obj_t* pomo_hint_label_ = nullptr;

    // Memo & alarm page widgets
    lv_obj_t* memo_page_ = nullptr;
    lv_obj_t* memo_title_label_ = nullptr;
    lv_obj_t* memo_alarm_label_ = nullptr;
    lv_obj_t* memo_body_label_ = nullptr;
    lv_obj_t* memo_hint_label_ = nullptr;

    // XiaoAi music visualizer page widgets
    lv_obj_t* music_page_ = nullptr;
    lv_obj_t* music_arc_ = nullptr;
    lv_obj_t* music_status_label_ = nullptr;
    lv_obj_t* music_title_label_ = nullptr;
    lv_obj_t* music_time_label_ = nullptr;
    lv_obj_t* music_hint_label_ = nullptr;
    std::string last_music_title_;

    // Pomodoro state (guarded by LVGL lock)
    int pomodoro_preset_min_ = 25;
    int pomodoro_remaining_sec_ = 25 * 60;
    bool pomodoro_running_ = false;
    bool pomodoro_finished_ = false;

    // Music async poll state
    std::atomic<bool> music_poll_in_flight_{false};
    std::atomic<bool> night_stop_in_flight_{false};
    std::atomic<int> music_poll_countdown_{0};
    std::function<void(bool)> night_mode_callback_;

    // Persistent desk state, alarm dispatch & autonomous scheduler (guarded by leaf state_mutex_)
    std::mutex state_mutex_;
    XiaoAiMusicStatus music_status_;
    bool music_ever_polled_ = false;
    NekoDeskState state_;
    std::string last_emotion_;
    int64_t last_emotion_ms_ = 0;
    std::string pending_alarm_prompt_;
    std::string pending_alarm_label_;
    int pending_alarm_ttl_sec_ = 0;
    int alarm_fallback_sec_ = 0;
    int alarm_fallback_second_chime_sec_ = 0;
    std::string alarm_fallback_label_;
    bool alarm_tts_seen_ = false;

    int idle_sec_ = 0;
    int next_auto_action_sec_ = kAutoActionIntervalSec;
    int activity_lock_sec_ = 0;
    int active_auto_remaining_sec_ = 0;
    bool kittens_restored_ = true;
    bool restore_scheduled_ = false;
    std::vector<std::string> pending_restore_kittens_;

    void CreateKittenLayerLocked(lv_obj_t* screen) {
        kitten_layer_ = lv_obj_create(screen);
        lv_obj_set_size(kitten_layer_, LV_HOR_RES, LV_VER_RES);
        lv_obj_set_style_radius(kitten_layer_, 0, 0);
        lv_obj_set_style_pad_all(kitten_layer_, 0, 0);
        lv_obj_set_style_border_width(kitten_layer_, 0, 0);
        lv_obj_set_style_bg_opa(kitten_layer_, LV_OPA_TRANSP, 0);
        lv_obj_set_scrollbar_mode(kitten_layer_, LV_SCROLLBAR_MODE_OFF);
        lv_obj_remove_flag(kitten_layer_, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_center(kitten_layer_);

        if (top_bar_ != nullptr) lv_obj_move_foreground(top_bar_);
        if (status_bar_ != nullptr) lv_obj_move_foreground(status_bar_);
        if (bottom_bar_ != nullptr) lv_obj_move_foreground(bottom_bar_);
    }

    lv_obj_t* CreatePageCardLocked(lv_obj_t* parent) {
        lv_obj_t* page = lv_obj_create(parent);
        lv_obj_set_size(page, LV_HOR_RES, LV_VER_RES);
        lv_obj_set_style_radius(page, 0, 0);
        lv_obj_set_style_pad_all(page, 0, 0);
        lv_obj_set_style_border_width(page, 0, 0);
        lv_obj_set_style_bg_color(page, lv_color_hex(kBgColorHex), 0);
        lv_obj_set_style_bg_opa(page, LV_OPA_COVER, 0);
        lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
        lv_obj_center(page);
        lv_obj_add_flag(page, LV_OBJ_FLAG_HIDDEN);
        return page;
    }

    lv_obj_t* CreateRingArcLocked(lv_obj_t* parent, uint32_t indicator_hex) {
        lv_obj_t* arc = lv_arc_create(parent);
        lv_obj_set_size(arc, 216, 216);
        lv_arc_set_rotation(arc, 270);
        lv_arc_set_bg_angles(arc, 0, 360);
        lv_arc_set_range(arc, 0, 100);
        lv_arc_set_value(arc, 0);
        lv_obj_remove_style(arc, nullptr, LV_PART_KNOB);
        lv_obj_remove_flag(arc, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_set_style_arc_width(arc, 10, LV_PART_MAIN);
        lv_obj_set_style_arc_width(arc, 10, LV_PART_INDICATOR);
        lv_obj_set_style_arc_color(arc, lv_color_hex(kTrackColorHex), LV_PART_MAIN);
        lv_obj_set_style_arc_color(arc, lv_color_hex(indicator_hex), LV_PART_INDICATOR);
        lv_obj_set_style_arc_rounded(arc, true, LV_PART_INDICATOR);
        lv_obj_center(arc);
        return arc;
    }

    void CreateClockPageLocked(lv_obj_t* screen, const lv_font_t* text_font) {
        clock_page_ = CreatePageCardLocked(screen);
        clock_arc_ = CreateRingArcLocked(clock_page_, kAccentColorHex);
        lv_arc_set_range(clock_arc_, 0, 60);

        clock_date_label_ = lv_label_create(clock_page_);
        lv_obj_set_style_text_font(clock_date_label_, text_font, 0);
        lv_obj_set_style_text_color(clock_date_label_, lv_color_hex(kSubTextColorHex), 0);
        lv_label_set_text(clock_date_label_, "等待联网校时...");
        lv_obj_align(clock_date_label_, LV_ALIGN_CENTER, 0, -48);

        clock_time_label_ = lv_label_create(clock_page_);
        lv_obj_set_style_text_font(clock_time_label_, &lv_font_montserrat_48, 0);
        lv_obj_set_style_text_color(clock_time_label_, lv_color_white(), 0);
        lv_label_set_text(clock_time_label_, "--:--");
        lv_obj_align(clock_time_label_, LV_ALIGN_CENTER, 0, -6);

        clock_sec_label_ = lv_label_create(clock_page_);
        lv_obj_set_style_text_font(clock_sec_label_, &lv_font_montserrat_20, 0);
        lv_obj_set_style_text_color(clock_sec_label_, lv_color_hex(kAccentColorHex), 0);
        lv_label_set_text(clock_sec_label_, ":00");
        lv_obj_align(clock_sec_label_, LV_ALIGN_CENTER, 0, 30);

        clock_sub_label_ = lv_label_create(clock_page_);
        lv_obj_set_style_text_font(clock_sub_label_, text_font, 0);
        lv_obj_set_style_text_color(clock_sub_label_, lv_color_hex(0xA5B4FC), 0);
        lv_label_set_text(clock_sub_label_, "");
        lv_obj_align(clock_sub_label_, LV_ALIGN_CENTER, 0, 58);
    }

    void CreatePomodoroPageLocked(lv_obj_t* screen, const lv_font_t* text_font) {
        pomodoro_page_ = CreatePageCardLocked(screen);
        pomo_arc_ = CreateRingArcLocked(pomodoro_page_, kWarnColorHex);
        lv_arc_set_range(pomo_arc_, 0, 1000);

        pomo_status_label_ = lv_label_create(pomodoro_page_);
        lv_obj_set_style_text_font(pomo_status_label_, text_font, 0);
        lv_obj_set_style_text_color(pomo_status_label_, lv_color_hex(kSubTextColorHex), 0);
        lv_label_set_text(pomo_status_label_, "番茄专注");
        lv_obj_align(pomo_status_label_, LV_ALIGN_CENTER, 0, -48);

        pomo_time_label_ = lv_label_create(pomodoro_page_);
        lv_obj_set_style_text_font(pomo_time_label_, &lv_font_montserrat_48, 0);
        lv_obj_set_style_text_color(pomo_time_label_, lv_color_white(), 0);
        lv_label_set_text(pomo_time_label_, "25:00");
        lv_obj_align(pomo_time_label_, LV_ALIGN_CENTER, 0, -2);

        pomo_hint_label_ = lv_label_create(pomodoro_page_);
        lv_obj_set_style_text_font(pomo_hint_label_, text_font, 0);
        lv_obj_set_style_text_color(pomo_hint_label_, lv_color_hex(0xA5B4FC), 0);
        lv_label_set_text(pomo_hint_label_, "旋钮调分 · 按键启停");
        lv_obj_align(pomo_hint_label_, LV_ALIGN_CENTER, 0, 48);
    }

    void CreateMemoPageLocked(lv_obj_t* screen, const lv_font_t* text_font) {
        memo_page_ = CreatePageCardLocked(screen);

        memo_title_label_ = lv_label_create(memo_page_);
        lv_obj_set_style_text_font(memo_title_label_, text_font, 0);
        lv_obj_set_style_text_color(memo_title_label_, lv_color_hex(kAccentColorHex), 0);
        lv_label_set_text(memo_title_label_, "便签 & 闹钟");
        lv_obj_align(memo_title_label_, LV_ALIGN_TOP_MID, 0, 14);

        memo_alarm_label_ = lv_label_create(memo_page_);
        lv_obj_set_width(memo_alarm_label_, 212);
        lv_label_set_long_mode(memo_alarm_label_, LV_LABEL_LONG_WRAP);
        lv_obj_set_style_text_font(memo_alarm_label_, text_font, 0);
        lv_obj_set_style_text_color(memo_alarm_label_, lv_color_hex(kWarnColorHex), 0);
        lv_label_set_text(memo_alarm_label_, "暂无定时闹钟");
        lv_obj_align(memo_alarm_label_, LV_ALIGN_TOP_LEFT, 14, 42);

        memo_body_label_ = lv_label_create(memo_page_);
        lv_obj_set_width(memo_body_label_, 212);
        lv_label_set_long_mode(memo_body_label_, LV_LABEL_LONG_WRAP);
        lv_obj_set_style_text_font(memo_body_label_, text_font, 0);
        lv_obj_set_style_text_color(memo_body_label_, lv_color_white(), 0);
        lv_label_set_text(memo_body_label_, "暂无便签");
        lv_obj_align(memo_body_label_, LV_ALIGN_TOP_LEFT, 14, 78);

        memo_hint_label_ = lv_label_create(memo_page_);
        lv_obj_set_style_text_font(memo_hint_label_, text_font, 0);
        lv_obj_set_style_text_color(memo_hint_label_, lv_color_hex(0xA5B4FC), 0);
        lv_label_set_text(memo_hint_label_, "双击切页 · 语音增删");
        lv_obj_align(memo_hint_label_, LV_ALIGN_BOTTOM_MID, 0, -14);
    }

    void CreateMusicPageLocked(lv_obj_t* screen, const lv_font_t* text_font) {
        music_page_ = CreatePageCardLocked(screen);
        music_arc_ = CreateRingArcLocked(music_page_, kMusicColorHex);
        lv_arc_set_range(music_arc_, 0, 1000);

        music_status_label_ = lv_label_create(music_page_);
        lv_obj_set_style_text_font(music_status_label_, text_font, 0);
        lv_obj_set_style_text_color(music_status_label_, lv_color_hex(kSubTextColorHex), 0);
        lv_label_set_text(music_status_label_, "小爱音乐");
        lv_obj_align(music_status_label_, LV_ALIGN_CENTER, 0, -52);

        music_title_label_ = lv_label_create(music_page_);
        lv_obj_set_width(music_title_label_, 176);
        lv_label_set_long_mode(music_title_label_, LV_LABEL_LONG_SCROLL_CIRCULAR);
        lv_obj_set_style_text_align(music_title_label_, LV_TEXT_ALIGN_CENTER, 0);
        lv_obj_set_style_text_font(music_title_label_, text_font, 0);
        lv_obj_set_style_text_color(music_title_label_, lv_color_white(), 0);
        lv_label_set_text(music_title_label_, "正在同步...");
        lv_obj_align(music_title_label_, LV_ALIGN_CENTER, 0, -8);
        last_music_title_ = "正在同步...";

        music_time_label_ = lv_label_create(music_page_);
        lv_obj_set_style_text_font(music_time_label_, &lv_font_montserrat_20, 0);
        lv_obj_set_style_text_color(music_time_label_, lv_color_hex(kMusicColorHex), 0);
        lv_label_set_text(music_time_label_, "--:-- / --:--");
        lv_obj_align(music_time_label_, LV_ALIGN_CENTER, 0, 28);

        music_hint_label_ = lv_label_create(music_page_);
        lv_obj_set_style_text_font(music_hint_label_, text_font, 0);
        lv_obj_set_style_text_color(music_hint_label_, lv_color_hex(0xA5B4FC), 0);
        lv_label_set_text(music_hint_label_, "语音点歌 · 双击切页");
        lv_obj_align(music_hint_label_, LV_ALIGN_BOTTOM_MID, 0, -14);
    }

    static void MusicPollTask(void* arg) {
        auto* self = static_cast<NekoDeskDisplay*>(arg);
        XiaoAiMusicClient client;
        XiaoAiMusicStatus st;
        client.FetchStatus(st, 2000);
        {
            std::lock_guard<std::mutex> slock(self->state_mutex_);
            self->music_status_ = std::move(st);
            self->music_ever_polled_ = true;
        }
        self->music_poll_in_flight_.store(false);
        vTaskDelete(nullptr);
    }

    void StartMusicPollAsync() {
        if (music_poll_in_flight_.exchange(true)) {
            return;
        }
        if (xTaskCreate(MusicPollTask, "xm_poll", 5120, this, 2, nullptr) != pdPASS) {
            music_poll_in_flight_.store(false);
        }
    }

    static void NightStopXiaoAiTask(void* arg) {
        auto* self = static_cast<NekoDeskDisplay*>(arg);
        XiaoAiMusicClient client;
        client.StopPlayback(1500);
        self->night_stop_in_flight_.store(false);
        vTaskDelete(nullptr);
    }

    void StartNightStopXiaoAiAsync() {
        if (night_stop_in_flight_.exchange(true)) {
            return;
        }
        if (xTaskCreate(NightStopXiaoAiTask, "xm_night_stop", 4096, this, 2, nullptr) != pdPASS) {
            night_stop_in_flight_.store(false);
        }
    }

    void ApplyPageVisibilityLocked() {
        auto page = current_page_.load();
        bool show_kittens = (page == DeskPage::kChat && !night_mode_.load());
        if (kitten_layer_ != nullptr) {
            if (show_kittens) {
                lv_obj_remove_flag(kitten_layer_, LV_OBJ_FLAG_HIDDEN);
                for (auto& k : kittens_) {
                    if (k.gif && !k.gif->IsPlaying()) {
                        k.gif->Resume();
                    }
                }
            } else {
                lv_obj_add_flag(kitten_layer_, LV_OBJ_FLAG_HIDDEN);
                for (auto& k : kittens_) {
                    if (k.gif && k.gif->IsPlaying()) {
                        k.gif->Pause();
                    }
                }
            }
        }
        if (clock_page_ != nullptr) {
            if (page == DeskPage::kClock) {
                lv_obj_remove_flag(clock_page_, LV_OBJ_FLAG_HIDDEN);
                lv_obj_move_foreground(clock_page_);
            } else {
                lv_obj_add_flag(clock_page_, LV_OBJ_FLAG_HIDDEN);
            }
        }
        if (pomodoro_page_ != nullptr) {
            if (page == DeskPage::kPomodoro) {
                lv_obj_remove_flag(pomodoro_page_, LV_OBJ_FLAG_HIDDEN);
                lv_obj_move_foreground(pomodoro_page_);
            } else {
                lv_obj_add_flag(pomodoro_page_, LV_OBJ_FLAG_HIDDEN);
            }
        }
        if (memo_page_ != nullptr) {
            if (page == DeskPage::kMemo) {
                lv_obj_remove_flag(memo_page_, LV_OBJ_FLAG_HIDDEN);
                lv_obj_move_foreground(memo_page_);
            } else {
                lv_obj_add_flag(memo_page_, LV_OBJ_FLAG_HIDDEN);
            }
        }
        if (music_page_ != nullptr) {
            if (page == DeskPage::kMusic) {
                lv_obj_remove_flag(music_page_, LV_OBJ_FLAG_HIDDEN);
                lv_obj_move_foreground(music_page_);
            } else {
                lv_obj_add_flag(music_page_, LV_OBJ_FLAG_HIDDEN);
            }
        }
    }

    std::string PickDistinctColorLocked(const std::string& requested) const {
        static const char* kPalette[] = {"sakura", "mint", "orange", "sky", "cream", "hetero"};
        if (NekoDeskState::IsValidKittenColor(requested)) {
            return requested;
        }
        std::vector<std::string> unused;
        for (const char* c : kPalette) {
            bool used = std::any_of(kittens_.begin(), kittens_.end(),
                                    [c](const KittenSprite& k) { return k.color == c; });
            if (!used) {
                unused.emplace_back(c);
            }
        }
        if (!unused.empty()) {
            return unused[esp_random() % unused.size()];
        }
        return kPalette[esp_random() % 6];
    }

    std::string SpawnKittenLocked(const std::string& requested_color, bool auto_summoned,
                                  int ttl_sec = 180) {
        if (kitten_layer_ == nullptr || kittens_.size() >= kMaxKittens) {
            return "";
        }
        std::string color = PickDistinctColorLocked(requested_color);
        std::string asset_name = "mini_" + color + ".gif";
        void* ptr = nullptr;
        size_t size = 0;
        if (!Assets::GetInstance().GetAssetData(asset_name, ptr, size) || ptr == nullptr || size == 0) {
            return "";
        }

        auto raw = std::make_unique<LvglRawImage>(ptr, size);
        if (!raw->IsGif()) {
            return "";
        }
        auto gif = std::make_unique<LvglGif>(raw->image_dsc());
        if (!gif->IsLoaded()) {
            return "";
        }

        lv_obj_t* img = lv_img_create(kitten_layer_);
        if (img == nullptr) {
            return "";
        }

        static const float kSlotX[] = {10.0f, 68.0f, 126.0f, 178.0f};
        size_t slot = kittens_.size();
        KittenSprite k;
        k.img = img;
        k.raw_img = std::move(raw);
        k.gif = std::move(gif);
        k.color = color;
        k.x = kSlotX[slot % 4];
        k.base_y = (slot % 2 == 0) ? 182.0f : 176.0f;
        k.vx = ((esp_random() & 1) ? 1.0f : -1.0f) * (0.55f + (esp_random() % 4) * 0.08f);
        k.hop_phase = static_cast<float>(esp_random() % 628) / 100.0f;
        k.hop_speed = 0.20f + static_cast<float>(esp_random() % 6) * 0.012f;
        k.auto_summoned = auto_summoned;
        k.excited_ticks = 18;
        k.ttl_sec = ttl_sec;
        k.pause_ticks = 0;

        lv_obj_set_pos(k.img, static_cast<int>(k.x), static_cast<int>(k.base_y));
        lv_image_set_src(k.img, k.gif->image_dsc());

        LvglGif* gif_ptr = k.gif.get();
        k.gif->SetFrameCallback([img, gif_ptr]() {
            if (img != nullptr && gif_ptr != nullptr) {
                lv_image_set_src(img, gif_ptr->image_dsc());
            }
        });
        if (current_page_.load() == DeskPage::kChat && !night_mode_.load()) {
            k.gif->Start();
        }
        kittens_.push_back(std::move(k));
        return color;
    }

    void RemoveKittenAtLocked(size_t idx) {
        if (idx >= kittens_.size()) {
            return;
        }
        auto& k = kittens_[idx];
        k.gif.reset();
        if (k.img != nullptr) {
            lv_obj_del(k.img);
            k.img = nullptr;
        }
        k.raw_img.reset();
        kittens_.erase(kittens_.begin() + static_cast<ptrdiff_t>(idx));
    }

    void DismissAutoKittensLocked() {
        for (size_t i = kittens_.size(); i > 0; --i) {
            if (kittens_[i - 1].auto_summoned) {
                RemoveKittenAtLocked(i - 1);
            }
        }
    }

    void ClearAllKittensLocked() {
        while (!kittens_.empty()) {
            RemoveKittenAtLocked(kittens_.size() - 1);
        }
    }

    void ExciteAllKittensLocked(int ticks) {
        for (auto& k : kittens_) {
            k.excited_ticks = std::max(k.excited_ticks, ticks);
        }
    }

    size_t GetKittenCount() {
        DisplayLockGuard lock(this);
        return kittens_.size();
    }

    void PersistUserKittens() {
        std::vector<std::string> permanent_colors;
        {
            DisplayLockGuard lock(this);
            for (const auto& k : kittens_) {
                if (!k.auto_summoned && k.ttl_sec < 0) {
                    permanent_colors.push_back(k.color);
                }
            }
        }
        std::lock_guard<std::mutex> slock(state_mutex_);
        state_.SaveKittensToNvs(permanent_colors);
    }

    std::string BuildKittensJson() {
        DisplayLockGuard lock(this);
        CJsonUniquePtr root(cJSON_CreateObject());
        if (!root) return "{}";
        cJSON_AddNumberToObject(root.get(), "count", static_cast<double>(kittens_.size()));
        cJSON_AddNumberToObject(root.get(), "max_kittens", static_cast<double>(kMaxKittens));
        cJSON* arr = cJSON_AddArrayToObject(root.get(), "kittens");
        if (arr) {
            for (const auto& k : kittens_) {
                cJSON* obj = cJSON_CreateObject();
                if (!obj) continue;
                cJSON_AddStringToObject(obj, "color", k.color.c_str());
                cJSON_AddBoolToObject(obj, "auto_summoned", k.auto_summoned);
                cJSON_AddNumberToObject(obj, "remaining_seconds", k.ttl_sec);
                cJSON_AddItemToArray(arr, obj);
            }
        }
        cJSON_AddStringToObject(root.get(), "available_colors",
                                "sakura, mint, orange, sky, cream, hetero");
        CJsonStringUniquePtr json(cJSON_PrintUnformatted(root.get()));
        return json ? std::string(json.get()) : "{}";
    }

    void RestoreSavedKittensOnMainTask() {
        std::vector<std::string> to_restore;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            restore_scheduled_ = false;
            if (kittens_restored_ || pending_restore_kittens_.empty()) {
                kittens_restored_ = true;
                return;
            }
            void* ptr = nullptr;
            size_t size = 0;
            if (!Assets::GetInstance().GetAssetData("mini_" + pending_restore_kittens_[0] + ".gif",
                                                    ptr, size)) {
                return;
            }
            to_restore = std::move(pending_restore_kittens_);
            kittens_restored_ = true;
        }
        DisplayLockGuard lock(this);
        for (const auto& color : to_restore) {
            if (kittens_.size() >= kMaxKittens) break;
            SpawnKittenLocked(color, false, -1);
        }
    }

    void ExpireKittensOnMainTask() {
        DisplayLockGuard lock(this);
        for (size_t i = kittens_.size(); i > 0; --i) {
            if (kittens_[i - 1].ttl_sec == 0) {
                RemoveKittenAtLocked(i - 1);
            }
        }
    }

    void EndActivityOnMainTask() {
        auto& app = Application::GetInstance();
        if (app.GetDeviceState() != kDeviceStateIdle ||
            current_page_.load() != DeskPage::kChat ||
            night_mode_.load()) {
            return;
        }
        {
            DisplayLockGuard lock(this);
            current_activity_ = "idle";
            main_target_x_ = 0.0f;
            DismissAutoKittensLocked();
        }
        SetEmotionImmediate("neutral");
    }

    void TickMotionLocked() {
        if (current_page_.load() != DeskPage::kChat || night_mode_.load()) {
            return;
        }
        DeviceState dev_state = Application::GetInstance().GetDeviceState();
        bool is_idle = (dev_state == kDeviceStateIdle);

        // 1. Main catgirl gentle roaming & calm bobbing
        if (emoji_box_ != nullptr) {
            if (!is_idle) {
                main_target_x_ = 0.0f;
                main_x_ *= 0.7f;
                main_y_ *= 0.7f;
                if (std::fabs(main_x_) < 0.6f) main_x_ = 0.0f;
                if (std::fabs(main_y_) < 0.6f) main_y_ = 0.0f;
            } else {
                float dx = main_target_x_ - main_x_;
                if (std::fabs(dx) > 0.55f) {
                    main_x_ += (dx > 0.0f ? 0.55f : -0.55f);
                } else {
                    main_x_ = main_target_x_;
                }

                float bob_amp = 0.8f;
                float bob_spd = 0.14f;
                if (current_activity_ == "workout" || current_activity_ == "gaming" ||
                    current_activity_ == "music") {
                    bob_amp = 3.2f;
                    bob_spd = 0.30f;
                } else if (current_activity_ == "eat_fish" || current_activity_ == "eat_cake" ||
                           current_activity_ == "milktea" || current_activity_ == "anime") {
                    bob_amp = 1.2f;
                    bob_spd = 0.18f;
                } else if (current_activity_ == "sleepy") {
                    bob_amp = 0.5f;
                    bob_spd = 0.08f;
                }
                main_bob_phase_ += bob_spd;
                float target_y = -std::fabs(std::sin(main_bob_phase_)) * bob_amp;
                if (main_hop_ticks_ > 0) {
                    main_hop_ticks_--;
                    target_y -= std::fabs(std::sin(main_hop_ticks_ * 0.42f)) * 7.0f;
                }
                main_y_ = target_y;
            }
            int ix = static_cast<int>(std::lround(main_x_));
            int iy = static_cast<int>(std::lround(main_y_));
            if (ix != last_applied_mx_ || iy != last_applied_my_) {
                lv_obj_align(emoji_box_, LV_ALIGN_CENTER, ix, iy);
                last_applied_mx_ = ix;
                last_applied_my_ = iy;
            }
        }

        // 2. Mini kittens gentle patrol with chill resting pauses
        if (!kittens_.empty()) {
            bool group_excited = is_idle &&
                (current_activity_ == "gaming" || current_activity_ == "workout" ||
                 current_activity_ == "music" || current_activity_ == "happy" ||
                 current_activity_ == "loving");
            for (auto& k : kittens_) {
                if (k.img == nullptr) continue;
                if (is_idle) {
                    if (k.pause_ticks > 0) {
                        k.pause_ticks--;
                        k.hop_phase += k.hop_speed * 0.35f;
                    } else {
                        k.x += k.vx;
                        if (k.x < 4.0f) {
                            k.x = 4.0f;
                            k.vx = std::fabs(k.vx);
                        } else if (k.x > 184.0f) {
                            k.x = 184.0f;
                            k.vx = -std::fabs(k.vx);
                        }
                        if ((esp_random() % 65) == 0) {
                            k.pause_ticks = 18 + static_cast<int>(esp_random() % 24);
                        }
                        k.hop_phase += k.hop_speed;
                    }
                } else {
                    k.hop_phase += k.hop_speed * 0.35f;
                }
                float amp = 2.5f;
                if (!is_idle) {
                    amp = 1.5f;
                } else if (k.excited_ticks > 0) {
                    k.excited_ticks--;
                    amp = 12.0f;
                } else if (k.pause_ticks > 0) {
                    amp = 1.2f;
                } else if (group_excited) {
                    amp = 6.0f;
                }
                float dy = -std::fabs(std::sin(k.hop_phase)) * amp;
                lv_obj_set_pos(k.img, static_cast<int>(std::lround(k.x)),
                               static_cast<int>(std::lround(k.base_y + dy)));
            }
        }
    }

    void RunAutonomousPetStepOnMainTask() {
        auto& app = Application::GetInstance();
        if (app.GetDeviceState() != kDeviceStateIdle ||
            current_page_.load() != DeskPage::kChat ||
            night_mode_.load()) {
            return;
        }
        int hunger = 80;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            if (activity_lock_sec_ > 0) {
                return;
            }
            hunger = state_.pet().hunger;
        }

        struct AutoAct {
            const char* name;
            const char* emo;
            const char* banner;
            int kitten_chance;
            int max_auto;
            bool roam;
        };
        static const AutoAct kActs[] = {
            {"gaming",   "gaming",   "叫小猫一起开黑打游戏!", 45, 2, false},
            {"anime",    "anime",    "和小猫一起追番看动漫~", 40, 2, false},
            {"workout",  "workout",  "猫猫健身操动起来!",     35, 2, false},
            {"milktea",  "milktea",  "偷偷喝口珍珠奶茶~",     35, 1, false},
            {"eat_fish", "eat_fish", "",                      30, 1, false},
            {"eat_cake", "eat_cake", "",                      30, 1, false},
            {"music",    "music",    "听会儿歌放松一下♪",     40, 2, false},
            {"stretch",  "stretch",  "",                      0,  0, true},
            {"sleepy",   "sleepy",   "",                      0,  0, false},
        };

        int choice_idx = 0;
        if (hunger < 45 && (esp_random() % 100) < 45) {
            static const int kSnackIdx[] = {3, 4, 5};
            choice_idx = kSnackIdx[esp_random() % 3];
        } else {
            choice_idx = static_cast<int>(esp_random() % (sizeof(kActs) / sizeof(kActs[0])));
        }
        const AutoAct& act = kActs[choice_idx];
        int act_dur = 35 + static_cast<int>(esp_random() % 11);

        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            active_auto_remaining_sec_ = act_dur;
        }

        std::vector<std::string> spawned;
        {
            DisplayLockGuard lock(this);
            current_activity_ = act.name;
            if (act.roam) {
                main_target_x_ = static_cast<float>(static_cast<int>(esp_random() % 41) - 20);
            } else {
                main_target_x_ = 0.0f;
            }
            main_hop_ticks_ = 10;

            if (act.kitten_chance == 0) {
                DismissAutoKittensLocked();
            } else if ((esp_random() % 100) < static_cast<uint32_t>(act.kitten_chance)) {
                size_t cur_auto = 0;
                for (const auto& k : kittens_) {
                    if (k.auto_summoned) cur_auto++;
                }
                int want = 1 + static_cast<int>(esp_random() % static_cast<uint32_t>(act.max_auto));
                for (int i = static_cast<int>(cur_auto); i < want && kittens_.size() < kMaxKittens; ++i) {
                    std::string col = SpawnKittenLocked("random", true, act_dur);
                    if (!col.empty()) {
                        spawned.push_back(col);
                    }
                }
                ExciteAllKittensLocked(24);
            }
        }

        SetEmotionImmediate(act.emo);
        if (act.banner[0] != '\0') {
            std::string msg = act.banner;
            if (!spawned.empty()) {
                msg += " (+";
                msg += std::to_string(spawned.size());
                msg += "小猫)";
            }
            ShowNotification(msg, 2500);
        } else if (!spawned.empty()) {
            ShowNotification("小猫串门来玩啦 (+" + std::to_string(spawned.size()) + ")", 2500);
        }
    }

    void UpdateClockLocked() {
        if (clock_page_ == nullptr) {
            return;
        }
        time_t now = time(nullptr);
        struct tm tm_now {};
        localtime_r(&now, &tm_now);

        if (tm_now.tm_year >= 2025 - 1900) {
            static const char* kWeekdays[] = {"周日", "周一", "周二", "周三", "周四", "周五", "周六"};
            char date_buf[32];
            snprintf(date_buf, sizeof(date_buf), "%02d-%02d %s",
                     tm_now.tm_mon + 1, tm_now.tm_mday, kWeekdays[tm_now.tm_wday % 7]);
            lv_label_set_text(clock_date_label_, date_buf);

            char hm_buf[16];
            snprintf(hm_buf, sizeof(hm_buf), "%02d:%02d", tm_now.tm_hour, tm_now.tm_min);
            lv_label_set_text(clock_time_label_, hm_buf);

            char sec_buf[16];
            snprintf(sec_buf, sizeof(sec_buf), ":%02d", tm_now.tm_sec);
            lv_label_set_text(clock_sec_label_, sec_buf);
            lv_arc_set_value(clock_arc_, tm_now.tm_sec);
        } else {
            lv_label_set_text(clock_date_label_, "等待联网校时...");
            lv_label_set_text(clock_time_label_, "--:--");
            lv_label_set_text(clock_sec_label_, ":00");
            lv_arc_set_value(clock_arc_, 0);
        }

        std::string next_alarm;
        int level = 1;
        int pats = 0;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            next_alarm = state_.GetNextAlarmSummary();
            level = state_.pet().Level();
            pats = state_.pet().pats;
        }

        char sub_buf[64];
        if (pomodoro_running_) {
            snprintf(sub_buf, sizeof(sub_buf), "番茄 %02d:%02d",
                     pomodoro_remaining_sec_ / 60, pomodoro_remaining_sec_ % 60);
            lv_label_set_text(clock_sub_label_, sub_buf);
        } else if (!next_alarm.empty()) {
            lv_label_set_text(clock_sub_label_, Utf8Truncate(next_alarm, 30).c_str());
        } else if (night_mode_.load()) {
            snprintf(sub_buf, sizeof(sub_buf), "晚安模式 · Lv.%d", level);
            lv_label_set_text(clock_sub_label_, sub_buf);
        } else {
            snprintf(sub_buf, sizeof(sub_buf), "Lv.%d · 摸摸 x%d", level, pats);
            lv_label_set_text(clock_sub_label_, sub_buf);
        }
    }

    void UpdatePomodoroLocked() {
        if (pomodoro_page_ == nullptr) {
            return;
        }
        int mm = pomodoro_remaining_sec_ / 60;
        int ss = pomodoro_remaining_sec_ % 60;
        char time_buf[16];
        snprintf(time_buf, sizeof(time_buf), "%02d:%02d", mm, ss);
        lv_label_set_text(pomo_time_label_, time_buf);

        int total = pomodoro_preset_min_ * 60;
        int arc_val = (total > 0) ? (pomodoro_remaining_sec_ * 1000 / total) : 0;
        lv_arc_set_value(pomo_arc_, arc_val);

        if (pomodoro_finished_) {
            lv_label_set_text(pomo_status_label_, "时间到!");
            lv_label_set_text(pomo_hint_label_, "短按重新开始");
            lv_obj_set_style_arc_color(pomo_arc_, lv_color_hex(kDoneColorHex), LV_PART_INDICATOR);
        } else if (pomodoro_running_) {
            lv_label_set_text(pomo_status_label_, "专注中...");
            lv_label_set_text(pomo_hint_label_, "短按暂停 · 长按重置");
            lv_obj_set_style_arc_color(pomo_arc_, lv_color_hex(kAccentColorHex), LV_PART_INDICATOR);
        } else {
            lv_label_set_text(pomo_status_label_,
                              pomodoro_remaining_sec_ < total ? "已暂停" : "番茄专注");
            lv_label_set_text(pomo_hint_label_, "旋钮调分 · 按键启停");
            lv_obj_set_style_arc_color(pomo_arc_, lv_color_hex(kWarnColorHex), LV_PART_INDICATOR);
        }
    }

    void UpdateMemoLocked() {
        if (memo_page_ == nullptr) {
            return;
        }
        std::string alarm_summary;
        std::vector<DeskMemo> memos;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            alarm_summary = state_.GetNextAlarmSummary();
            memos = state_.GetMemosCopy();
        }
        if (alarm_summary.empty()) {
            lv_label_set_text(memo_alarm_label_, "暂无定时闹钟");
        } else {
            lv_label_set_text(memo_alarm_label_, Utf8Truncate(alarm_summary, 42).c_str());
        }
        if (memos.empty()) {
            lv_label_set_text(memo_body_label_, "暂无便签\n语音说: 帮我记一条便签");
        } else {
            std::string body;
            for (size_t i = 0; i < memos.size(); ++i) {
                if (i > 0) body += "\n";
                body += std::to_string(memos[i].id) + ". " + memos[i].text;
            }
            lv_label_set_text(memo_body_label_, body.c_str());
        }
    }

    void UpdateMusicLocked() {
        if (music_page_ == nullptr) {
            return;
        }
        XiaoAiMusicStatus st;
        bool polled = false;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            st = music_status_;
            polled = music_ever_polled_;
        }

        std::string status_text;
        std::string title_text;
        std::string time_text = "--:-- / --:--";
        std::string hint_text;
        int arc_val = 0;
        uint32_t arc_color = kMusicColorHex;

        if (!polled) {
            status_text = "小爱音乐";
            title_text = "正在同步...";
            hint_text = "连接备用机中...";
        } else if (!st.online) {
            status_text = "小爱音乐未连接";
            title_text = "备用机离线";
            hint_text = "检查 192.168.1.3:8090";
            arc_color = kOfflineColorHex;
        } else {
            title_text = st.cur_music.empty() ? "暂无播放" : st.cur_music;
            status_text = st.is_playing ? "播放中" : "已暂停";
            if (!st.cur_playlist.empty()) {
                status_text += " · " + st.cur_playlist;
            }
            status_text = Utf8Truncate(status_text, 28);
            if (st.duration > 0) {
                int off = std::clamp(st.offset, 0, st.duration);
                arc_val = std::clamp(off * 1000 / st.duration, 0, 1000);
                char buf[32];
                snprintf(buf, sizeof(buf), "%02d:%02d / %02d:%02d",
                         off / 60, off % 60, st.duration / 60, st.duration % 60);
                time_text = buf;
            }
            arc_color = st.is_playing ? kMusicColorHex : kWarnColorHex;
            hint_text = "语音点歌 · 双击切页";
        }

        lv_label_set_text(music_status_label_, status_text.c_str());
        if (title_text != last_music_title_) {
            lv_label_set_text(music_title_label_, title_text.c_str());
            last_music_title_ = title_text;
        }
        lv_label_set_text(music_time_label_, time_text.c_str());
        lv_label_set_text(music_hint_label_, hint_text.c_str());
        lv_arc_set_value(music_arc_, arc_val);
        lv_obj_set_style_arc_color(music_arc_, lv_color_hex(arc_color), LV_PART_INDICATOR);
    }

    void RefreshCurrentPageLocked() {
        auto page = current_page_.load();
        if (page == DeskPage::kClock) {
            UpdateClockLocked();
        } else if (page == DeskPage::kPomodoro) {
            UpdatePomodoroLocked();
        } else if (page == DeskPage::kMemo) {
            UpdateMemoLocked();
        } else if (page == DeskPage::kMusic) {
            UpdateMusicLocked();
        }
    }

    struct AlarmWakeupCtx {
        NekoDeskDisplay* display;
        std::string label;
    };

    static void AlarmWakeupHubTask(void* arg) {
        std::unique_ptr<AlarmWakeupCtx> ctx(static_cast<AlarmWakeupCtx*>(arg));
        XiaoAiMusicClient client;
        std::string brief;
        client.FetchMorningBrief(brief, 2000);
        client.TriggerAlarmWakeup(12, 2000);

        std::string clean_brief = SanitizeAlarmPromptLabel(brief, 180);
        std::string prompt = BuildAlarmWakePrompt(ctx->label);
        if (!clean_brief.empty()) {
            prompt += "，顺便播报今天：" + clean_brief;
            prompt = Utf8Truncate(prompt, 240);
        }

        NekoDeskDisplay* self = ctx->display;
        std::string label = ctx->label;
        Application::GetInstance().Schedule([self, label, prompt]() {
            self->TriggerAlarmPromptOnMainTask(label, prompt);
        });
        vTaskDelete(nullptr);
    }

    void TriggerAlarmPromptOnMainTask(const std::string& display_label, const std::string& prompt) {
        auto& app = Application::GetInstance();
        DeviceState state = app.GetDeviceState();
        if (state == kDeviceStateIdle || state == kDeviceStateNotifying) {
            {
                std::lock_guard<std::mutex> slock(state_mutex_);
                alarm_fallback_sec_ = 7;
                alarm_fallback_second_chime_sec_ = 0;
                alarm_tts_seen_ = false;
                alarm_fallback_label_ = display_label;
                pending_alarm_ttl_sec_ = 0;
            }
            app.WakeWordInvoke(prompt);
        } else {
            std::lock_guard<std::mutex> slock(state_mutex_);
            pending_alarm_prompt_ = prompt;
            pending_alarm_label_ = display_label;
            pending_alarm_ttl_sec_ = 60;
        }
    }

    void FireAlarmOnMainTask(const DeskAlarm& alarm) {
        auto& board = Board::GetInstance();
        std::string display_label = alarm.label.empty() ? "起床" : alarm.label;

        if (night_mode_.load()) {
            SetNightMode(false);
        } else {
            if (auto* bl = board.GetBacklight()) {
                if (bl->brightness() < 60) {
                    bl->SetBrightness(80, false);
                }
            }
            if (auto* codec = board.GetAudioCodec()) {
                if (codec->output_volume() < 55) {
                    codec->SetOutputVolume(65);
                }
            }
        }

        SetPage(DeskPage::kChat);
        SetEmotionImmediate("surprised", true);
        ShowNotification("闹钟: " + display_label, 6000);

        bool is_wakeup_alarm = !alarm.is_countdown ||
                               alarm.label.empty() ||
                               alarm.label.find("起床") != std::string::npos ||
                               alarm.label.find("早起") != std::string::npos ||
                               alarm.label.find("醒") != std::string::npos;

        if (!is_wakeup_alarm) {
            TriggerAlarmPromptOnMainTask(display_label, BuildAlarmWakePrompt(display_label));
            return;
        }

        auto* ctx = new AlarmWakeupCtx{this, display_label};
        if (xTaskCreate(AlarmWakeupHubTask, "alarm_hub", 6144, ctx, 2, nullptr) != pdPASS) {
            delete ctx;
            TriggerAlarmPromptOnMainTask(display_label, BuildAlarmWakePrompt(display_label));
        }
    }

    void DispatchPendingAlarmOnMainTask() {
        auto& app = Application::GetInstance();
        DeviceState state = app.GetDeviceState();
        if (state != kDeviceStateIdle && state != kDeviceStateNotifying) {
            return;
        }
        std::string prompt;
        std::string label;
        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            if (pending_alarm_ttl_sec_ <= 0 || pending_alarm_prompt_.empty()) {
                return;
            }
            prompt = std::move(pending_alarm_prompt_);
            label = std::move(pending_alarm_label_);
            pending_alarm_ttl_sec_ = 0;
            alarm_fallback_sec_ = 7;
            alarm_fallback_second_chime_sec_ = 0;
            alarm_tts_seen_ = false;
            alarm_fallback_label_ = label;
        }
        SetPage(DeskPage::kChat);
        SetEmotionImmediate("surprised", true);
        ShowNotification("闹钟: " + label, 6000);
        app.WakeWordInvoke(prompt);
    }

    void Tick1Hz() {
        auto& app = Application::GetInstance();
        DeviceState state = app.GetDeviceState();

        // Auto-return to Gemini Neko page ONLY on a fresh wake-up edge from non-active state,
        // and never override a page explicitly selected during the current voice session.
        bool was_active = IsVoiceActiveState(last_device_state_);
        bool is_active = IsVoiceActiveState(state);
        int64_t now_ms = esp_timer_get_time() / 1000;
        if (!is_active) {
            if (now_ms >= suppress_auto_chat_until_ms_) {
                suppress_auto_chat_return_ = false;
            }
        } else if (!was_active) {
            current_activity_ = "idle";
            main_target_x_ = 0.0f;
            if (!suppress_auto_chat_return_ && now_ms >= suppress_auto_chat_until_ms_ &&
                current_page_.load() != DeskPage::kChat) {
                current_page_.store(DeskPage::kChat);
                ApplyPageVisibilityLocked();
            }
        }
        last_device_state_ = state;

        if (pomodoro_running_ && pomodoro_remaining_sec_ > 0) {
            pomodoro_remaining_sec_--;
            if (pomodoro_remaining_sec_ == 0) {
                pomodoro_running_ = false;
                pomodoro_finished_ = true;
                app.Schedule([this]() {
                    Application::GetInstance().PlaySound(Lang::Sounds::OGG_SUCCESS);
                    SetEmotionImmediate("happy", true);
                    ShowNotification("番茄钟完成! 休息一下~", 5000);
                });
            }
        }

        if (current_page_.load() == DeskPage::kMusic) {
            {
                std::lock_guard<std::mutex> slock(state_mutex_);
                if (music_status_.online && music_status_.is_playing &&
                    music_status_.duration > 0 &&
                    music_status_.offset < music_status_.duration) {
                    music_status_.offset++;
                }
            }
            int cd = music_poll_countdown_.fetch_sub(1);
            if (cd <= 1) {
                music_poll_countdown_.store(5);
                StartMusicPollAsync();
            }
        }

        // Count down time-limited mini kittens (already holding LVGL lock)
        bool trigger_expire_kittens = false;
        for (auto& k : kittens_) {
            if (k.ttl_sec > 0) {
                k.ttl_sec--;
                if (k.ttl_sec == 0) {
                    trigger_expire_kittens = true;
                }
            }
        }

        std::vector<DeskAlarm> fired;
        bool alarms_dirty = false;
        bool pet_dirty = false;
        bool dispatch_pending = false;
        bool trigger_fallback_1 = false;
        bool trigger_fallback_2 = false;
        bool trigger_restore_kittens = false;
        bool trigger_auto_pet = false;
        bool trigger_end_activity = false;
        bool do_roam_nudge = false;
        std::string fallback_label;

        {
            std::lock_guard<std::mutex> slock(state_mutex_);
            state_.TickAlarms1Hz(fired, alarms_dirty);
            state_.TickPetDecay1Hz(pet_dirty);

            if (!kittens_restored_ && !restore_scheduled_ && !pending_restore_kittens_.empty()) {
                restore_scheduled_ = true;
                trigger_restore_kittens = true;
            }

            if (state == kDeviceStateSpeaking) {
                alarm_tts_seen_ = true;
                alarm_fallback_sec_ = 0;
                alarm_fallback_second_chime_sec_ = 0;
            }
            if (pending_alarm_ttl_sec_ > 0) {
                pending_alarm_ttl_sec_--;
                if (state == kDeviceStateIdle || state == kDeviceStateNotifying) {
                    dispatch_pending = true;
                }
            }
            if (alarm_fallback_sec_ > 0) {
                alarm_fallback_sec_--;
                if (alarm_fallback_sec_ == 0 && !alarm_tts_seen_) {
                    trigger_fallback_1 = true;
                    fallback_label = alarm_fallback_label_;
                    alarm_fallback_second_chime_sec_ = 3;
                }
            } else if (alarm_fallback_second_chime_sec_ > 0) {
                alarm_fallback_second_chime_sec_--;
                if (alarm_fallback_second_chime_sec_ == 0 && !alarm_tts_seen_) {
                    trigger_fallback_2 = true;
                }
            }

            if (state != kDeviceStateIdle || current_page_.load() != DeskPage::kChat ||
                night_mode_.load()) {
                idle_sec_ = 0;
                if (state != kDeviceStateIdle) {
                    activity_lock_sec_ = 0;
                    active_auto_remaining_sec_ = 0;
                }
            } else if (activity_lock_sec_ > 0) {
                activity_lock_sec_--;
                if (activity_lock_sec_ == 0) {
                    trigger_end_activity = true;
                }
            } else if (active_auto_remaining_sec_ > 0) {
                active_auto_remaining_sec_--;
                if (active_auto_remaining_sec_ == 0) {
                    trigger_end_activity = true;
                }
            } else {
                idle_sec_++;
                if (idle_sec_ > 0 && idle_sec_ % 50 == 0) {
                    do_roam_nudge = true;
                }
                if (idle_sec_ >= next_auto_action_sec_) {
                    idle_sec_ = 0;
                    next_auto_action_sec_ = kAutoActionIntervalSec;
                    trigger_auto_pet = true;
                }
            }
        }

        if (do_roam_nudge && current_activity_ == "idle") {
            main_target_x_ = static_cast<float>(static_cast<int>(esp_random() % 41) - 20);
        }

        if (alarms_dirty || pet_dirty || !fired.empty()) {
            app.Schedule([this, alarms_dirty, pet_dirty, fired = std::move(fired)]() {
                if (alarms_dirty || pet_dirty) {
                    std::lock_guard<std::mutex> slock(state_mutex_);
                    if (alarms_dirty) {
                        state_.SaveAlarmsToNvs();
                    }
                    if (pet_dirty) {
                        state_.SavePetToNvs();
                    }
                }
                for (const auto& alarm : fired) {
                    FireAlarmOnMainTask(alarm);
                }
            });
        }
        if (trigger_restore_kittens) {
            app.Schedule([this]() { RestoreSavedKittensOnMainTask(); });
        }
        if (trigger_expire_kittens) {
            app.Schedule([this]() { ExpireKittensOnMainTask(); });
        }
        if (trigger_end_activity) {
            app.Schedule([this]() { EndActivityOnMainTask(); });
        }
        if (trigger_auto_pet) {
            app.Schedule([this]() { RunAutonomousPetStepOnMainTask(); });
        }
        if (dispatch_pending) {
            app.Schedule([this]() { DispatchPendingAlarmOnMainTask(); });
        }
        if (trigger_fallback_1) {
            app.Schedule([this, fallback_label]() {
                Application::GetInstance().PlaySound(Lang::Sounds::OGG_SUCCESS);
                ShowNotification("离线闹钟: " + fallback_label, 6000);
            });
        }
        if (trigger_fallback_2) {
            app.Schedule([]() {
                Application::GetInstance().PlaySound(Lang::Sounds::OGG_SUCCESS);
            });
        }

        RefreshCurrentPageLocked();
    }
};
