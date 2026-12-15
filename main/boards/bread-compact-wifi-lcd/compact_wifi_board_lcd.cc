#include "wifi_board.h"
#include "codecs/no_audio_codec.h"
#include "neko_desk_display.h"
#include "system_reset.h"
#include "application.h"
#include "button.h"
#include "knob.h"
#include "config.h"
#include "mcp_server.h"
#include "led/single_led.h"
#include "assets/lang_config.h"
#include "lvgl_theme.h"
#include "settings.h"
#include "xiaoai_music_client.h"
#include "neko_led_ring.h"
#include "neko_gimbal.h"
#include "neko_chassis.h"
#include "neko_led_web.h"

#include <memory>
#include <string>
#include <esp_log.h>
#include <driver/i2c_master.h>
#include <esp_lcd_panel_vendor.h>
#include <esp_lcd_panel_io.h>
#include <esp_lcd_panel_ops.h>
#include <driver/spi_common.h>

#if defined(LCD_TYPE_ILI9341_SERIAL)
#include "esp_lcd_ili9341.h"
#endif

#if defined(LCD_TYPE_GC9A01_SERIAL)
#include "esp_lcd_gc9a01.h"
static const gc9a01_lcd_init_cmd_t gc9107_lcd_init_cmds[] = {
    //  {cmd, { data }, data_size, delay_ms}
    {0xfe, (uint8_t[]){0x00}, 0, 0},
    {0xef, (uint8_t[]){0x00}, 0, 0},
    {0xb0, (uint8_t[]){0xc0}, 1, 0},
    {0xb1, (uint8_t[]){0x80}, 1, 0},
    {0xb2, (uint8_t[]){0x27}, 1, 0},
    {0xb3, (uint8_t[]){0x13}, 1, 0},
    {0xb6, (uint8_t[]){0x19}, 1, 0},
    {0xb7, (uint8_t[]){0x05}, 1, 0},
    {0xac, (uint8_t[]){0xc8}, 1, 0},
    {0xab, (uint8_t[]){0x0f}, 1, 0},
    {0x3a, (uint8_t[]){0x05}, 1, 0},
    {0xb4, (uint8_t[]){0x04}, 1, 0},
    {0xa8, (uint8_t[]){0x08}, 1, 0},
    {0xb8, (uint8_t[]){0x08}, 1, 0},
    {0xea, (uint8_t[]){0x02}, 1, 0},
    {0xe8, (uint8_t[]){0x2A}, 1, 0},
    {0xe9, (uint8_t[]){0x47}, 1, 0},
    {0xe7, (uint8_t[]){0x5f}, 1, 0},
    {0xc6, (uint8_t[]){0x21}, 1, 0},
    {0xc7, (uint8_t[]){0x15}, 1, 0},
    {0xf0,
    (uint8_t[]){0x1D, 0x38, 0x09, 0x4D, 0x92, 0x2F, 0x35, 0x52, 0x1E, 0x0C,
                0x04, 0x12, 0x14, 0x1f},
    14, 0},
    {0xf1,
    (uint8_t[]){0x16, 0x40, 0x1C, 0x54, 0xA9, 0x2D, 0x2E, 0x56, 0x10, 0x0D,
                0x0C, 0x1A, 0x14, 0x1E},
    14, 0},
    {0xf4, (uint8_t[]){0x00, 0x00, 0xFF}, 3, 0},
    {0xba, (uint8_t[]){0xFF, 0xFF}, 2, 0},
};
#endif
 
#define TAG "CompactWifiBoardLCD"

class CompactWifiBoardLCD : public WifiBoard {
private:
 
    Button boot_button_;
    Button ec11_button_;
    std::unique_ptr<Knob> knob_;
    NekoDeskDisplay* display_;
    XiaoAiMusicClient xiaoai_music_;
    NekoLedRing led_ring_{LED_RING_GPIO};
    NekoGimbal gimbal_{SERVO_PAN_GPIO, SERVO_TILT_GPIO};
    NekoChassis chassis_{CHASSIS_I2C_SDA_GPIO, CHASSIS_I2C_SCL_GPIO, CHASSIS_PCA9685_ADDR};
    NekoLedWebServer led_web_{led_ring_};

    void AdjustVolume(int delta) {
        auto codec = GetAudioCodec();
        int volume = codec->output_volume() + delta;
        if (volume > 100) {
            volume = 100;
        } else if (volume < 0) {
            volume = 0;
        }
        codec->SetOutputVolume(volume);
        GetDisplay()->ShowNotification(std::string(Lang::Strings::VOLUME) + std::to_string(volume));
    }

    void InitializeSpi() {
        spi_bus_config_t buscfg = {};
        buscfg.mosi_io_num = DISPLAY_MOSI_PIN;
        buscfg.miso_io_num = GPIO_NUM_NC;
        buscfg.sclk_io_num = DISPLAY_CLK_PIN;
        buscfg.quadwp_io_num = GPIO_NUM_NC;
        buscfg.quadhd_io_num = GPIO_NUM_NC;
        buscfg.max_transfer_sz = DISPLAY_WIDTH * DISPLAY_HEIGHT * sizeof(uint16_t);
        ESP_ERROR_CHECK(spi_bus_initialize(SPI3_HOST, &buscfg, SPI_DMA_CH_AUTO));
    }

    void InitializeLcdDisplay() {
        esp_lcd_panel_io_handle_t panel_io = nullptr;
        esp_lcd_panel_handle_t panel = nullptr;
        // 液晶屏控制IO初始化
        ESP_LOGD(TAG, "Install panel IO");
        esp_lcd_panel_io_spi_config_t io_config = {};
        io_config.cs_gpio_num = DISPLAY_CS_PIN;
        io_config.dc_gpio_num = DISPLAY_DC_PIN;
        io_config.spi_mode = DISPLAY_SPI_MODE;
        // 30cm 硅胶杜邦线走云台时 40MHz 易信号畸变，降至 16MHz 兼顾流畅度与抗干扰
        io_config.pclk_hz = 16 * 1000 * 1000;
        io_config.trans_queue_depth = 10;
        io_config.lcd_cmd_bits = 8;
        io_config.lcd_param_bits = 8;
        ESP_ERROR_CHECK(esp_lcd_new_panel_io_spi(SPI3_HOST, &io_config, &panel_io));

        // 初始化液晶屏驱动芯片
        ESP_LOGD(TAG, "Install LCD driver");
        esp_lcd_panel_dev_config_t panel_config = {};
        panel_config.reset_gpio_num = DISPLAY_RST_PIN;
        panel_config.rgb_ele_order = DISPLAY_RGB_ORDER;
        panel_config.bits_per_pixel = 16;
#if defined(LCD_TYPE_ILI9341_SERIAL)
        ESP_ERROR_CHECK(esp_lcd_new_panel_ili9341(panel_io, &panel_config, &panel));
#elif defined(LCD_TYPE_GC9A01_SERIAL)
        ESP_ERROR_CHECK(esp_lcd_new_panel_gc9a01(panel_io, &panel_config, &panel));
        gc9a01_vendor_config_t gc9107_vendor_config = {
            .init_cmds = gc9107_lcd_init_cmds,
            .init_cmds_size = sizeof(gc9107_lcd_init_cmds) / sizeof(gc9a01_lcd_init_cmd_t),
        };        
#else
        ESP_ERROR_CHECK(esp_lcd_new_panel_st7789(panel_io, &panel_config, &panel));
#endif
        
        esp_lcd_panel_reset(panel);

        esp_lcd_panel_init(panel);
        esp_lcd_panel_invert_color(panel, DISPLAY_INVERT_COLOR);
        esp_lcd_panel_swap_xy(panel, DISPLAY_SWAP_XY);
        esp_lcd_panel_mirror(panel, DISPLAY_MIRROR_X, DISPLAY_MIRROR_Y);
#ifdef  LCD_TYPE_GC9A01_SERIAL
        panel_config.vendor_config = &gc9107_vendor_config;
#endif
        display_ = new NekoDeskDisplay(panel_io, panel,
                                       DISPLAY_WIDTH, DISPLAY_HEIGHT, DISPLAY_OFFSET_X, DISPLAY_OFFSET_Y,
                                       DISPLAY_MIRROR_X, DISPLAY_MIRROR_Y, DISPLAY_SWAP_XY);
    }

    void InitializeButtons() {
        boot_button_.OnClick([this]() {
            auto& app = Application::GetInstance();
            if (app.GetDeviceState() == kDeviceStateStarting) {
                EnterWifiConfigMode();
                return;
            }
            app.ToggleChatState();
        });

        ec11_button_.OnClick([this]() {
            auto& app = Application::GetInstance();
            if (app.GetDeviceState() == kDeviceStateStarting) {
                EnterWifiConfigMode();
                return;
            }
            if (display_->GetPage() == DeskPage::kPomodoro) {
                display_->TogglePomodoro();
                app.Schedule([]() { Application::GetInstance().PlaySound(Lang::Sounds::OGG_POPUP); });
                return;
            }
            if (display_->GetPage() == DeskPage::kClock || display_->GetPage() == DeskPage::kMemo ||
                display_->GetPage() == DeskPage::kMusic) {
                if (display_->IsNightMode()) {
                    display_->SetNightMode(false);
                } else {
                    display_->SetPage(DeskPage::kChat);
                }
            }
            app.ToggleChatState();
        });

        ec11_button_.OnDoubleClick([this]() {
            const char* page_name = display_->NextPage();
            if (display_->GetPage() == DeskPage::kChat) {
                display_->ShowNotification(std::string("页面: ") + page_name);
            }
            Application::GetInstance().Schedule([]() {
                Application::GetInstance().PlaySound(Lang::Sounds::OGG_POPUP);
            });
        });

        ec11_button_.OnLongPress([this]() {
            DeskPage page = display_->GetPage();
            if (page == DeskPage::kPomodoro) {
                display_->ResetPomodoro();
                Application::GetInstance().Schedule([]() {
                    Application::GetInstance().PlaySound(Lang::Sounds::OGG_POPUP);
                });
            } else if (page == DeskPage::kClock) {
                auto& theme_mgr = LvglThemeManager::GetInstance();
                auto* cur = display_->GetTheme();
                const char* next_name = (cur != nullptr && cur->name() == "dark") ? "light" : "dark";
                if (auto* next_theme = theme_mgr.GetTheme(next_name)) {
                    display_->SetTheme(next_theme);
                    Settings settings("display", true);
                    settings.SetString("theme", next_name);
                }
                Application::GetInstance().Schedule([]() {
                    Application::GetInstance().PlaySound(Lang::Sounds::OGG_POPUP);
                });
            } else {
                display_->PatNeko();
            }
        });

        knob_ = std::make_unique<Knob>(ENCODER_A_GPIO, ENCODER_B_GPIO);
        knob_->OnRotate([this](bool direction) {
            DeskPage page = display_->GetPage();
            if (page == DeskPage::kPomodoro) {
                auto status = display_->GetPomodoroStatusJson();
                if (status.find("\"running\":false") != std::string::npos) {
                    display_->AdjustPomodoroMinutes(direction ? 1 : -1);
                } else {
                    AdjustVolume(direction ? 5 : -5);
                }
            } else if (page == DeskPage::kClock) {
                if (auto* bl = GetBacklight()) {
                    display_->ClearNightModeFlag();
                    int b = static_cast<int>(bl->brightness()) + (direction ? 10 : -10);
                    if (b > 100) b = 100;
                    if (b < 10) b = 10;
                    bl->SetBrightness(static_cast<uint8_t>(b), true);
                    display_->ShowNotification(std::string("亮度 ") + std::to_string(b) + "%");
                }
            } else {
                AdjustVolume(direction ? 5 : -5);
            }
        });
    }

    // 物联网初始化，添加对 AI 可见设备
    void InitializeTools() {
        auto& mcp_server = McpServer::GetInstance();

        mcp_server.AddTool(
            "self.desk.switch_page",
            "Switch desk display page between 'chat' (AI catgirl), 'clock' (big clock), 'pomodoro' (focus timer), 'memo' (sticky notes & alarms), and 'music' (XiaoAi music progress ring).",
            PropertyList({Property("page", kPropertyTypeString)}),
            [this](const PropertyList& properties) -> ReturnValue {
                const auto& page = properties["page"].value<std::string>();
                if (page == "chat") {
                    display_->SetPage(DeskPage::kChat);
                } else if (page == "clock") {
                    display_->SetPage(DeskPage::kClock);
                } else if (page == "pomodoro") {
                    display_->SetPage(DeskPage::kPomodoro);
                } else if (page == "memo") {
                    display_->SetPage(DeskPage::kMemo);
                } else if (page == "music") {
                    display_->SetPage(DeskPage::kMusic);
                } else {
                    return std::string("{\"error\":\"page must be chat, clock, pomodoro, memo, or music\"}");
                }
                return std::string("{\"page\":\"") + page + "\"}";
            });

        mcp_server.AddTool(
            "self.pomodoro.start",
            "Start a Pomodoro focus countdown timer in minutes (1 to 90, default 25) and switch to the Pomodoro page.",
            PropertyList({Property("minutes", kPropertyTypeInteger, 25, 1, 90)}),
            [this](const PropertyList& properties) -> ReturnValue {
                int minutes = properties["minutes"].value<int>();
                display_->StartPomodoro(minutes);
                return display_->GetPomodoroStatusJson();
            });

        mcp_server.AddTool(
            "self.pomodoro.stop",
            "Pause/stop the currently running Pomodoro focus timer.",
            PropertyList(),
            [this](const PropertyList& properties) -> ReturnValue {
                display_->StopPomodoro();
                return display_->GetPomodoroStatusJson();
            });

        mcp_server.AddTool(
            "self.pomodoro.get_status",
            "Get current Pomodoro timer state (running, finished, preset_minutes, remaining_seconds).",
            PropertyList(),
            [this](const PropertyList& properties) -> ReturnValue {
                return display_->GetPomodoroStatusJson();
            });

        mcp_server.AddTool(
            "self.neko.pat",
            "Pat/pet the Gemini Neko desktop pet on screen, triggering a happy or XD animation, sound effect, and boosting affection and mood.",
            PropertyList(),
            [this](const PropertyList& properties) -> ReturnValue {
                return display_->PatNekoJson();
            });

        mcp_server.AddTool(
            "self.alarm.set",
            "Set a daily or one-shot wall-clock alarm (HH:MM, 24-hour). When the alarm rings, the AI catgirl will actively speak out loud to wake up or remind the user.",
            PropertyList({Property("hour", kPropertyTypeInteger, 0, 23),
                          Property("minute", kPropertyTypeInteger, 0, 59),
                          Property("label", kPropertyTypeString, std::string("起床")),
                          Property("repeat_daily", kPropertyTypeBoolean, false)}),
            [this](const PropertyList& properties) -> ReturnValue {
                int hour = properties["hour"].value<int>();
                int minute = properties["minute"].value<int>();
                const auto& label = properties["label"].value<std::string>();
                bool repeat_daily = properties["repeat_daily"].value<bool>();
                return display_->SetWallAlarm(hour, minute, label, repeat_daily);
            });

        mcp_server.AddTool(
            "self.alarm.set_countdown",
            "Set a countdown alarm or reminder in seconds (5 to 86400; convert minutes to seconds, e.g. 5 min = 300). When time is up, the AI catgirl actively speaks out loud to remind or wake the user.",
            PropertyList({Property("seconds", kPropertyTypeInteger, 5, 86400),
                          Property("label", kPropertyTypeString, std::string("提醒"))}),
            [this](const PropertyList& properties) -> ReturnValue {
                int seconds = properties["seconds"].value<int>();
                const auto& label = properties["label"].value<std::string>();
                return display_->SetCountdownAlarm(seconds, label);
            });

        mcp_server.AddTool(
            "self.alarm.manage",
            "Manage alarms and check current device local time. action: 'list', 'delete' (requires id), or 'clear_all'.",
            PropertyList({Property("action", kPropertyTypeString, std::string("list")),
                          Property("id", kPropertyTypeInteger, 0, 0, 9999)}),
            [this](const PropertyList& properties) -> ReturnValue {
                const auto& action = properties["action"].value<std::string>();
                int id = properties["id"].value<int>();
                return display_->ManageAlarms(action, id);
            });

        mcp_server.AddTool(
            "self.memo.manage",
            "Manage persistent on-screen sticky notes saved on the device (max 3). action: 'add' (requires text), 'list', 'delete' (requires id), or 'clear_all'.",
            PropertyList({Property("action", kPropertyTypeString, std::string("list")),
                          Property("text", kPropertyTypeString, std::string("")),
                          Property("id", kPropertyTypeInteger, 0, 0, 9999)}),
            [this](const PropertyList& properties) -> ReturnValue {
                const auto& action = properties["action"].value<std::string>();
                const auto& text = properties["text"].value<std::string>();
                int id = properties["id"].value<int>();
                return display_->ManageMemos(action, text, id);
            });

        mcp_server.AddTool(
            "self.neko.feed",
            "Feed the Gemini Neko desktop pet (e.g. '小鱼干', '草莓蛋糕', '猫条') to play the eating animation and boost affection, hunger, and mood.",
            PropertyList({Property("food", kPropertyTypeString, std::string("小鱼干"))}),
            [this](const PropertyList& properties) -> ReturnValue {
                const auto& food = properties["food"].value<std::string>();
                return display_->FeedNeko(food);
            });

        mcp_server.AddTool(
            "self.neko.status",
            "Get Gemini Neko desktop pet stats (affection, level, title, hunger, mood, pats, feeds).",
            PropertyList(),
            [this](const PropertyList& properties) -> ReturnValue {
                return display_->GetNekoStatusJson();
            });

        mcp_server.AddTool(
            "self.neko.emote",
            "Show a specific Gemini Neko animated expression or activity on screen and optionally display a short banner message. emotion: neutral, happy, loving, laughing, delicious, surprised, sad, sleepy, eat_fish, eat_cake, milktea, workout, anime, gaming, music, stretch.",
            PropertyList({Property("emotion", kPropertyTypeString),
                          Property("message", kPropertyTypeString, std::string(""))}),
            [this](const PropertyList& properties) -> ReturnValue {
                const auto& emotion = properties["emotion"].value<std::string>();
                const auto& message = properties["message"].value<std::string>();
                return display_->TriggerNekoEmote(emotion, message);
            });

        mcp_server.AddTool(
            "self.neko.activity",
            "Make the Gemini Neko desktop pet perform a fun activity on screen (optionally summoning mini kittens to join). activity: 'eat_fish', 'eat_cake', 'milktea', 'workout', 'anime', 'gaming', 'music', 'stretch', 'sleepy', 'idle', or 'auto' (resume free wandering).",
            PropertyList({Property("activity", kPropertyTypeString),
                          Property("with_kittens", kPropertyTypeBoolean, false),
                          Property("duration_sec", kPropertyTypeInteger, 40, 10, 300)}),
            [this](const PropertyList& properties) -> ReturnValue {
                const auto& activity = properties["activity"].value<std::string>();
                bool with_kittens = properties["with_kittens"].value<bool>();
                int duration_sec = properties["duration_sec"].value<int>();
                return display_->StartActivity(activity, with_kittens, duration_sec);
            });

        mcp_server.AddTool(
            "self.neko.kittens",
            "Summon, list, or dismiss smaller differently-colored mini kittens on screen (up to 4 at once). Summoned kittens stay for duration_sec (default 180s = 3 min, set 0 to stay permanently). action: 'summon', 'dismiss_one', 'dismiss_all', or 'list'. count: 1-4. color: 'random', 'sakura', 'mint', 'orange', 'sky', 'cream', or 'hetero'.",
            PropertyList({Property("action", kPropertyTypeString, std::string("summon")),
                          Property("count", kPropertyTypeInteger, 1, 1, 4),
                          Property("color", kPropertyTypeString, std::string("random")),
                          Property("duration_sec", kPropertyTypeInteger, 180, 0, 3600)}),
            [this](const PropertyList& properties) -> ReturnValue {
                const auto& action = properties["action"].value<std::string>();
                int count = properties["count"].value<int>();
                const auto& color = properties["color"].value<std::string>();
                int duration_sec = properties["duration_sec"].value<int>();
                return display_->ManageKittens(action, count, color, duration_sec);
            });

        mcp_server.AddTool(
            "self.desk.night_mode",
            "Toggle Goodnight / Wakeup mode. enabled=true turns off screen backlight (0%), lowers volume, switches to dark clock and stops XiaoAi playback (no music); enabled=false restores brightness and volume and wakes up the catgirl.",
            PropertyList({Property("enabled", kPropertyTypeBoolean)}),
            [this](const PropertyList& properties) -> ReturnValue {
                bool enabled = properties["enabled"].value<bool>();
                return display_->SetNightMode(enabled);
            });

        mcp_server.AddTool(
            "self.xiaoai.music",
            "Control the XiaoAi smart speaker (小爱音箱) via cloud XiaoMusic server to play songs, play playlists, skip tracks, stop playback, change play mode, adjust XiaoAi volume (respecting user-configured safety limit, default 15, adjustable 1-100 on :8080 web UI), check currently playing song, or list playlists. Use this whenever the user asks to play music/songs on XiaoAi or asks XiaoAi to play a song. action: 'play' (query=song name, auto-searches local & Bilibili), 'play_playlist' (query=playlist name), 'next', 'prev', 'stop', 'resume', 'mode' (query=单曲循环/全部循环/随机播放/顺序播放), 'volume' (volume=1-100), 'status', 'list_playlists', or 'set_server' (query=server URL).",
            PropertyList({Property("action", kPropertyTypeString),
                          Property("query", kPropertyTypeString, std::string("")),
                          Property("volume", kPropertyTypeInteger, -1, -1, 100)}),
            [this](const PropertyList& properties) -> ReturnValue {
                const auto& action = properties["action"].value<std::string>();
                const auto& query = properties["query"].value<std::string>();
                int volume = properties["volume"].value<int>();
                std::string toast;
                std::string result = xiaoai_music_.Execute(action, query, volume, toast);
                display_->TriggerMusicPollSoon();
                if (!toast.empty()) {
                    display_->ShowNotification(toast, 3500);
                }
                return result;
            });

        mcp_server.AddTool(
            "self.led_ring.control",
            "Control the 9-LED WS2812B circular ambient light ring on GPIO 9 (power on/off, effect mode, color, brightness 0-100, speed 1-100, solder test, or query status & web UI URL). action: 'set', 'on', 'off', 'test', or 'status'. mode: 'rainbow', 'breathe', 'solid', 'chase', 'sparkle', 'aurora', 'follow_ai', or 'custom'. color: hex like '#ff69b4' or name (pink/sakura/red/orange/warm/yellow/green/mint/cyan/blue/purple/white).",
            PropertyList({Property("action", kPropertyTypeString, std::string("set")),
                          Property("mode", kPropertyTypeString, std::string("")),
                          Property("color", kPropertyTypeString, std::string("")),
                          Property("brightness", kPropertyTypeInteger, -1, -1, 100),
                          Property("speed", kPropertyTypeInteger, -1, -1, 100)}),
            [this](const PropertyList& properties) -> ReturnValue {
                const auto& action = properties["action"].value<std::string>();
                const auto& mode = properties["mode"].value<std::string>();
                const auto& color = properties["color"].value<std::string>();
                int brightness = properties["brightness"].value<int>();
                int speed = properties["speed"].value<int>();
                std::string res = led_ring_.ControlFromMcp(action, mode, color, brightness, speed);
                std::string url = led_web_.GetUrl();
                if (!url.empty() && !res.empty() && res.back() == '}') {
                    res.pop_back();
                    res += ",\"web_url\":\"" + url + "\"}";
                }
                return res;
            });

        mcp_server.AddTool(
            "self.gimbal.control",
            "Control the 2-DOF MG90S servo head gimbal (PAN on GPIO 17: 15-165 deg, TILT on GPIO 18: 45-140 deg, 90=center). Use whenever the user asks the catgirl to turn her head, nod, shake head, look left/right/up/down, act cute/curious, scan around, center/reset head, or relax servos. action: 'nod', 'shake', 'look_left', 'look_right', 'look_up', 'look_down', 'curious', 'scan', 'center', 'relax', 'move' (use pan/tilt angles), or 'status'.",
            PropertyList({Property("action", kPropertyTypeString, std::string("nod")),
                          Property("pan", kPropertyTypeInteger, -1, -1, 180),
                          Property("tilt", kPropertyTypeInteger, -1, -1, 180)}),
            [this](const PropertyList& properties) -> ReturnValue {
                const auto& action = properties["action"].value<std::string>();
                int pan = properties["pan"].value<int>();
                int tilt = properties["tilt"].value<int>();
                return gimbal_.ControlFromMcp(action, pan, tilt);
            });

        mcp_server.AddTool(
            "self.chassis.control",
            "Control the 4WD N20 robot car chassis via PCA9685 (I2C 0x40 on GPIO8/38) + TB6612FNG. Use whenever the user asks the robot car to move forward/backward, turn left/right, spin around, dance/wiggle, test wheels, stop, or check chassis status. action: 'forward', 'backward', 'left', 'right', 'spin_left', 'spin_right', 'wiggle', 'dance', 'stop', 'test_left', 'test_right', 'reprobe', or 'status'. speed: 25-100 (optional, -1 uses default max speed). duration_ms: 150-5000 (optional, -1 uses default).",
            PropertyList({Property("action", kPropertyTypeString, std::string("forward")),
                          Property("speed", kPropertyTypeInteger, -1, -1, 100),
                          Property("duration_ms", kPropertyTypeInteger, -1, -1, 5000)}),
            [this](const PropertyList& properties) -> ReturnValue {
                const auto& action = properties["action"].value<std::string>();
                int speed = properties["speed"].value<int>();
                int duration_ms = properties["duration_ms"].value<int>();
                return chassis_.ControlFromMcp(action, speed, duration_ms);
            });
    }

public:
    CompactWifiBoardLCD() :
        boot_button_(BOOT_BUTTON_GPIO),
        ec11_button_(ENCODER_KEY_GPIO) {
        InitializeSpi();
        InitializeLcdDisplay();
        led_ring_.Initialize();
        gimbal_.Initialize();
        chassis_.Initialize();
        led_web_.AttachDesk(display_, &xiaoai_music_, &gimbal_, &chassis_);
        display_->SetNightModeCallback([this](bool night) {
            led_ring_.SetNightSuppressed(night);
        });
        InitializeButtons();
        InitializeTools();
        if (DISPLAY_BACKLIGHT_PIN != GPIO_NUM_NC) {
            GetBacklight()->RestoreBrightness();
        }
    }

    virtual void StartNetwork() override {
        WifiBoard::StartNetwork();
        led_web_.StartWhenWifiReady([this](const std::string& url) {
            if (display_ != nullptr) {
                display_->ShowNotification("星瞳控制台 " + url, 5000);
            }
            auto* url_copy = new std::string(url);
            xTaskCreate(
                [](void* arg) {
                    std::unique_ptr<std::string> u(static_cast<std::string*>(arg));
                    XiaoAiMusicClient xm;
                    xm.ReportEsp32WebUrl(*u, 5000);
                    vTaskDelete(nullptr);
                },
                "neko_checkin", 4096, url_copy, 2, nullptr);
        });
    }

    virtual Led* GetLed() override {
        static SingleLed led(BUILTIN_LED_GPIO);
        return &led;
    }

    virtual AudioCodec* GetAudioCodec() override {
#ifdef AUDIO_I2S_METHOD_SIMPLEX
        static NoAudioCodecSimplex audio_codec(AUDIO_INPUT_SAMPLE_RATE, AUDIO_OUTPUT_SAMPLE_RATE,
            AUDIO_I2S_SPK_GPIO_BCLK, AUDIO_I2S_SPK_GPIO_LRCK, AUDIO_I2S_SPK_GPIO_DOUT, I2S_STD_SLOT_BOTH,
            AUDIO_I2S_MIC_GPIO_SCK, AUDIO_I2S_MIC_GPIO_WS, AUDIO_I2S_MIC_GPIO_DIN, I2S_STD_SLOT_LEFT);
#else
        static NoAudioCodecDuplex audio_codec(AUDIO_INPUT_SAMPLE_RATE, AUDIO_OUTPUT_SAMPLE_RATE,
            AUDIO_I2S_GPIO_BCLK, AUDIO_I2S_GPIO_WS, AUDIO_I2S_GPIO_DOUT, AUDIO_I2S_GPIO_DIN);
#endif
        return &audio_codec;
    }

    virtual Display* GetDisplay() override {
        return display_;
    }

    virtual Backlight* GetBacklight() override {
        if (DISPLAY_BACKLIGHT_PIN != GPIO_NUM_NC) {
            static PwmBacklight backlight(DISPLAY_BACKLIGHT_PIN, DISPLAY_BACKLIGHT_OUTPUT_INVERT);
            return &backlight;
        }
        return nullptr;
    }
};

DECLARE_BOARD(CompactWifiBoardLCD);
