"""
波形查看器：左边是五条通道（两方波、三角波、噪声、采样）加上混音的六条轨道波形，
右边是播放进度条和实时音高。

用 Tkinter 画图（Python 自带，不用装任何东西），
播放声音交给系统自带的播放器（Windows winsound、macOS afplay、Linux aplay/paplay/ffplay）。

    viewer = ApuViewer(tk.Tk(), channels)   # channels 来自 Song.render_channels

为了让界面永远不卡，波形包络和电平数据在 load 的时候一次算好，
之后不管怎么拖窗口、换歌，都只是把几千个数字搬上画布，不再碰几百万采样点。
"""

import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk

import numpy as np

from .Channels import SAMPLE_RATE
from .Mixer import write_wav
from .Pitch import detect_pitch, freq_to_note
from .Theme import BACKGROUND, CURSOR, DIM, GRID, LANES, PANEL, TEXT

UI_FONT = ("Helvetica", 9)
SMALL_FONT = ("Helvetica", 8)
NUMBER_FONT = ("Courier", 10)
NOTE_FONT = ("Helvetica", 20, "bold")

LED_HEIGHT = 12      # 每条轨道底部电平条的高度
LED_COUNT = 26       # 电平条分成多少格
ENVELOPE_COLUMNS = 8192    # 每条轨道先压成这么多列，窗口缩放时再从这里重采样
RMS_BLOCK = 512            # 电平表用的分块长度（采样点）


def led_color(index):
    """电平条的颜色：正常是绿色，接近满格转黄，最后几格红色"""
    if index >= LED_COUNT - 3:
        return "#ff5f56"
    if index >= LED_COUNT - 8:
        return "#ffd866"
    return "#4ec9b0"


# ---------- 数据预处理 ----------
def envelope(buf, columns=ENVELOPE_COLUMNS):
    """把波形压成 columns 列的 (最小值, 最大值)，一次算完，画图时直接取"""
    buf = np.asarray(buf, dtype=np.float32)
    if len(buf) < columns:                       # 太短的曲子就按采样点直接画
        return buf, buf
    return np.minimum.reduceat(buf, (np.arange(columns) * len(buf)) // columns), \
        np.maximum.reduceat(buf, (np.arange(columns) * len(buf)) // columns)


def block_rms(buf, block=RMS_BLOCK):
    """分块算均方根，电平表按播放头去查表，不用再扫原始采样"""
    buf = np.asarray(buf, dtype=np.float32)
    count = max(len(buf) // block, 1)
    squares = np.asarray(buf[:count * block], dtype=np.float64) ** 2
    return np.sqrt(squares.reshape(count, block).mean(axis=1))


def loudness_reference(rms):
    """取整条轨道响度的 90% 分位当满格参考，这样安静段落电平条会明显变短"""
    return float(np.percentile(rms, 90)) or 1.0


def resample_envelope(low, high, width):
    """把 8192 列的包络合并到 width 列，每列取这期间的最小值和最大值"""
    starts = (np.arange(width) * len(low)) // width
    return np.minimum.reduceat(low, starts), np.maximum.reduceat(high, starts)


def analyse(channels):
    """把六条轨道压成画图用的包络和电平表数据（在后台线程里做，界面线程只负责显示）"""
    envelopes, levels, peaks = {}, {}, {}
    for name, _label, _color in LANES:
        buf = channels[name]
        envelopes[name] = envelope(buf)
        levels[name] = block_rms(buf)
        peaks[name] = loudness_reference(levels[name])
    return envelopes, levels, peaks


def prepare(channels):
    """渲染结果 -> 界面需要的数据：混音波形 + 各轨道的包络/电平/峰值"""
    view = {"mix": np.asarray(channels["mix"], dtype=np.float32)}
    view["envelopes"], view["rms"], view["peaks"] = analyse(channels)
    return view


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
    def __init__(self, parent, channels):
        self.root = parent
        self.is_window = isinstance(parent, tk.Tk)   # 直接当窗口用，还是塞进别人的界面里

        self.position = 0.0          # 播放头位置（秒）
        self.play_from = 0.0         # 本次播放从哪一秒开始
        self.play_clock = 0.0        # 本次播放开始的墙钟时间
        self.playing = False
        self.player = None

        self.playhead = None         # 画布上那条黄色竖线
        self.progress_fill = None
        self.progress_head = None
        self.led_items = {}          # 每条轨道的电平格
        self.led_lit = {}            # 每条轨道当前亮了几格
        self.led_level = {}          # 平滑后的音量，用来做跳动的感觉
        self.last_reading = ("--", 0.0, 0.0)     # 音名、频率、音分
        self.last_reading_time = 0.0
        self.resize_job = None
        self.frame = 0

        self.mix = np.zeros(0, dtype=np.float32)
        self.envelopes = {}
        self.rms = {}
        self.peaks = {}
        self.waveform = {}           # 当前画布宽度用的包络
        self.duration = 1.0

        self.build_widgets()
        self.load(channels)
        self.root.after(60, self.redraw)
        self.tick()

    # ----- 界面布局 -----
    def build_widgets(self):
        if self.is_window:                       # 只有自己当窗口时才管标题和尺寸
            self.root.title("RP2A03 波形查看器")
            self.root.geometry("1180x700")
            self.root.minsize(880, 520)
        self.root.configure(bg=BACKGROUND)
        self.build_toolbar()

        main = tk.Frame(self.root, bg=BACKGROUND)
        main.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(main, bg=BACKGROUND, highlightthickness=0, cursor="hand2")
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", self.on_resize)
        self.canvas.bind("<Button-1>", self.on_canvas_click)

        self.build_side_panel(main)

        top = self.root if self.is_window else self.root.winfo_toplevel()
        top.bind("<space>", lambda e: self.toggle())
        top.bind("<Left>", lambda e: self.seek(self.position - 5))
        top.bind("<Right>", lambda e: self.seek(self.position + 5))
        top.bind("<Home>", lambda e: self.seek(0))

    def load(self, data):
        """换一首曲子：停掉播放、换数据、重画。data 可以是 render_channels 的结果，也可以是 prepare 过的"""
        self.stop()
        self.mix = np.asarray(data["mix"], dtype=np.float32)
        self.duration = max(len(self.mix) / SAMPLE_RATE, 0.001)
        self.last_reading = ("--", 0.0, 0.0)

        if "envelopes" in data:                 # 后台线程已经算好了
            self.envelopes = data["envelopes"]
            self.rms = data["rms"]
            self.peaks = data["peaks"]
        else:
            self.envelopes, self.rms, self.peaks = analyse(data)
        self.waveform = {}
        self.led_lit = {}
        self.led_level = {}
        self.redraw()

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
        self.resize_job = self.root.after(100, self.redraw)   # 拖动窗口时等一等再重画

    def redraw(self):
        self.resize_job = None
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 80 or height < 80:
            return
        self.canvas.delete("all")
        self.led_lit = {}
        self.lane_top = 24
        self.lane_height = (height - self.lane_top - 2) / len(LANES)
        for name, _label, _color in LANES:               # 先把包络重采样到画布宽度
            self.waveform[name] = resample_envelope(*self.envelopes[name], width)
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
        self.led_items = {}
        for i, (name, label, color) in enumerate(LANES):
            top = self.lane_top + i * self.lane_height
            wave_height = self.lane_height - LED_HEIGHT          # 底部留给电平条
            middle = top + wave_height / 2
            low, high = self.envelope_scaled(name)
            gain = wave_height / 2 - 5

            self.canvas.create_line(0, middle, width, middle, fill="#333333")   # 零线
            x = np.arange(width)
            points = np.empty(width * 4)
            points[0::4] = x
            points[1::4] = middle - high * gain
            points[2::4] = x
            points[3::4] = middle - low * gain
            self.canvas.create_line(*points.tolist(), fill=color, width=1)

            self.led_items[name] = self.draw_led_strip(top + wave_height + 2, width)

            # 通道名垫一个底色块，免得被波形糊住
            box = 9 + 7 * len(label)
            self.canvas.create_rectangle(8, top + 5, 8 + box, top + 21, fill="#2b2b2b", outline="")
            self.canvas.create_text(13, top + 13, text=label, anchor="w",
                                    fill=color, font=NUMBER_FONT)

    def envelope_scaled(self, name):
        """包络按各轨道自己的峰值缩放成 -1~1"""
        low, high = self.waveform[name]
        peak = max(abs(float(low.min())), abs(float(high.max()))) or 1.0
        return low / peak, high / peak

    def draw_led_strip(self, top, width):
        """一排 LED 电平格，先全画成暗的，播放时按音量点亮"""
        items = []
        left, right = 10, width - 10
        step = (right - left) / LED_COUNT
        for i in range(LED_COUNT):
            x = left + i * step
            items.append(self.canvas.create_rectangle(x + 1, top, x + step - 2, top + LED_HEIGHT - 4,
                                                      fill="#262626", outline=""))
        return items

    def lane_level(self, name):
        """当前时刻这条轨道有多响，0~1；带一点平滑，看起来像真的电平表在跳"""
        track = self.rms[name]
        if not len(track):
            return 0.0
        index = int(self.position * SAMPLE_RATE) // RMS_BLOCK
        target = min(1.0, float(track[min(index, len(track) - 1)]) / self.peaks[name])
        level = self.led_level.get(name, 0.0)
        level += (target - level) * 0.45
        self.led_level[name] = level
        return level

    def update_leds(self):
        """按当前音量点亮电平格，格数没变就不重画，省得闪"""
        for name, items in self.led_items.items():
            lit = int(self.lane_level(name) * LED_COUNT)
            if self.led_lit.get(name) == lit:
                continue
            self.led_lit[name] = lit
            for i, item in enumerate(items):
                self.canvas.itemconfig(item, fill=led_color(i) if i < lit else "#262626")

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
        return detect_pitch(self.mix, start)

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
        write_wav(path, self.mix[int(offset * SAMPLE_RATE):])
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
        self.update_leds()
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
