#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RP2A03 波形查看器 —— 五通道波形 + 播放进度条 + 实时音高（Tkinter，纯标准库）

界面分三块：
    左侧   六条音轨波形（PULSE1 / PULSE2 / TRIANGLE / NOISE / DMC / MIX）
    右侧   竖向播放进度条、当前时间、音高读数（音名 / 频率 / 音分偏差）
    顶部   播放 / 停止 / 重播按钮

播放交给系统自带播放器（Windows winsound、macOS afplay、Linux aplay/paplay/ffplay），
所以不需要任何第三方音频库；暂停/跳转靠“从指定位置重新切片写 wav”实现。

运行：python3 nes_apu_gui.py
"""

import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import tkinter.font as tkfont

import nes_apu

BG, BG2, GRID, TEXT, DIM = "#1b1b1b", "#232323", "#2f2f2f", "#c8c8c8", "#7a7a7a"
LANES = (
    ("pulse1", "PULSE1", "#4ec9b0"),
    ("pulse2", "PULSE2", "#5b9bd5"),
    ("triangle", "TRIANGLE", "#d7ba7d"),
    ("noise", "NOISE", "#ce9178"),
    ("dmc", "DMC", "#c586c0"),
    ("mix", "MIX", "#9cdcfe"),
)
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def pick_font(root, size, mono=True, bold=False):
    """挑一个当前系统里存在的字体，中文标签用无衬线、数字用手感接近的等宽"""
    have = set(tkfont.families(root))
    names = ("Consolas", "Menlo", "DejaVu Sans Mono", "Courier New") if mono else \
            ("Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "DejaVu Sans", "Arial")
    for name in names:
        if name in have:
            return (name, size, "bold" if bold else "normal")
    return ("TkDefaultFont", size, "bold" if bold else "normal")


# ---------- 音高估计：统计过零次数（方波/三角波每个周期正好两次） ----------
def detect_pitch(buf, start, size=3072, sr=nes_apu.SAMPLE_RATE):
    seg = buf[start:start + size]
    if len(seg) < 256:
        return None
    hi, lo = max(seg), min(seg)
    if hi - lo < 2:                             # 幅度太小，当作静音
        return None
    mid = (hi + lo) / 2
    crossings, prev = [], seg[0] - mid
    for i in range(1, len(seg)):
        cur = seg[i] - mid
        if (prev < 0) != (cur < 0):             # 线性插值，比数个数精确
            crossings.append(i - 1 + (-prev) / (cur - prev))
        prev = cur
    if len(crossings) < 4:
        return None
    span = crossings[-1] - crossings[0]
    if span <= 0:
        return None
    freq = (len(crossings) - 1) * sr / (2 * span)
    return freq if 30 < freq < 4000 else None


def freq_to_note(freq):
    """频率 -> (音名, 音分偏差)"""
    midi = 69 + 12 * math.log2(freq / 440.0)
    near = int(round(midi))
    return NOTE_NAMES[near % 12] + str(near // 12 - 1), (midi - near) * 100


# ---------- 系统播放器封装 ----------
class Player:
    def __init__(self, path):
        self.path = path
        self.proc = None
        self.winmm = False

    def start(self):
        try:
            if os.name == "nt":
                import winsound
                winsound.PlaySound(self.path, winsound.SND_FILENAME | winsound.SND_ASYNC)
                self.winmm = True
                return
            if sys.platform == "darwin":
                cmd = ["afplay", self.path]
            else:
                cmd = next(c for c in (["aplay", "-q", self.path],
                                       ["paplay", self.path],
                                       ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", self.path])
                           if shutil.which(c[0]))
            self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            self.proc = None

    def stop(self):
        if self.proc is not None:
            self.proc.terminate()
            self.proc = None
        if self.winmm:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
            self.winmm = False


class ApuViewer:
    def __init__(self, root, chans, sr=nes_apu.SAMPLE_RATE):
        self.root = root
        self.chans = chans
        self.sr = sr
        self.duration = len(chans["mix"]) / sr
        self.pos = 0.0                  # 当前播放位置（秒）
        self.origin = 0.0               # 本次播放的起点
        self.t0 = 0.0                   # 本次播放的墙钟起点
        self.playing = False
        self.player = None
        self.head = None
        self.hold_note = (None, 0.0)
        self.resize_job = None
        self.frame = 0

        self.f_ui = pick_font(root, 9, mono=False)
        self.f_small = pick_font(root, 8, mono=False)
        self.f_big = pick_font(root, 20, mono=False, bold=True)
        self.f_mono = pick_font(root, 10)

        self._build()
        self.root.after(60, self.redraw)
        self.tick()

    # ---------- 界面 ----------
    def _build(self):
        self.root.title("RP2A03 波形查看器")
        self.root.configure(bg=BG)
        self.root.geometry("1180x700")
        self.root.minsize(880, 520)

        bar = tk.Frame(self.root, bg=BG2, padx=10, pady=6)
        bar.pack(side=tk.TOP, fill=tk.X)
        self.btn_play = tk.Button(bar, text="▶  播放", width=10, command=self.toggle,
                                  bg="#3a3a3a", fg="white", relief=tk.FLAT,
                                  activebackground="#4a4a4a", activeforeground="white",
                                  font=self.f_ui)
        self.btn_play.pack(side=tk.LEFT)
        tk.Button(bar, text="■  停止", width=10, command=self.stop,
                  bg="#3a3a3a", fg="white", relief=tk.FLAT,
                  activebackground="#4a4a4a", activeforeground="white",
                  font=self.f_ui).pack(side=tk.LEFT, padx=6)
        tk.Label(bar, text="RP2A03 五通道仿真   |   空格 播放/暂停 · ←→ 快进快退 · 点击波形定位",
                 bg=BG2, fg=DIM, font=self.f_small).pack(side=tk.LEFT, padx=12)

        main = tk.Frame(self.root, bg=BG)
        main.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(main, bg=BG, highlightthickness=0, cursor="hand2")
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<Button-1>", self._on_click)

        side = tk.Frame(main, bg=BG2, width=168, padx=12, pady=8)
        side.pack(side=tk.RIGHT, fill=tk.Y)
        side.pack_propagate(False)

        # 音高区从底部往上排，窗口再矮也不会被裁掉
        self.cents = tk.Canvas(side, bg=BG2, highlightthickness=0, height=16)
        self.cents.pack(side=tk.BOTTOM, fill=tk.X)
        self.lbl_freq = tk.Label(side, text="0.0 Hz", bg=BG2, fg=TEXT, font=self.f_mono)
        self.lbl_freq.pack(side=tk.BOTTOM)
        self.lbl_note = tk.Label(side, text="--", bg=BG2, fg="#ffd866", font=self.f_big)
        self.lbl_note.pack(side=tk.BOTTOM)
        tk.Label(side, text="音高", bg=BG2, fg=DIM, font=self.f_small).pack(side=tk.BOTTOM, anchor="w")
        tk.Frame(side, bg=GRID, height=1).pack(side=tk.BOTTOM, fill=tk.X, pady=8)

        tk.Label(side, text="播放进度", bg=BG2, fg=DIM, font=self.f_small).pack(side=tk.TOP, anchor="w")
        self.pbar = tk.Canvas(side, bg="#141414", highlightthickness=0, width=40, height=160)
        self.pbar.pack(side=tk.TOP, fill=tk.BOTH, expand=True, pady=6)
        self.pbar.bind("<Configure>", lambda e: self.draw_pbar())
        self.pbar.bind("<Button-1>", self._on_pbar_click)

        self.lbl_time = tk.Label(side, text="0:00.0 / 0:00.0", bg=BG2, fg=TEXT, font=self.f_mono)
        self.lbl_time.pack(side=tk.TOP, anchor="center")

        self.root.bind("<space>", lambda e: self.toggle())
        self.root.bind("<Left>", lambda e: self.seek(self.pos - 5))
        self.root.bind("<Right>", lambda e: self.seek(self.pos + 5))
        self.root.bind("<Home>", lambda e: self.seek(0))

    # ---------- 波形绘制 ----------
    def _on_resize(self, _event=None):
        if self.resize_job:
            self.root.after_cancel(self.resize_job)
        self.resize_job = self.root.after(120, self.redraw)

    def redraw(self):
        self.resize_job = None
        c, w, h = self.canvas, self.canvas.winfo_width(), self.canvas.winfo_height()
        if w < 80 or h < 80:
            return
        c.delete("all")
        top = 24
        lane_h = (h - top - 2) / len(LANES)

        # 每轨背景
        for i, (key, label, color) in enumerate(LANES):
            y0 = top + i * lane_h
            c.create_rectangle(0, y0, w, y0 + lane_h, fill="#202020" if i % 2 else BG, outline=GRID)

        # 时间刻度（竖网格）
        step = self._tick_step(w)
        t = 0.0
        while t <= self.duration:
            x = t / self.duration * w
            c.create_line(x, 0, x, h, fill=GRID)
            c.create_text(x + 4, 3, text=self._fmt(t), anchor="nw", fill=DIM, font=self.f_small)
            t += step

        # 各通道波形
        for i, (key, label, color) in enumerate(LANES):
            y0 = top + i * lane_h
            mid = y0 + lane_h / 2
            buf = self.chans[key]
            lo, hi = min(buf), max(buf)
            peak = max(abs(lo), abs(hi)) or 1.0
            gain = (lane_h / 2 - 5) / peak
            c.create_line(0, mid, w, mid, fill="#333333")           # 零线
            pts = []
            for x, (b_lo, b_hi) in enumerate(self._envelope(buf, w)):
                pts += (x, mid - b_hi * gain, x, mid - b_lo * gain)
            c.create_line(*pts, fill=color, width=1, tags="wave")
            box = 9 + 7 * len(label)                                # 标签垫底，避免被波形糊住
            c.create_rectangle(8, y0 + 5, 8 + box, y0 + 21, fill="#2b2b2b", outline="")
            c.create_text(13, y0 + 13, text=label, anchor="w", fill=color, font=self.f_mono)

        self.head = c.create_line(0, 0, 0, h, fill="#ffd866", width=1)
        self.draw_head()

    def _envelope(self, buf, width):
        """把整段波形压成 width 列的 (最小, 最大) 包络，每列抽样即可"""
        n = len(buf)
        out = []
        for x in range(width):
            a, b = int(x * n / width), max(int((x + 1) * n / width), int(x * n / width) + 1)
            b = min(b, n)
            stride = max(1, (b - a) // 48)
            lo = hi = buf[a]
            for i in range(a, b, stride):
                v = buf[i]
                if v < lo:
                    lo = v
                elif v > hi:
                    hi = v
            out.append((lo, hi))
        return out

    def _tick_step(self, width):
        for step in (0.5, 1, 2, 5, 10, 15, 30, 60):
            if step / self.duration * width >= 72:
                return step
        return 120

    # ---------- 进度条与音高 ----------
    def draw_pbar(self):
        c = self.pbar
        w, h = c.winfo_width(), c.winfo_height()
        c.delete("all")
        for i in range(0, h, 6):                                   # 刻度小格
            y = h - i
            c.create_line(6, y, w - 6, y, fill="#2a2a2a")
        self._pbar_fill = c.create_rectangle(0, h, w, h, fill="#4ec9b0", outline="")
        self._pbar_head = c.create_line(0, h, w, h, fill="#ffd866", width=2)

    def update_pbar(self):
        if not hasattr(self, "_pbar_fill"):
            return
        h = self.pbar.winfo_height()
        frac = self.pos / self.duration
        y = h - frac * h
        self.pbar.coords(self._pbar_fill, 0, y, self.pbar.winfo_width(), h)
        self.pbar.coords(self._pbar_head, 0, y, self.pbar.winfo_width(), y)

    def update_pitch(self):
        idx = int(self.pos * self.sr)
        freq = None
        for key in ("pulse1", "triangle", "pulse2"):               # 依次尝试旋律通道
            if idx < len(self.chans[key]):
                freq = detect_pitch(self.chans[key], idx)
                if freq:
                    break
        if freq:
            name, cents = freq_to_note(freq)
            self.hold_note = ((name, freq, cents), time.monotonic())
        elif time.monotonic() - self.hold_note[1] > 0.3:
            name, freq, cents = None, 0.0, 0.0
        else:
            (name, freq, cents), _ = self.hold_note

        self.lbl_note.config(text=name or "--")
        self.lbl_freq.config(text=f"{freq:.1f} Hz" if name else "0.0 Hz")
        self.draw_cents(cents if name else 0.0)

    def draw_cents(self, cents):
        c, w = self.cents, self.cents.winfo_width()
        if w < 20:
            return
        c.delete("all")
        mid = w / 2
        c.create_line(mid, 0, mid, 16, fill="#555555")
        c.create_text(0, 8, text="-50", anchor="w", fill="#666666", font=self.f_small)
        c.create_text(w, 8, text="+50", anchor="e", fill="#666666", font=self.f_small)
        x = mid + max(-50, min(50, cents)) / 50 * (mid - 14)
        c.create_rectangle(x - 2, 2, x + 2, 14, fill="#ffd866", outline="")

    # ---------- 播放控制 ----------
    def toggle(self):
        if self.playing:
            self.pause()
        else:
            self.play()

    def pause(self):
        self.stop_audio()
        self.playing = False
        self.btn_play.config(text="▶  播放")

    def play(self):
        if self.pos >= self.duration - 0.05:
            self.pos = 0.0
        self._spawn_audio(self.pos)
        self.origin, self.t0 = self.pos, time.monotonic()
        self.playing = True
        self.btn_play.config(text="❚❚  暂停")

    def stop(self):
        self.stop_audio()
        self.playing = False
        self.pos = 0.0
        self.btn_play.config(text="▶  播放")

    def stop_audio(self):
        if self.player:
            self.player.stop()
            self.player = None

    def seek(self, pos):
        self.pos = max(0.0, min(self.duration, pos))
        if self.playing:
            self._spawn_audio(self.pos)
            self.origin, self.t0 = self.pos, time.monotonic()
        self.draw_head()

    def _spawn_audio(self, offset):
        """从 offset 处切一段写临时 wav 再交给系统播放器——省掉所有定位逻辑"""
        self.stop_audio()
        path = os.path.join(tempfile.gettempdir(), "rp2a03_view.wav")
        nes_apu.write_wav(path, self.chans["mix"][int(offset * self.sr):], self.sr)
        self.player = Player(path)
        self.player.start()

    def _on_click(self, event):
        self.seek(event.x / max(1, self.canvas.winfo_width()) * self.duration)

    def _on_pbar_click(self, event):
        h = max(1, self.pbar.winfo_height())
        self.seek((1 - event.y / h) * self.duration)

    def draw_head(self):
        if not self.head:
            return
        x = self.pos / self.duration * self.canvas.winfo_width()
        self.canvas.coords(self.head, x, 0, x, self.canvas.winfo_height())

    # ---------- 主循环 ----------
    def tick(self):
        if self.playing:
            self.pos = self.origin + (time.monotonic() - self.t0)
            if self.pos >= self.duration:
                self.stop()
                return
        self.draw_head()
        self.update_pbar()
        self.lbl_time.config(text=f"{self._fmt(self.pos)} / {self._fmt(self.duration)}")
        self.frame += 1
        if self.frame % 3 == 0:                  # 音高不用每帧都算
            self.update_pitch()
        self.root.after(33, self.tick)

    @staticmethod
    def _fmt(t):
        return f"{int(t) // 60}:{int(t) % 60:02d}.{int(t * 10) % 10}"


def main():
    bpm = 120.0
    for i, arg in enumerate(sys.argv[1:]):
        if arg.startswith("--bpm"):
            bpm = float(arg.split("=")[1] if "=" in arg else sys.argv[i + 2])

    print("正在渲染音频…")
    chans = nes_apu.render_channels(nes_apu.demo_song(), bpm=bpm)

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"无法打开窗口（当前环境没有图形界面）：{exc}")
        print("提示：可以先运行 python3 nes_apu.py 导出 wav，在有桌面的机器上再打开本程序。")
        return
    ApuViewer(root, chans)
    root.mainloop()


if __name__ == "__main__":
    main()
