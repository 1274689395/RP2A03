"""
波形查看器：看的是“此刻正在响的声音”，不是整首曲子的缩略图。

    前 5 条轨道   横轴是一小段时间（默认 10 毫秒，可切 2/5/10/20/50 毫秒），
                 纵轴是振幅，画的是真实采样点，所以方波是方的、三角波是斜的。
    第 6 条       所有通道叠加后、当前时刻的频谱：横轴频率（0–22.05kHz 线性），纵轴振幅（dB）。

播放进度条单独占一行，不跟波形挤在一起；点击或拖动它就能定位。
窗口右侧显示此刻的声音对应的音名和频率。

    viewer = ApuViewer(tk.Tk(), prepare(channels))

为了让界面不卡：采样数据在后台线程里一次性转成 int16（体积减半、读出来就能画），
播放时每 40 毫秒只取当前位置前后几千个采样点，画布上只重画动态图层，静态的网格不碰。
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk

import numpy as np

from .Channels import SAMPLE_RATE
from .Mixer import SPEAKER_KERNEL, speaker_filter, write_wav
from .Pitch import detect_pitch, freq_to_note
from .Theme import BACKGROUND, CURSOR, DIM, GRID, LANES, PANEL

UI_FONT = ("Helvetica", 9)
SMALL_FONT = ("Helvetica", 8)
NUMBER_FONT = ("Courier", 9)
NOTE_FONT = ("Helvetica", 15, "bold")

WINDOW_CHOICES = (2, 5, 10, 20, 50)   # 可选的时间窗，单位毫秒
DEFAULT_WINDOW_MS = 10
SPECTRUM_SIZE = 2048                  # 频谱的 FFT 点数（46 毫秒）
DB_FLOOR = -78.0                      # 频谱纵轴下限，dB
SPEAKER_PAD = 1024                    # 画之前多取一段做预热，避免窗口开头有滤波启动误差
LANE_TOP_PAD = 26                     # 画布顶部留给“视窗”提示文字


def format_time(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}.{int(seconds * 10) % 10}"





def prepare(channels):
    """渲染结果 -> 界面数据：混音保留原始采样（播放要用），五条通道转成 int16 备用

    通道数据按各自峰值归一化后压成 int16：体积只有原来一半，
    画的时候再乘回去，视觉上和原采样没有区别。
    """
    tracks = {}
    for name, _label, _color in LANES:
        if name == "mix":
            continue
        buf = np.asarray(channels[name], dtype=np.float32)
        peak = float(np.abs(buf).max()) or 1.0
        tracks[name] = (np.round(buf / peak * 32000.0).astype(np.int16), peak)

    mix = np.asarray(channels["mix"], dtype=np.float32)
    return {"mix": mix, "mix_speaker": speaker_filter(mix), "tracks": tracks,
            "duration": len(mix) / SAMPLE_RATE}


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
    def __init__(self, parent, view):
        self.root = parent
        self.is_window = isinstance(parent, tk.Tk)

        self.position = 0.0
        self.play_from = 0.0
        self.play_clock = 0.0
        self.playing = False
        self.player = None

        self.window_ms = DEFAULT_WINDOW_MS
        self.inertia = True            # 波形是否带喇叭惯性（只影响显示，不改音频）
        self.mix = np.zeros(0, dtype=np.float32)
        self.mix_speaker = None
        self.tracks = {}
        self.duration = 1.0

        self.zoom_buttons = {}
        self.spectrum_peak = None      # 频谱上标出主频的文字
        self.last_reading = ("--", 0.0)
        self.last_reading_time = 0.0
        self.resize_job = None
        self.frame = 0

        self.build_widgets()
        self.load(view)
        self.root.after(50, self.redraw_static)
        self.tick()

    # ----- 界面布局 -----
    def build_widgets(self):
        if self.is_window:
            self.root.title("RP2A03 波形查看器")
            self.root.geometry("1180x700")
            self.root.minsize(900, 540)
        self.root.configure(bg=BACKGROUND)

        self.build_toolbar()
        self.build_progress()
        self.build_canvas()

        top = self.root if self.is_window else self.root.winfo_toplevel()
        top.bind("<space>", lambda e: self.toggle())
        top.bind("<Left>", lambda e: self.seek(self.position - 5))
        top.bind("<Right>", lambda e: self.seek(self.position + 5))
        top.bind("<Home>", lambda e: self.seek(0))

    def build_toolbar(self):
        bar = tk.Frame(self.root, bg=PANEL, padx=10, pady=6)
        bar.pack(side=tk.TOP, fill=tk.X)

        self.play_button = self.make_button(bar, "▶  播放", self.toggle)
        self.play_button.pack(side=tk.LEFT)
        self.make_button(bar, "■  停止", self.stop).pack(side=tk.LEFT, padx=6)

        # 音高读数放在右边，跟波形互不打扰
        self.freq_label = tk.Label(bar, text="", bg=PANEL, fg=DIM, font=NUMBER_FONT)
        self.freq_label.pack(side=tk.RIGHT, padx=(8, 0))
        self.note_label = tk.Label(bar, text="--", bg=PANEL, fg=CURSOR, font=NOTE_FONT)
        self.note_label.pack(side=tk.RIGHT)

        tk.Frame(bar, bg=GRID, width=1, height=18).pack(side=tk.LEFT, padx=10)
        tk.Label(bar, text="时间窗", bg=PANEL, fg=DIM, font=SMALL_FONT).pack(side=tk.LEFT, padx=(0, 6))
        for ms in WINDOW_CHOICES:
            button = tk.Button(bar, text=f"{ms}ms", width=4, relief=tk.FLAT, font=SMALL_FONT,
                               command=lambda value=ms: self.set_window(value),
                               bg="#2b2b2b", fg="#9a9a9a", activebackground="#3a3a3a",
                               activeforeground="#fff", borderwidth=0)
            button.pack(side=tk.LEFT, padx=1)
            self.zoom_buttons[ms] = button
        self.paint_zoom_buttons()

        tk.Frame(bar, bg=GRID, width=1, height=18).pack(side=tk.LEFT, padx=10)
        self.inertia_button = tk.Button(bar, text="", width=7, relief=tk.FLAT, font=SMALL_FONT,
                                        command=self.toggle_inertia, bg="#2b2b2b", fg="#9a9a9a",
                                        activebackground="#3a3a3a", activeforeground="#fff",
                                        borderwidth=0)
        self.inertia_button.pack(side=tk.LEFT)
        self.paint_inertia_button()

    def build_progress(self):
        """进度条单独一行，横贯整个窗口"""
        row = tk.Frame(self.root, bg=BACKGROUND, padx=10, pady=4)
        row.pack(side=tk.TOP, fill=tk.X)
        self.pbar = tk.Canvas(row, bg=BACKGROUND, highlightthickness=0, height=34, cursor="hand2")
        self.pbar.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.pbar.bind("<Configure>", lambda e: self.draw_progress_track())
        self.pbar.bind("<Button-1>", self.on_pbar_press)
        self.pbar.bind("<B1-Motion>", self.on_pbar_press)
        self.time_label = tk.Label(row, text="0:00.0 / 0:00.0", bg=BACKGROUND, fg=DIM, font=NUMBER_FONT)
        self.time_label.pack(side=tk.RIGHT, padx=(10, 0))

    def build_canvas(self):
        self.canvas = tk.Canvas(self.root, bg=BACKGROUND, highlightthickness=0)
        self.canvas.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=10, pady=(0, 8))
        self.canvas.bind("<Configure>", self.on_resize)

        self.progress_fill = None
        self.progress_head = None
        self.canvas_items = {}

    @staticmethod
    def make_button(parent, text, command):
        return tk.Button(parent, text=text, width=9, command=command,
                         bg="#3a3a3a", fg="white", relief=tk.FLAT,
                         activebackground="#4a4a4a", activeforeground="white", font=UI_FONT)

    def paint_zoom_buttons(self):
        for ms, button in self.zoom_buttons.items():
            active = (ms == self.window_ms)
            button.config(bg="#4ec9b0" if active else "#2b2b2b",
                          fg="#101010" if active else "#9a9a9a")

    def paint_inertia_button(self):
        self.inertia_button.config(text="惯性 开" if self.inertia else "惯性 关",
                                   bg="#4ec9b0" if self.inertia else "#2b2b2b",
                                   fg="#101010" if self.inertia else "#9a9a9a")

    def toggle_inertia(self):
        """惯性同时作用于声音：播放中切换会从当前位置重新起播，立刻能听出差别"""
        self.inertia = not self.inertia
        self.paint_inertia_button()
        if self.playing:
            self.start_audio(self.position)
            self.play_from = self.position
            self.play_clock = time.monotonic()
        self.update_dynamic()

    def audio_source(self):
        """当前该用的混音：开惯性就用滤过的那一版，关就是芯片原始输出"""
        if self.inertia and self.mix_speaker is not None:
            return self.mix_speaker
        return self.mix

    def set_window(self, ms):
        self.window_ms = ms
        self.paint_zoom_buttons()
        self.redraw_static()

    # ----- 数据 -----
    def load(self, view):
        self.stop()
        self.mix = np.asarray(view["mix"], dtype=np.float32)
        self.duration = max(len(self.mix) / SAMPLE_RATE, 0.001)
        if "tracks" in view:
            self.tracks = view["tracks"]
            self.mix_speaker = view.get("mix_speaker")
        else:                                    # 直接给了 render_channels 的结果
            prepared = prepare(view)
            self.tracks = prepared["tracks"]
            self.mix_speaker = prepared["mix_speaker"]
        if self.mix_speaker is None:             # 老数据没有这一项就现算
            self.mix_speaker = speaker_filter(self.mix)
        self.position = 0.0
        self.last_reading = ("--", 0.0)
        self.redraw_static()

    # ----- 静态图层：网格、通道名、刻度 -----
    def on_resize(self, _event=None):
        if self.resize_job:
            self.root.after_cancel(self.resize_job)
        self.resize_job = self.root.after(80, self.redraw_static)

    def geometry(self):
        width = self.canvas.winfo_width()
        height = self.canvas.winfo_height()
        spectrum_ratio = 1.7
        unit = (height - LANE_TOP_PAD) / (len(self.tracks) + spectrum_ratio)
        return width, height, unit, unit * spectrum_ratio

    def redraw_static(self):
        self.resize_job = None
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 120 or height < 160:
            return
        self.canvas.delete("all")
        _w, _h, unit, spectrum_height = self.geometry()

        top = LANE_TOP_PAD
        for index, (name, label, color) in enumerate(self.lane_defs()):
            self.canvas.create_rectangle(0, top, width, top + unit,
                                         fill="#202020" if index % 2 else BACKGROUND,
                                         outline="", tags="static")
            self.canvas.create_line(0, top + unit / 2, width, top + unit / 2,
                                    fill="#333333", tags="static")
            self.canvas.create_rectangle(4, top + 3, 72, top + 19, fill="#202020" if index % 2 else BACKGROUND,
                                         outline="", tags="static")
            self.canvas.create_text(8, top + 5, text=label, anchor="nw", fill=color,
                                    font=NUMBER_FONT, tags="static")
            peak = self.tracks[name][1]
            self.canvas.create_rectangle(width - 52, top + 3, width - 2, top + 19,
                                         fill="#202020" if index % 2 else BACKGROUND,
                                         outline="", tags="static")
            self.canvas.create_text(width - 6, top + 5, text=f"±{peak:.2f}", anchor="ne",
                                    fill="#5a5a5a", font=SMALL_FONT, tags="static")
            for quarter in (1, 2, 3):                # 把视窗分成四格，方便估时间
                x = width * quarter / 4
                self.canvas.create_line(x, top, x, top + unit, fill="#262626", tags="static")
            top += unit

        # 频谱区
        spectrum_top = top
        self.canvas.create_rectangle(0, spectrum_top, width, height, fill="#1e1e1e",
                                     outline="", tags="static")
        self.canvas.create_text(8, spectrum_top + 7, text="MIX 频谱 · 当前时刻叠加 · 0–22.05kHz 线性",
                                anchor="nw", fill="#9cdcfe", font=NUMBER_FONT, tags="static")


        self.draw_progress_track()
        self.update_progress()
        self.update_dynamic(force=True)

    def lane_defs(self):
        return [(name, label, color) for name, label, color in LANES if name != "mix"]

    # ----- 动态图层：波形 + 频谱 -----
    def window_samples(self):
        return max(int(self.window_ms / 1000 * SAMPLE_RATE), 32)

    def update_dynamic(self, force=False):
        width = self.canvas.winfo_width()
        if width < 120:
            return
        self.canvas.delete("dyn")
        _w, _h, unit, spectrum_height = self.geometry()
        count = self.window_samples()
        center = int(self.position * SAMPLE_RATE)
        first = max(0, center - count // 2)                  # 视窗起点，按歌曲边界夹取
        first = min(first, max(len(self.mix) - count, 0))

        top = LANE_TOP_PAD
        for name, _label, color in self.lane_defs():
            data, _peak = self.tracks[name]
            self.draw_wave(data, first, count, top, unit, width, color)
            top += unit

        self.draw_spectrum(center, top, spectrum_height, width)

        # 播放头：当前时刻在视窗里的位置
        x = (center - first) / count * width
        self.canvas.create_line(x, LANE_TOP_PAD, x, top, fill=CURSOR, width=1, tags="dyn")

        begin = first / SAMPLE_RATE
        self.canvas.create_text(width / 2, 12, text=f"视窗 {self.window_ms} ms　"
                                f"{begin:.3f}s → {begin + count / SAMPLE_RATE:.3f}s",
                                fill=DIM, font=SMALL_FONT, tags="dyn")

    def draw_wave(self, data, start, count, top, unit, width, color):
        """画出 start 起的 count 个采样点；点太多时按像素列取最大最小值"""
        left_pad = 0
        segment = data[start:start + count]
        if len(segment) < 2:
            return
        if self.inertia:                    # 模拟喇叭惯性：先把窗口连同预热带一起低通
            pad = min(SPEAKER_PAD, start)
            chunk = data[start - pad:start + len(segment)].astype(np.float32)
            # 因果卷积：y[n] 只跟 n 及之前的采样有关，所以用 full 再按原索引切片，
            # 不能用 mode="same"（那个会把核居中，等于提前用到了未来的采样）
            smoothed = np.convolve(chunk, SPEAKER_KERNEL)
            segment = smoothed[pad:pad + len(segment)]
        values = segment.astype(np.float32) / 32000.0
        middle = top + unit / 2
        gain = unit / 2 - 4

        available = width - left_pad
        if len(values) <= available and not self.inertia:
            # 理想 DAC：零阶保持的阶梯，先横着走一格，再竖直跳到下一个值
            ys = middle - values * gain
            edges = left_pad + np.arange(len(values) + 1) * (available / len(values))
            points = np.empty(len(values) * 4)
            points[0::4] = edges[:-1]
            points[1::4] = ys
            points[2::4] = edges[1:]
            points[3::4] = ys
        elif len(values) <= available:
            # 有惯性：输出级/纸盆把阶梯抹成了连续曲线，直接连采样点
            xs = left_pad + np.arange(len(values)) * (available / max(len(values) - 1, 1))
            points = np.empty(len(values) * 2)
            points[0::2] = xs
            points[1::2] = middle - values * gain
        else:                                       # 点太多：每列取上下界，画成竖线
            columns = max(int(available), 8)
            starts = (np.arange(columns) * len(values)) // columns
            low = np.minimum.reduceat(values, starts)
            high = np.maximum.reduceat(values, starts)
            xs = left_pad + np.arange(columns) * (available / columns)
            points = np.empty(columns * 4)
            points[0::4] = xs
            points[1::4] = middle - high * gain
            points[2::4] = xs
            points[3::4] = middle - low * gain
        self.canvas.create_line(*points.tolist(), fill=color, width=1, tags="dyn")

    def draw_spectrum(self, center, top, height, width):
        """当前时刻叠加后的频谱：横轴频率线性，纵轴振幅（dB）"""
        size = SPECTRUM_SIZE
        start = max(center - size // 2, 0)
        segment = (self.mix_speaker if self.inertia else self.mix)[start:start + size]
        if len(segment) < 64:
            return
        if len(segment) < size:                      # 尾部补零，保证频率分辨率一致
            segment = np.pad(segment, (0, size - len(segment)))
        window = np.hanning(len(segment))
        magnitude = np.abs(np.fft.rfft(segment * window)) / (window.sum() / 2 + 1e-9)
        decibels = 20 * np.log10(magnitude + 1e-6)

        inner_top = top + 22
        bottom = top + height - 20
        rows = max(int(bottom - inner_top), 10)
        for freq in (5000, 10000, 15000, 20000):
            x = freq / (SAMPLE_RATE / 2) * width
            self.canvas.create_line(x, inner_top, x, bottom, fill="#2c2c2c", tags="dyn")
            self.canvas.create_text(x + 3, bottom + 1, text=f"{freq // 1000}k", anchor="nw",
                                    fill="#555555", font=SMALL_FONT, tags="dyn")
        self.canvas.create_text(6, bottom + 1, text=f"{DB_FLOOR:.0f} dB", anchor="nw",
                                fill="#555555", font=SMALL_FONT, tags="dyn")

        # 横轴是离散的频率点，点与点之间没有“趋势”可连，所以画柱子而不是折线
        pitch = 5                                     # 一根柱子连同间隙占 5px
        bar_width = max(1, pitch - 1)
        columns = max(32, width // pitch)
        bins = len(decibels)
        starts = (np.arange(columns) * bins) // columns
        values = np.maximum.reduceat(decibels, starts)  # 每列取最大，峰值不会被抽掉
        levels = np.clip((values - DB_FLOOR) / (-DB_FLOOR), 0.0, 1.0)
        peak_column = int(np.argmax(values))
        for column in range(columns):
            height = levels[column] * rows
            if height < 1:
                continue
            left = column * pitch + (pitch - bar_width) / 2
            self.canvas.create_rectangle(left, bottom - height, left + bar_width, bottom,
                                         fill="#ffd866" if column == peak_column else "#3f8f99",
                                         outline="", tags="dyn")

        # 主频：60Hz 以上找最大峰，人耳听感更接近
        low_bin = int(60 / (SAMPLE_RATE / 2) * (bins - 1))
        peak_bin = int(np.argmax(decibels[low_bin:]) + low_bin)
        peak_freq = peak_bin * (SAMPLE_RATE / 2) / (bins - 1)
        if decibels[peak_bin] > DB_FLOOR + 12:
            peak_x = peak_freq / (SAMPLE_RATE / 2) * width
            self.canvas.create_line(peak_x, inner_top, peak_x, bottom, fill="#ffd866",
                                    dash=(2, 3), tags="dyn")
            self.canvas.create_text(width - 6, top + 7, text=f"主频 {peak_freq / 1000:.2f} kHz",
                                    anchor="ne", fill="#ffd866", font=SMALL_FONT, tags="dyn")

    # ----- 进度条 -----
    def draw_progress_track(self):
        width = self.pbar.winfo_width()
        if width < 60:
            return
        self.pbar.delete("all")
        middle = 18
        self.pbar.create_line(0, middle, width, middle, fill="#3a3a3a", width=3)
        for i in range(5):                       # 五等分刻度
            x = width * i / 4
            self.pbar.create_line(x, middle - 4, x, middle + 4, fill="#4a4a4a")
            seconds = self.duration * i / 4
            self.pbar.create_text(min(max(x, 12), width - 12), 4, text=format_time(seconds),
                                  fill="#555555", font=SMALL_FONT)
        self.progress_fill = self.pbar.create_line(0, middle, 0, middle, fill="#4ec9b0", width=3)
        self.progress_head = self.pbar.create_oval(-4, middle - 4, 4, middle + 4,
                                                   fill=CURSOR, outline="")

    def update_progress(self):
        if self.progress_head is None:
            return
        width = self.pbar.winfo_width()
        x = self.position / self.duration * width
        self.pbar.coords(self.progress_fill, 0, 18, x, 18)
        self.pbar.coords(self.progress_head, x - 4, 14, x + 4, 22)
        self.time_label.config(text=f"{format_time(self.position)} / {format_time(self.duration)}")

    def on_pbar_press(self, event):
        width = self.pbar.winfo_width()
        self.seek(event.x / max(width, 1) * self.duration)

    # ----- 播放控制 -----
    def toggle(self):
        if self.playing:
            self.pause()
        else:
            self.play()

    def play(self):
        if self.position >= self.duration - 0.05:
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
        self.update_progress()
        self.update_dynamic()

    def seek(self, position):
        self.position = max(0.0, min(self.duration, position))
        if self.playing:
            self.start_audio(self.position)
            self.play_from = self.position
            self.play_clock = time.monotonic()
        self.update_progress()
        self.update_dynamic()

    def start_audio(self, offset):
        """从 offset 处切一段写成临时 wav 再播放，这样就不用处理播放器的定位问题"""
        self.stop_audio()
        path = os.path.join(tempfile.gettempdir(), "rp2a03_view.wav")
        write_wav(path, self.audio_source()[int(offset * SAMPLE_RATE):])
        self.player = Player(path)
        self.player.start()

    def stop_audio(self):
        if self.player:
            self.player.stop()
            self.player = None

    # ----- 音高读数 -----
    def update_pitch(self):
        freq = detect_pitch(self.mix, int(self.position * SAMPLE_RATE))
        if freq:
            name, cents = freq_to_note(freq)
            self.last_reading = (name, freq, cents)
            self.last_reading_time = time.monotonic()
        elif time.monotonic() - self.last_reading_time > 0.3:
            self.last_reading = ("--", 0.0, 0.0)
        name, freq, cents = self.last_reading
        self.note_label.config(text=name)
        self.freq_label.config(text=f"{freq:.1f} Hz  {cents:+.0f}¢" if freq else "")

    # ----- 主循环：每 40ms 刷新一次 -----
    def tick(self):
        moved = False
        if self.playing:
            self.position = self.play_from + (time.monotonic() - self.play_clock)
            if self.position >= self.duration:
                self.stop()
                self.update_dynamic(force=True)
                self.update_progress()
                self.root.after(40, self.tick)
                return
            moved = True

        if moved:
            self.update_dynamic()
            self.update_progress()

        self.frame += 1
        if self.frame % 3 == 0:
            self.update_pitch()
        self.root.after(40, self.tick)


def run_viewer(view):
    """打开窗口。需要图形界面，命令行用法见 __main__.py"""
    root = tk.Tk()
    ApuViewer(root, view)
    root.mainloop()
