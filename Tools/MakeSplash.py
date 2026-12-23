"""
生成打包用的启动画面图片 assets/Splash.png（PyInstaller --splash 会用到）。

    python Tools/MakeSplash.py

画面是纯代码画出来的：深色底 + 像素风标题 + 五通道加混音的六条波形，
底部留一条暗色区域，启动时 bootloader 会把“正在加载…xx%”写在那里。
改完重新运行本脚本即可更新图片，不用装任何设计软件。
"""

import os

import numpy as np
from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 640, 360
BACKGROUND = (18, 18, 20)
TITLE = (236, 236, 236)
DIM = (110, 110, 118)
COLORS = [(78, 201, 176), (86, 156, 214), (255, 216, 102),      # 和界面 Theme.LANES 一致
          (206, 145, 120), (197, 134, 192), (156, 220, 254)]

FONT_DIR = "/usr/share/fonts/truetype/dejavu"


def font(size, bold=True):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(os.path.join(FONT_DIR, name), size)


def background():
    """纵向很轻的渐变，比纯色有质感"""
    top = np.array(BACKGROUND, dtype=np.float32)
    bottom = np.array((26, 26, 30), dtype=np.float32)
    ratio = np.linspace(0, 1, HEIGHT, dtype=np.float32)[:, None]
    pixels = top[None, :] * (1 - ratio) + bottom[None, :] * ratio
    return Image.fromarray(np.repeat(pixels[:, None, :], WIDTH, axis=1).astype(np.uint8))


def draw_waveforms(draw):
    """六条小波形，一眼就能看出这是音频软件"""
    left, right = 70, WIDTH - 70
    top = 150
    lane = 24
    rng = np.random.default_rng(7)
    x = np.arange(right - left)

    for i, color in enumerate(COLORS):
        middle = top + i * lane
        if i in (0, 1):                       # 方波：高低电平
            level = (np.sin(x / (14 + i * 5)) > 0).astype(float) * 2 - 1
        elif i == 2:                          # 三角波
            level = 2 * np.abs(2 * ((x / 46) % 1) - 1) - 1
        elif i == 3:                          # 噪声
            level = rng.standard_normal(len(x)) * 0.8
        elif i == 4:                          # DMC：一串串尖峰
            level = np.exp(-(x % 90) / 14.0) * 2 - 0.6
        else:                                 # 混音：几种叠一起
            level = 0.55 * np.sin(x / 9.0) + 0.3 * np.sin(x / 3.1)

        fade = np.minimum(1, np.minimum(x, len(x) - 1 - x) / 40.0)   # 两端淡出
        points = [(left + int(px), middle - float(v * f) * 8) for px, v, f in zip(x, level, fade)]
        draw.line(points, fill=color, width=2)


def main():
    image = background()
    draw = ImageDraw.Draw(image)

    # 标题：粗体 + 右下投影，模仿像素的硬边
    title, shadow = "RP2A03", (60, 40, 60)
    face = font(64)
    box = draw.textbbox((0, 0), title, font=face)
    position = ((WIDTH - (box[2] - box[0])) / 2, 34)
    draw.text((position[0] + 4, position[1] + 4), title, font=face, fill=shadow)
    draw.text(position, title, font=face, fill=TITLE)

    subtitle = "8 B I T   A U D I O   S T U D I O"
    face = font(14, bold=False)
    box = draw.textbbox((0, 0), subtitle, font=face)
    draw.text(((WIDTH - (box[2] - box[0])) / 2, 116), subtitle, font=face, fill=DIM)

    draw_waveforms(draw)

    # 四角像素装饰，8bit 的味道
    for cx, cy in ((26, 26), (WIDTH - 26, 26), (26, HEIGHT - 26), (WIDTH - 26, HEIGHT - 26)):
        for dx, dy in ((0, 0), (6, 0), (0, 6)):
            draw.rectangle((cx + dx - 2, cy + dy - 2, cx + dx + 2, cy + dy + 2), fill=(52, 52, 58))

    # 底部进度槽：真正的百分比文字由 PyInstaller 的 pyi_splash.update_text 写上去，
    # 位置在 spec 的 Splash(text_pos=(70, 338))，所以这里不再画别的文字，免得叠在一起
    draw.rounded_rectangle((70, HEIGHT - 50, WIDTH - 70, HEIGHT - 44), radius=3, fill=(40, 40, 46))

    os.makedirs("assets", exist_ok=True)
    image.save("assets/Splash.png")
    print(f"assets/Splash.png 已生成（{WIDTH}×{HEIGHT}）")


if __name__ == "__main__":
    main()
