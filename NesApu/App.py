"""
桌面版总入口：左边是曲库，右边是波形查看器，点一下就能换歌。

还可以直接导入一段真实音频（mp3 / wav / flac…），程序会在后台把它扒成乐谱再播放。
渲染和转换全部放在后台线程里跑，界面上只会看到进度文字，按钮随时都能按。

启动时会在程序旁边找 Scores 文件夹（没有就建一个，并放进去几个示例乐谱）。
"""

import os
import queue
import shutil
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

from .Gui import ApuViewer, prepare
from .Mixer import write_wav
from .Score import load_score, save_score
from .Song import render_channels
from .Theme import BACKGROUND, DIM, PANEL, TEXT

SCORE_FOLDER = "Scores"
AUDIO_TYPES = [("音频文件", "*.mp3 *.wav *.flac *.m4a *.aac *.ogg *.opus"),
               ("所有文件", "*.*")]


def app_dir():
    """打包成 exe 后是 exe 所在目录，源码运行时是仓库根目录"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def score_folder():
    """曲库目录；第一次运行时把打包进去的示例乐谱复制出来"""
    folder = os.path.join(app_dir(), SCORE_FOLDER)
    if not os.path.isdir(folder):
        os.makedirs(folder)
        bundled = os.path.join(getattr(sys, "_MEIPASS", app_dir()), SCORE_FOLDER)
        if os.path.isdir(bundled):
            for name in os.listdir(bundled):
                if name.endswith(".json"):
                    shutil.copy(os.path.join(bundled, name), folder)
    return folder


class App:
    def __init__(self, root):
        self.root = root
        self.viewer = None
        self.current = None
        self.pending = None            # 选好但还没转换的音频
        self.cancel_event = None       # 正在转换时才有，用来中止
        self.title_text = "8bit 音乐"
        self.duration_text = "0:00"
        self.busy = False
        self.queue = queue.Queue()

        root.title("RP2A03 · 8bit 播放器")
        root.geometry("1280x720")
        root.minsize(1000, 560)
        root.configure(bg=BACKGROUND)

        self.build_library()
        self.viewer_host = tk.Frame(root, bg=BACKGROUND)
        self.viewer_host.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.placeholder = tk.Label(self.viewer_host, text="正在准备…", bg=BACKGROUND,
                                    fg=DIM, font=("Helvetica", 12))
        self.placeholder.pack(expand=True)

        self.reload_library()
        if self.scores:
            self.open_score(os.path.join(score_folder(), self.scores[0]))

    def build_library(self):
        left = tk.Frame(self.root, bg=PANEL, width=230, padx=10, pady=10)
        left.pack(side=tk.LEFT, fill=tk.Y)
        left.pack_propagate(False)

        family = "Microsoft YaHei" if os.name == "nt" else "PingFang SC"
        ui = (family, 10)
        small = (family, 9)

        tk.Label(left, text="曲库", bg=PANEL, fg=DIM, font=small).pack(anchor="w")
        self.listbox = tk.Listbox(left, bg="#141414", fg=TEXT, font=ui, relief=tk.FLAT,
                                  highlightthickness=0, selectbackground="#4ec9b0",
                                  selectforeground="#101010", activestyle="none", borderwidth=0,
                                  exportselection=False)
        self.listbox.pack(fill=tk.BOTH, expand=True, pady=6)
        self.listbox.bind("<<ListboxSelect>>", self.on_select)

        self.import_button = self.make_button(left, "导入现代音乐…", self.import_audio)
        self.import_button.pack(fill=tk.X, pady=(0, 4))

        self.source_label = tk.Label(left, text="尚未选择文件", bg=PANEL, fg=DIM, font=(family, 8),
                                     wraplength=200, justify=tk.LEFT, anchor="w")
        self.source_label.pack(fill=tk.X, pady=(0, 6))

        row = tk.Frame(left, bg=PANEL)
        row.pack(fill=tk.X, pady=(0, 6))
        self.convert_button = self.make_button(row, "开始转换", self.start_convert)
        self.convert_button.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.abort_button = self.make_button(row, "中止", self.abort_convert)
        self.abort_button.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0))

        self.export_button = self.make_button(left, "保存 8bit 音乐…", self.export_audio)
        self.export_button.pack(fill=tk.X, pady=(0, 6))
        self.open_button = self.make_button(left, "打开乐谱…", self.open_file)
        self.open_button.pack(fill=tk.X)

        self.status = tk.Label(left, text="", bg=PANEL, fg=DIM, font=small,
                               wraplength=200, justify=tk.LEFT)
        self.status.pack(anchor="w", pady=(10, 0))

    @staticmethod
    def make_button(parent, text, command):
        return tk.Button(parent, text=text, command=command, font=("Microsoft YaHei", 9),
                         relief=tk.FLAT, bg="#3a3a3a", fg="#fff",
                         activebackground="#4a4a4a", activeforeground="#fff")

    # ---------- 曲库 ----------
    def reload_library(self, select=None):
        self.scores = sorted(name for name in os.listdir(score_folder()) if name.endswith(".json"))
        self.listbox.delete(0, tk.END)
        for name in self.scores:
            self.listbox.insert(tk.END, os.path.splitext(name)[0])
        if select and select in self.scores:
            index = self.scores.index(select)
            self.listbox.selection_set(index)
            self.listbox.see(index)

    def on_select(self, _event=None):
        if self.busy:
            return
        picked = self.listbox.curselection()
        if not picked:
            return
        path = os.path.join(score_folder(), self.scores[picked[0]])
        if path != self.current:
            self.open_score(path)

    def open_file(self):
        if self.busy:
            return
        path = filedialog.askopenfilename(title="选择乐谱文件",
                                          filetypes=[("乐谱文件", "*.json"), ("所有文件", "*.*")])
        if path:
            self.open_score(path)

    # ---------- 任务调度：所有重活都在后台线程 ----------
    def run_job(self, label, work, done, cancellable=False):
        """work(queue) 在后台跑，可以往 queue 里塞 ("progress", 文字)

        cancellable=True 时创建 cancel_event，界面点「中止」会把它置位，
        后台的 transcribe 每个阶段检查一次，停下后回一个 cancelled 消息。
        """
        self.cancel_event = threading.Event() if cancellable else None
        self.set_busy(True, label)
        self.queue = queue.Queue()

        def target():
            try:
                result = work(self.queue)
            except Exception as exc:                    # 出错了也要回到主线程说一声
                if exc.__class__.__name__ == "Cancelled":
                    self.queue.put(("cancelled", None))
                else:
                    self.queue.put(("error", exc))
            else:
                self.queue.put(("done", result))

        threading.Thread(target=target, daemon=True).start()
        self.root.after(40, lambda: self.poll(done))

    def poll(self, done):
        finished = False
        while True:
            try:
                kind, payload = self.queue.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                self.status.config(text=payload)
            elif kind == "error":
                finished = True
                self.cancel_event = None
                self.set_busy(False, "")
                messagebox.showerror("出错了", str(payload))
            elif kind == "cancelled":
                finished = True
                self.cancel_event = None
                self.set_busy(False, "已中止转换")
            elif kind == "done":
                finished = True
                self.cancel_event = None
                self.set_busy(False, "")
                done(payload)
        if not finished:
            self.root.after(60, lambda: self.poll(done))

    def set_busy(self, busy, text):
        self.busy = busy
        self.listbox.config(state=tk.DISABLED if busy else tk.NORMAL)
        self.refresh_buttons()
        self.status.config(text=text)
        self.root.config(cursor="watch" if busy else "")

    def refresh_buttons(self):
        """按当前状态决定哪些按钮能按"""
        idle = not self.busy
        self.open_button.config(state=tk.NORMAL if idle else tk.DISABLED)
        self.import_button.config(state=tk.NORMAL if idle else tk.DISABLED)
        self.export_button.config(state=tk.NORMAL if idle and self.viewer else tk.DISABLED)
        self.convert_button.config(
            state=tk.NORMAL if idle and self.pending else tk.DISABLED)
        converting = self.busy and self.cancel_event is not None
        self.abort_button.config(state=tk.NORMAL if converting else tk.DISABLED)

    # ---------- 打开乐谱 ----------
    def open_score(self, path):
        def work(queue):
            queue.put(("progress", "正在渲染…"))
            name, bpm, song = load_score(path)
            channels = render_channels(song, bpm=bpm)
            queue.put(("progress", "正在准备波形…"))
            view = prepare(channels)
            return path, name, view

        def done(result):
            path, name, view = result
            self.current = path
            self.show(view)
            seconds = view["mix"].size / 44100
            self.title_text = name
            self.duration_text = f"{int(seconds) // 60}:{int(seconds) % 60:02d}"
            self.status.config(text=f"{name}\n{seconds:.0f} 秒")
            self.root.title(f"RP2A03 · {name}")

        self.run_job(f"正在渲染 {os.path.basename(path)}…", work, done)

    def show(self, view):
        if self.placeholder is not None:
            self.placeholder.destroy()
            self.placeholder = None
        if self.viewer is None:
            self.viewer = ApuViewer(self.viewer_host, view)
        else:
            self.viewer.load(view)

    # ---------- 导出 8bit 音乐 ----------
    def export_audio(self):
        """把当前这首合成好的曲子导成 wav，位置自己选，顺便决定要不要喇叭惯性"""
        if self.busy or self.viewer is None:
            return

        win = tk.Toplevel(self.root)
        win.title("导出 8bit 音乐")
        win.configure(bg=BACKGROUND)
        win.resizable(False, False)
        win.transient(self.root)

        family = "Microsoft YaHei" if os.name == "nt" else "PingFang SC"
        border = tk.Frame(win, bg="#3a3a3a", padx=1, pady=1)     # 一圈细边，和主窗口区分开
        border.pack(fill=tk.BOTH, expand=True)
        frame = tk.Frame(border, bg=BACKGROUND, padx=20, pady=16)
        frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(frame, text=self.title_text, bg=BACKGROUND, fg=TEXT,
                 font=(family, 12, "bold")).pack(anchor="w")
        tk.Label(frame, text=f"时长 {self.duration_text} · WAV 16bit 44.1kHz 单声道",
                 bg=BACKGROUND, fg=DIM, font=(family, 9)).pack(anchor="w", pady=(2, 12))

        inertia = tk.BooleanVar(value=self.viewer.inertia)
        tk.Checkbutton(frame, text="加入喇叭惯性（模拟电视喇叭，和界面开关同一组滤波）",
                       variable=inertia, bg=BACKGROUND, fg=TEXT, selectcolor="#141414",
                       activebackground=BACKGROUND, activeforeground=TEXT,
                       font=(family, 9), anchor="w").pack(anchor="w", pady=(0, 4))
        tk.Label(frame, text="不勾选就是芯片的原始输出（直角方波，高频更亮）",
                 bg=BACKGROUND, fg=DIM, font=(family, 8)).pack(anchor="w", pady=(0, 14))

        row = tk.Frame(frame, bg=BACKGROUND)
        row.pack(fill=tk.X)
        self.make_button(row, "取消", win.destroy).pack(side=tk.RIGHT)
        export = self.make_button(row, "选择位置并导出…", lambda: self.finish_export(win, inertia.get()))
        export.pack(side=tk.RIGHT, padx=(0, 8))
        export.config(width=16)

        # 叠在主窗口中间
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_height()) // 3
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    def finish_export(self, win, with_inertia):
        path = filedialog.asksaveasfilename(
            parent=win, title="保存 8bit 音乐", defaultextension=".wav",
            initialfile=f"{self.title_text}.wav", filetypes=[("WAV 音频", "*.wav")])
        if not path:
            return
        win.destroy()

        samples = self.viewer.mix_speaker if with_inertia else self.viewer.mix

        def work(queue):
            queue.put(("progress", "正在导出 wav…"))
            write_wav(path, samples)
            return path

        def done(saved):
            tag = "含喇叭惯性" if with_inertia else "芯片原始输出"
            self.status.config(text=f"已导出（{tag}）：\n{os.path.basename(saved)}\n{saved}")

        self.run_job("正在导出…", work, done)

    # ---------- 导入音频，一键转换 ----------
    def import_audio(self):
        """只挑文件，不立刻扒谱——扒之前可以先看清楚选的是哪首"""
        if self.busy:
            return
        path = filedialog.askopenfilename(title="选择要转换的现代音乐", filetypes=AUDIO_TYPES)
        if not path:
            return
        self.pending = path
        self.source_label.config(text=f"待转换：{path}", fg=TEXT)
        self.status.config(text="已选择文件\n点「开始转换」开始扒谱")
        self.refresh_buttons()

    def start_convert(self):
        if self.busy or not self.pending:
            return
        self.convert_audio(self.pending)

    def abort_convert(self):
        if self.cancel_event is not None:
            self.cancel_event.set()
            self.status.config(text="正在中止…")

    def convert_audio(self, path):
        """音频 -> 乐谱 -> 直接播放。全程后台线程，可随时中止"""
        from .Transcribe import transcribe              # 用到时才导入，启动更快

        target = os.path.join(score_folder(), os.path.splitext(os.path.basename(path))[0] + ".json")

        def work(queue):
            queue.put(("progress", "正在解码音频…"))
            # 事件在 run_job 里创建，所以在线程里取，不能提前捕获
            name, bpm, song, stats = transcribe(path, progress=queue.put, cancel=self.cancel_event)

            queue.put(("progress", "正在保存乐谱…"))
            save_score(song, target, name=name, bpm=bpm)

            queue.put(("progress", "正在合成 8bit 音乐…"))
            channels = render_channels(song, bpm=bpm)
            view = prepare(channels)
            return target, name, view, stats

        def done(result):
            target, name, view, stats = result
            self.current = target
            self.reload_library(select=os.path.basename(target))
            self.show(view)
            self.title_text = name
            seconds = view["mix"].size / 44100
            self.duration_text = f"{int(seconds) // 60}:{int(seconds) % 60:02d}"
            self.status.config(text=f"{name}\n{stats}\n已保存到 Scores 文件夹")
            self.source_label.config(text=f"已转换：{path}", fg=TEXT)
            self.root.title(f"RP2A03 · {name}")
            self.refresh_buttons()

        self.run_job("正在转换，可以随时按「中止」…", work, done, cancellable=True)


def run():
    root = tk.Tk()
    App(root)
    root.mainloop()
