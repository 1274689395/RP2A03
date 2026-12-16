"""
波形查看器：左边是六个通道的波形，右边是播放进度条和实时音高。

用 Tkinter 画图（Python 自带，不用装任何东西），
播放声音交给系统自带的播放器（Windows winsound、macOS afplay、Linux aplay/paplay/ffplay）。

    viewer = ApuViewer(tk.Tk(), channels)   # channels 来自 Song.render_channels
"""

import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk

from .Channels import SAMPLE_RATE
from .Mixer import write_wav

# 配色和字体
BACKGROUND, PANEL, GRID = "#1b1b1b", "#232323", "#2f2f2f"
TEXT, DIM, CURSOR = "#c8c8c8", "#7a7a7a", "#ffd866"
UI_FONT = ("Helvetica", 9)
SMALL_FONT = ("Helvetica", 8)
NUMBER_FONT = ("Courier", 10)
NOTE_FONT = ("Helvetica", 20, "bold")

LANES = (
    ("pulse1", "PULSE1", "#4ec9b0"),
    ("pulse2", "PULSE2", "#5b9bd5"),
    ("triangle", "TRIANGLE", "#d7ba7d"),
    ("noise", "NOISE", "#ce9178"),
    ("dmc", "DMC", "#c586c0"),
    ("mix", "MIX", "#9cdcfe"),
)
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


# ---------- 音高估计 ----------
def detect_pitch(buf, start, size=3072, sr=SAMPLE_RATE):
    """
    数过零次数来估频率：方波和三角波每个周期正好穿过中点两次，
    所以 频率 = (过零次数 - 1) / (2 × 首尾过零点的时间差)。
    过零点用线性插值定位，精度足够显示音名。
    """
    seg = buf[start:start + size]
    if len(seg) < 256:
        return None
    hi, lo = max(seg), min(seg)
    if hi - lo < 2:                      # 幅度太小，当作静音
        return None

    mid = (hi + lo) / 2
    crossings = []
    prev = seg[0] - mid
    for i in range(1, len(seg)):
        cur = seg[i] - mid
        if (prev < 0) != (cur < 0):
            crossings.append(i - 1 + (-prev) / (cur - prev))
        prev = cur

    if len(crossings) < 4:
        return None
    span = crossings[-1] - crossings[0]
    freq = (len(crossings) - 1) * sr / (2 * span)
    return freq if 30 < freq < 4000 else None


def freq_to_note(freq):
    """频率换算成音名和音分偏差，例如 442Hz -> ("A4", +7.8)"""
    midi = 69 + 12 * math.log2(freq / 440.0)
    nearest = int(round(midi))
    name = NOTE_NAMES[nearest % 12] + str(nearest // 12 - 1)
    return name, (midi - nearest) * 100


# ---------- 画图用的小工具 ----------
def waveform_envelope(buf, width):
    """把波形压成 width 列，每列记录 (最小值, 最大值)，画出来就是 Audition 那种轮廓"""
    envelope = []
    for x in range(width):
        left = int(x * len(buf) / width)
        right = max(int((x + 1) * len(buf) / width), left + 1)
        column = buf[left:right]
        envelope.append((min(column), max(column)))
    return envelope


def ruler_step(duration, width):
    """时间刻度隔多远标一个数字，保证相邻标签至少隔开 72 像素"""
    for step in (0.5, 1, 2, 5, 10, 15, 30, 60):
        if step / duration * width >= 72:
            return step
    return 120


def format_time(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}.{int(seconds * 10) % 10}"


# ---------- 系统播放器 ----------
class Player:
    """播放一个 wav 文件；停止就是结束播放进程"""

    def __init__(self, path):
        self.path = path
        self.process = None
        self.use_winsound = (os.name == "nt")

    def start(self):
        if self.use_winsound:
            import winsound
            winsound.PlaySound(self.path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        else:
            self.process = subprocess.Popen(self.command(),
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def stop(self):
        if self.use_winsound:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        elif self.process:
            self.process.terminate()

    def command(self):
        if sys.platform == "darwin":
            return ["afplay", self.path]
        if shutil.which("aplay"):
            return ["aplay", "-q", self.path]
        if shutil.which("paplay"):
            return ["paplay", self.path]
        return ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", self.path]


# ---------- 主窗口 ----------
class ApuViewer:
    def __init__(self, root, channels):
        self.root = root
        self.channels = channels
        self.duration = len(channels["mix"]) / SAMPLE_RATE

        self.position = 0.0          # 播放头位置（秒）
        self.play_from = 0.0         # 本次播放从哪一秒开始
        self.play_clock = 0.0        # 本次播放开始的墙钟时间
        self.playing = False
        self.player = None

        self.playhead = None         # 画布上那条黄色竖线
        self.progress_fill = None
        self.progress_head = None
        self.last_reading = ("--", 0.0, 0.0)     # 音名、频率、音分
        self.last_reading_time = 0.0
        self.resize_job = None
        self.frame = 0

        self.build_widgets()
        self.root.after(60, self.redraw)
        self.tick()

    # ----- 界面布局 -----
    def build_widgets(self):
        self.root.title("RP2A03 波形查看器")
        self.root.configure(bg=BACKGROUND)
        self.root.geometry("1180x700")
        self.root.minsize(880, 520)
        self.build_toolbar()

        main = tk.Frame(self.root, bg=BACKGROUND)
        main.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(main, bg=BACKGROUND, highlightthickness=0, cursor="hand2")
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", self.on_resize)
        self.canvas.bind("<Button-1>", self.on_canvas_click)

        self.build_side_panel(main)

        self.root.bind("<space>", lambda e: self.toggle())
        self.root.bind("<Left>", lambda e: self.seek(self.position - 5))
        self.root.bind("<Right>", lambda e: self.seek(self.position + 5))
        self.root.bind("<Home>", lambda e: self.seek(0))

    def build_toolbar(self):
        bar = tk.Frame(self.root, bg=PANEL, padx=10, pady=6)
        bar.pack(side=tk.TOP, fill=tk.X)
        self.play_button = self.make_button(bar, "▶  播放", self.toggle)
        self.play_button.pack(side=tk.LEFT)
        self.make_button(bar, "■  停止", self.stop).pack(side=tk.LEFT, padx=6)
        tk.Label(bar, text="RP2A03 五通道仿真   |   空格 播放/暂停 · ←→ 快进快退 · 点击波形定位",
                 bg=PANEL, fg=DIM, font=SMALL_FONT).pack(side=tk.LEFT, padx=12)

    @staticmethod
    def make_button(parent, text, command):
        return tk.Button(parent, text=text, width=10, command=command,
                         bg="#3a3a3a", fg="white", relief=tk.FLAT,
                         activebackground="#4a4a4a", activeforeground="white", font=UI_FONT)

    def build_side_panel(self, parent):
        side = tk.Frame(parent, bg=PANEL, width=168, padx=12, pady=8)
        side.pack(side=tk.RIGHT, fill=tk.Y)
        side.pack_propagate(False)

        # 音高区从底部往上排，窗口再矮也不会被裁掉
        self.cents = tk.Canvas(side, bg=PANEL, highlightthickness=0, height=16)
        self.cents.pack(side=tk.BOTTOM, fill=tk.X)
        self.freq_label = tk.Label(side, text="0.0 Hz", bg=PANEL, fg=TEXT, font=NUMBER_FONT)
        self.freq_label.pack(side=tk.BOTTOM)
        self.note_label = tk.Label(side, text="--", bg=PANEL, fg=CURSOR, font=NOTE_FONT)
        self.note_label.pack(side=tk.BOTTOM)
        tk.Label(side, text="音高", bg=PANEL, fg=DIM, font=SMALL_FONT).pack(side=tk.BOTTOM, anchor="w")
        tk.Frame(side, bg=GRID, height=1).pack(side=tk.BOTTOM, fill=tk.X, pady=8)

        tk.Label(side, text="播放进度", bg=PANEL, fg=DIM, font=SMALL_FONT).pack(side=tk.TOP, anchor="w")
        self.pbar = tk.Canvas(side, bg="#141414", highlightthickness=0, width=40, height=160)
        self.pbar.pack(side=tk.TOP, fill=tk.BOTH, expand=True, pady=6)
        self.pbar.bind("<Configure>", lambda e: self.draw_progress_bar())
        self.pbar.bind("<Button-1>", self.on_pbar_click)
        self.time_label = tk.Label(side, text="0:00.0 / 0:00.0", bg=PANEL, fg=TEXT, font=NUMBER_FONT)
        self.time_label.pack(side=tk.TOP)

    # ----- 波形绘制 -----
    def on_resize(self, _event=None):
        if self.resize_job:
            self.root.after_cancel(self.resize_job)
        self.resize_job = self.root.after(120, self.redraw)   # 拖动窗口时等一等再重画

    def redraw(self):
        self.resize_job = None
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 80 or height < 80:
            return
        self.canvas.delete("all")
        self.lane_top = 24
        self.lane_height = (height - self.lane_top - 2) / len(LANES)
        self.draw_lane_backgrounds(width, height)
        self.draw_time_ruler(width, height)
        self.draw_waveforms(width)
        self.playhead = self.canvas.create_line(0, 0, 0, height, fill=CURSOR, width=1)
        self.draw_playhead()

    def draw_lane_backgrounds(self, width, height):
        for i in range(len(LANES)):
            top = self.lane_top + i * self.lane_height
            color = "#202020" if i % 2 else BACKGROUND
            self.canvas.create_rectangle(0, top, width, top + self.lane_height,
                                         fill=color, outline=GRID)

    def draw_time_ruler(self, width, height):
        step = ruler_step(self.duration, width)
        t = 0.0
        while t <= self.duration:
            x = t / self.duration * width
            self.canvas.create_line(x, 0, x, height, fill=GRID)
            self.canvas.create_text(x + 4, 3, text=format_time(t), anchor="nw",
                                    fill=DIM, font=SMALL_FONT)
            t += step

    def draw_waveforms(self, width):
        for i, (name, label, color) in enumerate(LANES):
            top = self.lane_top + i * self.lane_height
            middle = top + self.lane_height / 2
            buf = self.channels[name]
            peak = max(abs(min(buf)), abs(max(buf))) or 1.0
            gain = (self.lane_height / 2 - 5) / peak

            self.canvas.create_line(0, middle, width, middle, fill="#333333")   # 零线
            points = []
            for x, (low, high) in enumerate(waveform_envelope(buf, width)):
                points += (x, middle - high * gain, x, middle - low * gain)
            self.canvas.create_line(*points, fill=color, width=1)

            # 通道名垫一个底色块，免得被波形糊住
            box = 9 + 7 * len(label)
            self.canvas.create_rectangle(8, top + 5, 8 + box, top + 21, fill="#2b2b2b", outline="")
            self.canvas.create_text(13, top + 13, text=label, anchor="w",
                                    fill=color, font=NUMBER_FONT)

    def draw_playhead(self):
        if self.playhead is None:
            return
        x = self.position / self.duration * self.canvas.winfo_width()
        self.canvas.coords(self.playhead, x, 0, x, self.canvas.winfo_height())

    # ----- 右侧：进度条和音高 -----
    def draw_progress_bar(self):
        width, height = self.pbar.winfo_width(), self.pbar.winfo_height()
        self.pbar.delete("all")
        for y in range(0, height, 6):                       # 一格一格的刻度
            self.pbar.create_line(6, y, width - 6, y, fill="#2a2a2a")
        self.progress_fill = self.pbar.create_rectangle(0, height, width, height,
                                                        fill="#4ec9b0", outline="")
        self.progress_head = self.pbar.create_line(0, height, width, height, fill=CURSOR, width=2)

    def update_progress_bar(self):
        if self.progress_fill is None:
            return
        width, height = self.pbar.winfo_width(), self.pbar.winfo_height()
        y = height - self.position / self.duration * height
        self.pbar.coords(self.progress_fill, 0, y, width, height)
        self.pbar.coords(self.progress_head, 0, y, width, y)

    def current_frequency(self):
        """依次听旋律通道，哪个通道有声就用哪个"""
        start = int(self.position * SAMPLE_RATE)
        for name in ("pulse1", "triangle", "pulse2"):
            freq = detect_pitch(self.channels[name], start)
            if freq is not None:
                return freq
        return None

    def update_pitch(self):
        freq = self.current_frequency()
        if freq is not None:
            name, cents = freq_to_note(freq)
            self.last_reading = (name, freq, cents)
            self.last_reading_time = time.monotonic()
        elif time.monotonic() - self.last_reading_time > 0.3:
            self.last_reading = ("--", 0.0, 0.0)      # 短暂休止时保留上一个读数

        name, freq, cents = self.last_reading
        self.note_label.config(text=name)
        self.freq_label.config(text=f"{freq:.1f} Hz")
        self.draw_cents(cents)

    def draw_cents(self, cents):
        width = self.cents.winfo_width()
        if width < 20:
            return
        self.cents.delete("all")
        middle = width / 2
        self.cents.create_line(middle, 0, middle, 16, fill="#555555")
        self.cents.create_text(0, 8, text="-50", anchor="w", fill="#666666", font=SMALL_FONT)
        self.cents.create_text(width, 8, text="+50", anchor="e", fill="#666666", font=SMALL_FONT)
        x = middle + max(-50, min(50, cents)) / 50 * (middle - 14)
        self.cents.create_rectangle(x - 2, 2, x + 2, 14, fill=CURSOR, outline="")

    # ----- 播放控制 -----
    def toggle(self):
        if self.playing:
            self.pause()
        else:
            self.play()

    def play(self):
        if self.position >= self.duration - 0.05:      # 播完了就从头再来
            self.position = 0.0
        self.start_audio(self.position)
        self.play_from = self.position
        self.play_clock = time.monotonic()
        self.playing = True
        self.play_button.config(text="❚❚  暂停")

    def pause(self):
        self.stop_audio()
        self.playing = False
        self.play_button.config(text="▶  播放")

    def stop(self):
        self.stop_audio()
        self.playing = False
        self.position = 0.0
        self.play_button.config(text="▶  播放")

    def seek(self, position):
        self.position = max(0.0, min(self.duration, position))
        if self.playing:                               # 播放中跳转 = 从新位置重新播放
            self.start_audio(self.position)
            self.play_from = self.position
            self.play_clock = time.monotonic()
        self.draw_playhead()

    def start_audio(self, offset):
        """从 offset 处切一段写成临时 wav 再播放，这样就不用处理播放器的定位问题"""
        self.stop_audio()
        path = os.path.join(tempfile.gettempdir(), "rp2a03_view.wav")
        write_wav(path, self.channels["mix"][int(offset * SAMPLE_RATE):])
        self.player = Player(path)
        self.player.start()

    def stop_audio(self):
        if self.player:
            self.player.stop()
            self.player = None

    def on_canvas_click(self, event):
        self.seek(event.x / self.canvas.winfo_width() * self.duration)

    def on_pbar_click(self, event):
        self.seek((1 - event.y / self.pbar.winfo_height()) * self.duration)

    # ----- 主循环：每 33ms 刷新一次 -----
    def tick(self):
        if self.playing:
            self.position = self.play_from + (time.monotonic() - self.play_clock)
            if self.position >= self.duration:
                self.stop()
                return
        self.draw_playhead()
        self.update_progress_bar()
        self.time_label.config(text=f"{format_time(self.position)} / {format_time(self.duration)}")
        self.frame += 1
        if self.frame % 3 == 0:                        # 音高不用每帧都算
            self.update_pitch()
        self.root.after(33, self.tick)


def run_viewer(channels):
    """打开窗口。需要图形界面，命令行用法见 __main__.py"""
    root = tk.Tk()
    ApuViewer(root, channels)
    root.mainloop()
