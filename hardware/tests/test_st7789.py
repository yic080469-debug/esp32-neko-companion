from machine import Pin, SPI
import time
import struct

SCK_PIN = 21
MOSI_PIN = 47
RST_PIN = 45
DC_PIN = 40
CS_PIN = 41
BL_PIN = 42

WIDTH = 240
HEIGHT = 240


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
        self.write_data(b'\x55')  # 16-bit RGB565
        time.sleep_ms(10)

        self.write_cmd(0x36)  # MADCTL
        self.write_data(b'\x00')

        self.write_cmd(0x21)  # INVON (IPS panel)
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
        x1 = min(WIDTH - 1, x + w - 1)
        y1 = min(HEIGHT - 1, y + h - 1)
        rw = x1 - x + 1
        rh = y1 - y + 1
        total_bytes = rw * rh * 2

        hi = (color565 >> 8) & 0xFF
        lo = color565 & 0xFF
        chunk_len = min(len(self.buf), total_bytes)
        if chunk_len % 2 != 0:
            chunk_len -= 1
        for i in range(0, chunk_len, 2):
            self.buf[i] = hi
            self.buf[i + 1] = lo

        self.set_window(x, y, x1, y1)
        self.cs.value(0)
        self.dc.value(1)
        mv = memoryview(self.buf)
        remaining = total_bytes
        while remaining >= chunk_len:
            self.spi.write(mv[:chunk_len])
            remaining -= chunk_len
        if remaining > 0:
            self.spi.write(mv[:remaining])
        self.cs.value(1)

    def fill(self, color565):
        self.fill_rect(0, 0, WIDTH, HEIGHT, color565)


def draw_rounded_eye(lcd, cx, cy, w, h, color, bg):
    lcd.fill_rect(cx - w // 2, cy - h // 2, w, h, color)
    # trim 4 corners slightly for soft rounded look
    c = 6
    lcd.fill_rect(cx - w // 2, cy - h // 2, c, c, bg)
    lcd.fill_rect(cx + w // 2 - c, cy - h // 2, c, c, bg)
    lcd.fill_rect(cx - w // 2, cy + h // 2 - c, c, c, bg)
    lcd.fill_rect(cx + w // 2 - c, cy + h // 2 - c, c, c, bg)
    # white specular highlight
    if h >= 30:
        lcd.fill_rect(cx - w // 2 + 8, cy - h // 2 + 8, 10, 10, 0xFFFF)


def draw_face(lcd, open_eyes=True):
    bg = 0x0842      # dark navy
    cyan = 0x3DFB    # bright cyan
    bar_bg = 0x10A4  # status bar navy
    green = 0x37EA   # mint green

    lcd.fill(bg)
    # Top status bar
    lcd.fill_rect(0, 0, WIDTH, 26, bar_bg)
    lcd.fill_rect(12, 8, 10, 10, green)
    lcd.fill_rect(28, 10, 48, 6, cyan)
    lcd.fill_rect(180, 10, 48, 6, green)

    # Eyes
    if open_eyes:
        draw_rounded_eye(lcd, 76, 110, 44, 54, cyan, bg)
        draw_rounded_eye(lcd, 164, 110, 44, 54, cyan, bg)
    else:
        lcd.fill_rect(54, 107, 44, 7, cyan)
        lcd.fill_rect(142, 107, 44, 7, cyan)

    # Cute smiling mouth
    lcd.fill_rect(96, 174, 48, 7, green)
    lcd.fill_rect(88, 167, 8, 9, green)
    lcd.fill_rect(144, 167, 8, 9, green)


def main():
    spi = SPI(
        1,
        baudrate=20_000_000,
        polarity=0,
        phase=0,
        sck=Pin(SCK_PIN),
        mosi=Pin(MOSI_PIN),
    )
    dc = Pin(DC_PIN, Pin.OUT)
    rst = Pin(RST_PIN, Pin.OUT)
    cs = Pin(CS_PIN, Pin.OUT)
    bl = Pin(BL_PIN, Pin.OUT)

    lcd = ST7789(spi, dc, rst, cs, bl)

    # 1. Dead-pixel RGB check
    for color in (0xF800, 0x07E0, 0x001F):
        lcd.fill(color)
        time.sleep_ms(600)

    # 2. Cute blinking AI companion face
    draw_face(lcd, open_eyes=True)
    for _ in range(3):
        time.sleep_ms(700)
        draw_face(lcd, open_eyes=False)
        time.sleep_ms(140)
        draw_face(lcd, open_eyes=True)

    print("ST7789_TEST_DONE")


main()
