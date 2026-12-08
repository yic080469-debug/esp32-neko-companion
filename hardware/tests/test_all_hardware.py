from machine import Pin, SPI, I2S
import math
import struct
import time

# ==============================================================================
# Pin Definitions (matching ESP32-S3-N16R8 wiring)
# ==============================================================================
LCD_SCK = 21
LCD_MOSI = 47
LCD_RST = 45
LCD_DC = 40
LCD_CS = 41
LCD_BL = 42

AMP_SCK = 15   # BCLK
AMP_WS = 16    # LRC
AMP_SD = 7     # DIN

MIC_SCK = 5    # SCK
MIC_WS = 4     # WS
MIC_SD = 6     # SD

EC11_S1 = 10
EC11_S2 = 11
EC11_KEY = 12

WIDTH = 240
HEIGHT = 240
BG_COLOR = 0x0842
BAR_BG = 0x10A4

EYE_COLORS = [
    0x3DFB,  # Cyan
    0x37EA,  # Mint Green
    0xFD20,  # Amber Gold
    0xF9B6,  # Coral Pink
    0xC3DF,  # Lavender Purple
    0x5DDF,  # Sky Blue
]


class ST7789:
    def __init__(self, spi, dc, rst, cs, bl):
        self.spi = spi
        self.dc = dc
        self.rst = rst
        self.cs = cs
        self.bl = bl
        self.buf = bytearray(4096)
        self.init_display()

    def write_cmd(self, cmd):
        self.cs.value(0)
        self.dc.value(0)
        self.spi.write(bytes([cmd]))
        self.cs.value(1)

    def write_data(self, data):
        self.cs.value(0)
        self.dc.value(1)
        self.spi.write(data)
        self.cs.value(1)

    def init_display(self):
        self.bl.value(0)
        self.cs.value(1)
        self.rst.value(0)
        time.sleep_ms(60)
        self.rst.value(1)
        time.sleep_ms(120)

        self.write_cmd(0x01)  # SWRESET
        time.sleep_ms(150)
        self.write_cmd(0x11)  # SLPOUT
        time.sleep_ms(120)

        self.write_cmd(0x3A)  # COLMOD
        self.write_data(b'\x55')  # RGB565
        time.sleep_ms(10)

        self.write_cmd(0x36)  # MADCTL
        self.write_data(b'\x00')

        self.write_cmd(0x21)  # INVON
        time.sleep_ms(10)
        self.write_cmd(0x13)  # NORON
        time.sleep_ms(10)
        self.write_cmd(0x29)  # DISPON
        time.sleep_ms(60)
        self.bl.value(1)

    def set_window(self, x0, y0, x1, y1):
        self.write_cmd(0x2A)
        self.write_data(struct.pack('>HH', x0, x1))
        self.write_cmd(0x2B)
        self.write_data(struct.pack('>HH', y0, y1))
        self.write_cmd(0x2C)

    def fill_rect(self, x, y, w, h, color565):
        if w <= 0 or h <= 0:
            return
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(WIDTH - 1, x + w - 1)
        y1 = min(HEIGHT - 1, y + h - 1)
        if x1 < x0 or y1 < y0:
            return
        total_bytes = (x1 - x0 + 1) * (y1 - y0 + 1) * 2
        hi = (color565 >> 8) & 0xFF
        lo = color565 & 0xFF
        chunk_len = min(len(self.buf), total_bytes)
        if chunk_len % 2 != 0:
            chunk_len -= 1
        for i in range(0, chunk_len, 2):
            self.buf[i] = hi
            self.buf[i + 1] = lo
        self.set_window(x0, y0, x1, y1)
        self.cs.value(0)
        self.dc.value(1)
        mv = memoryview(self.buf)
        rem = total_bytes
        while rem >= chunk_len:
            self.spi.write(mv[:chunk_len])
            rem -= chunk_len
        if rem > 0:
            self.spi.write(mv[:rem])
        self.cs.value(1)

    def fill(self, color565):
        self.fill_rect(0, 0, WIDTH, HEIGHT, color565)


def make_tone(freq, dur_ms, vol_pct, rate=16000):
    n = int(rate * dur_ms / 1000)
    buf = bytearray(n * 4)  # 16-bit STEREO (4 bytes per frame)
    amp = int(32767 * 0.48 * (vol_pct / 100.0))
    fade = max(1, min(n // 5, 160))
    step = 2.0 * math.pi * freq / rate
    for i in range(n):
        env = 1.0
        if i < fade:
            env = i / fade
        elif i > n - fade:
            env = (n - i) / fade
        val = int(math.sin(i * step) * amp * env)
        struct.pack_into('<hh', buf, i * 4, val, val)
    return buf


def play_tone(audio_out, freq, dur_ms, vol_pct):
    if audio_out is None:
        return
    try:
        audio_out.write(make_tone(freq, dur_ms, vol_pct))
        audio_out.write(b'\x00' * 4096)
    except Exception:
        pass


def play_startup_chime(audio_out, vol_pct):
    if audio_out is None:
        return
    for f in (523, 659, 784, 1046):
        audio_out.write(make_tone(f, 220, vol_pct))
    audio_out.write(b'\x00' * 4096)


def draw_volume_bar(lcd, vol_pct, accent):
    lcd.fill_rect(0, 0, WIDTH, 28, BAR_BG)
    # Indicator dot + volume bar
    lcd.fill_rect(12, 9, 10, 10, accent)
    bar_x = 32
    bar_w = 192
    lcd.fill_rect(bar_x, 9, bar_w, 10, 0x2124)
    fill_w = max(4, int(bar_w * vol_pct / 100))
    lcd.fill_rect(bar_x, 9, fill_w, 10, accent)


def draw_rounded_eye(lcd, cx, cy, w, h, color):
    lcd.fill_rect(cx - w // 2, cy - h // 2, w, h, color)
    c = 6
    lcd.fill_rect(cx - w // 2, cy - h // 2, c, c, BG_COLOR)
    lcd.fill_rect(cx + w // 2 - c, cy - h // 2, c, c, BG_COLOR)
    lcd.fill_rect(cx - w // 2, cy + h // 2 - c, c, c, BG_COLOR)
    lcd.fill_rect(cx + w // 2 - c, cy + h // 2 - c, c, c, BG_COLOR)
    if h >= 30:
        lcd.fill_rect(cx - w // 2 + 8, cy - h // 2 + 8, 10, 10, 0xFFFF)


def draw_expression(lcd, expr, color, blink=False):
    # Clear face region only (y=36..182)
    lcd.fill_rect(0, 36, WIDTH, 146, BG_COLOR)

    if blink:
        lcd.fill_rect(54, 104, 44, 7, color)
        lcd.fill_rect(142, 104, 44, 7, color)
        return

    if expr == 0:
        # 0: Cute big eyes + smile
        draw_rounded_eye(lcd, 76, 104, 44, 54, color)
        draw_rounded_eye(lcd, 164, 104, 44, 54, color)
        lcd.fill_rect(96, 160, 48, 7, 0x37EA)
        lcd.fill_rect(88, 153, 8, 9, 0x37EA)
        lcd.fill_rect(144, 153, 8, 9, 0x37EA)
    elif expr == 1:
        # 1: Happy ^ ^ eyes
        for cx in (76, 164):
            lcd.fill_rect(cx - 18, 92, 36, 8, color)
            lcd.fill_rect(cx - 24, 98, 10, 10, color)
            lcd.fill_rect(cx + 14, 98, 10, 10, color)
        lcd.fill_rect(92, 156, 56, 10, 0x37EA)
    elif expr == 2:
        # 2: Surprised O O eyes
        for cx in (76, 164):
            draw_rounded_eye(lcd, cx, 102, 48, 56, color)
            lcd.fill_rect(cx - 10, 92, 20, 20, BG_COLOR)
            lcd.fill_rect(cx - 5, 97, 10, 10, 0xFFFF)
        lcd.fill_rect(110, 152, 20, 20, 0xFD20)
    else:
        # 3: Cool visor eyes
        lcd.fill_rect(34, 86, 172, 36, color)
        lcd.fill_rect(112, 86, 16, 36, BG_COLOR)
        lcd.fill_rect(42, 92, 44, 6, 0xFFFF)
        lcd.fill_rect(142, 92, 44, 6, 0xFFFF)
        lcd.fill_rect(96, 158, 48, 6, color)


def draw_vu_meter(lcd, active_bars, prev_bars):
    # Bottom VU bar area (y=194..228), 12 segments
    if prev_bars < 0:
        lcd.fill_rect(12, 190, 216, 40, BAR_BG)
    seg_w = 14
    gap = 3
    start_x = 19
    for i in range(12):
        was_on = i < prev_bars
        is_on = i < active_bars
        if prev_bars >= 0 and was_on == is_on:
            continue
        sx = start_x + i * (seg_w + gap)
        if is_on:
            if i < 6:
                c = 0x37EA  # green
            elif i < 9:
                c = 0xFFE0  # yellow
            else:
                c = 0xF800  # red
        else:
            c = 0x2124
        lcd.fill_rect(sx, 198, seg_w, 24, c)


def read_mic_stats(audio_in, buf):
    n_bytes = audio_in.readinto(buf)
    if not n_bytes or n_bytes < 4:
        return 0, 0, 0
    count = n_bytes // 4
    samples = struct.unpack('<' + 'i' * count, memoryview(buf)[:count * 4])
    min_v = samples[0]
    max_v = samples[0]
    total = 0
    for s in samples:
        if s < min_v:
            min_v = s
        if s > max_v:
            max_v = s
        total += s
    mean = total // count
    acc = 0
    for s in samples:
        d = s - mean
        if d < 0:
            d = -d
        acc += d
    level = (acc // count) >> 12
    return min_v, max_v, level


def main():
    # 1. ST7789
    spi = SPI(1, baudrate=20_000_000, polarity=0, phase=0, sck=Pin(LCD_SCK), mosi=Pin(LCD_MOSI))
    lcd = ST7789(spi, Pin(LCD_DC, Pin.OUT), Pin(LCD_RST, Pin.OUT), Pin(LCD_CS, Pin.OUT), Pin(LCD_BL, Pin.OUT))
    lcd.fill(BG_COLOR)
    print("ST7789_OK")

    # 2. MAX98357A + 3020 Speaker (STEREO duplicate L+R so MAX98357A never misses slot)
    vol_pct = 70
    audio_out = None
    try:
        audio_out = I2S(
            1,
            sck=Pin(AMP_SCK),
            ws=Pin(AMP_WS),
            sd=Pin(AMP_SD),
            mode=I2S.TX,
            bits=16,
            format=I2S.STEREO,
            rate=16000,
            ibuf=16384,
        )
        play_startup_chime(audio_out, vol_pct)
        print("SPEAKER_CHIME_OK")
    except Exception as e:
        print("SPEAKER_ERR", e)

    # 3. INMP441 Microphone
    audio_in = None
    mic_buf = bytearray(1024)
    try:
        audio_in = I2S(
            0,
            sck=Pin(MIC_SCK),
            ws=Pin(MIC_WS),
            sd=Pin(MIC_SD),
            mode=I2S.RX,
            bits=32,
            format=I2S.MONO,
            rate=16000,
            ibuf=8192,
        )
        # Flush initial settling block then read sample stats
        audio_in.readinto(mic_buf)
        mmin, mmax, mlvl = read_mic_stats(audio_in, mic_buf)
        print("INMP441_OK min={} max={} level={}".format(mmin, mmax, mlvl))
    except Exception as e:
        print("INMP441_ERR", e)

    # 4. EC11 Rotary Encoder (Full 2-pin Gray-code Quadrature State Machine)
    pin_s1 = Pin(EC11_S1, Pin.IN, Pin.PULL_UP)
    pin_s2 = Pin(EC11_S2, Pin.IN, Pin.PULL_UP)
    pin_key = Pin(EC11_KEY, Pin.IN, Pin.PULL_UP)
    init_s1 = pin_s1.value()
    init_s2 = pin_s2.value()
    init_key = pin_key.value()
    print("EC11_OK s1={} s2={} key={}".format(init_s1, init_s2, init_key))

    # Lookup table for (prev_ab << 2) | cur_ab -> delta
    TRANS_TABLE = (0, 1, -1, 0, -1, 0, 0, 1, 1, 0, 0, -1, 0, -1, 1, 0)
    # [quad_steps, prev_ab, key_flag, last_key_ms, raw_dirty]
    enc_state = [0, (init_s1 << 1) | init_s2, 0, 0, 0]

    def on_ab_change(p):
        cur_ab = (pin_s1.value() << 1) | pin_s2.value()
        prev_ab = enc_state[1]
        if cur_ab != prev_ab:
            enc_state[0] += TRANS_TABLE[(prev_ab << 2) | cur_ab]
            enc_state[1] = cur_ab
            enc_state[4] = 1

    def on_key_fall(p):
        now = time.ticks_ms()
        if time.ticks_diff(now, enc_state[3]) < 250:
            return
        enc_state[3] = now
        enc_state[2] = 1

    pin_s1.irq(trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING, handler=on_ab_change)
    pin_s2.irq(trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING, handler=on_ab_change)
    pin_key.irq(trigger=Pin.IRQ_FALLING, handler=on_key_fall)

    # Draw initial interactive UI
    color_idx = 0
    expr_idx = 0
    draw_volume_bar(lcd, vol_pct, EYE_COLORS[color_idx])
    draw_expression(lcd, expr_idx, EYE_COLORS[color_idx], blink=False)
    prev_bars = -1

    next_blink_ms = time.ticks_add(time.ticks_ms(), 2400)
    blinking = False
    hb_count = 0
    last_hb_ms = time.ticks_ms()
    smooth_lvl = 0

    while True:
        now = time.ticks_ms()

        if enc_state[4]:
            enc_state[4] = 0
            print("EC11_RAW s1={} s2={} key={}".format(pin_s1.value(), pin_s2.value(), pin_key.value()))

        # Handle EC11 rotation (emit 1 detent per >=2 quadrature edges)
        if enc_state[0] >= 2 or enc_state[0] <= -2:
            d = 1 if enc_state[0] > 0 else -1
            enc_state[0] = 0
            vol_pct = max(10, min(100, vol_pct + (5 if d > 0 else -5)))
            color_idx = (color_idx + d) % len(EYE_COLORS)
            accent = EYE_COLORS[color_idx]
            draw_volume_bar(lcd, vol_pct, accent)
            draw_expression(lcd, expr_idx, accent, blink=False)
            play_tone(audio_out, 500 + vol_pct * 4, 45, vol_pct)
            print("EC11_TURN dir={} vol={}".format(d, vol_pct))

        # Handle EC11 key press
        if enc_state[2]:
            enc_state[2] = 0
            expr_idx = (expr_idx + 1) % 4
            accent = EYE_COLORS[color_idx]
            draw_expression(lcd, expr_idx, accent, blink=False)
            play_tone(audio_out, 784, 55, vol_pct)
            play_tone(audio_out, 1046, 70, vol_pct)
            print("EC11_PRESS expr={}".format(expr_idx))

        # Update INMP441 live VU meter
        lvl = 0
        if audio_in is not None:
            _, _, lvl = read_mic_stats(audio_in, mic_buf)
        smooth_lvl = (smooth_lvl * 2 + lvl) // 3
        bars = min(12, max(0, smooth_lvl // 350))
        if bars != prev_bars:
            draw_vu_meter(lcd, bars, prev_bars)
            prev_bars = bars

        # Periodic heartbeat for first 5s
        if hb_count < 5 and time.ticks_diff(now, last_hb_ms) >= 900:
            last_hb_ms = now
            hb_count += 1
            print("MIC_LEVEL={}".format(lvl))

        # Blink animation on expression 0
        if expr_idx == 0:
            if not blinking and time.ticks_diff(now, next_blink_ms) >= 0:
                blinking = True
                draw_expression(lcd, expr_idx, EYE_COLORS[color_idx], blink=True)
                next_blink_ms = time.ticks_add(now, 130)
            elif blinking and time.ticks_diff(now, next_blink_ms) >= 0:
                blinking = False
                draw_expression(lcd, expr_idx, EYE_COLORS[color_idx], blink=False)
                next_blink_ms = time.ticks_add(now, 2600)

        time.sleep_ms(30)


main()
