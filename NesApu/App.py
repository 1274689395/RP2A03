"""
桌面版总入口：左边是曲库，右边是波形查看器，点一下就能换歌。

启动时会在程序旁边找 Scores 文件夹（没有就建一个，并放进去几个示例乐谱）。
你把转换出来的 .json 丢进这个文件夹，重启程序就会出现在列表里。
"""

import os
import shutil
import sys
import tkinter as tk
from tkinter import filedialog

from .Channels import SAMPLE_RATE
from .Gui import ApuViewer
from .Score import load_score
from .Song import render_channels
from .Theme import BACKGROUND, DIM, PANEL, TEXT

SCORE_FOLDER = "Scores"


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
        for name in os.listdir(bundled):
            if name.endswith(".json"):
                shutil.copy(os.path.join(bundled, name), folder)
    return folder


class App:
    def __init__(self, root):
        self.root = root
        self.viewer = None
        self.current = None

        root.title("RP2A03 · 8bit 播放器")
        root.geometry("1280x720")
        root.minsize(1000, 560)
        root.configure(bg=BACKGROUND)

        self.build_library()
        self.viewer_host = tk.Frame(root, bg=BACKGROUND)
        self.viewer_host.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.scores = sorted(name for name in os.listdir(score_folder()) if name.endswith(".json"))
        for name in self.scores:
            self.listbox.insert(tk.END, os.path.splitext(name)[0])
        if self.scores:
            self.listbox.selection_set(0)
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
                                  selectforeground="#101010", activestyle="none", borderwidth=0)
        self.listbox.pack(fill=tk.BOTH, expand=True, pady=6)
        self.listbox.bind("<<ListboxSelect>>", self.on_select)

        tk.Button(left, text="打开乐谱…", command=self.open_file, font=ui, relief=tk.FLAT,
                  bg="#3a3a3a", fg="#fff", activebackground="#4a4a4a").pack(fill=tk.X)

        self.status = tk.Label(left, text="", bg=PANEL, fg=DIM, font=small,
                               wraplength=200, justify=tk.LEFT)
        self.status.pack(anchor="w", pady=(8, 0))

    # ---------- 选曲 ----------
    def on_select(self, _event=None):
        picked = self.listbox.curselection()
        if not picked:
            return
        path = os.path.join(score_folder(), self.scores[picked[0]])
        if path != self.current:
            self.open_score(path)

    def open_file(self):
        path = filedialog.askopenfilename(title="选择乐谱文件",
                                          filetypes=[("乐谱文件", "*.json"), ("所有文件", "*.*")])
        if path:
            self.open_score(path)

    def open_score(self, path):
        self.status.config(text="正在渲染…")
        self.root.update_idletasks()             # 先把“正在渲染”画出来
        self.current = path

        name, bpm, song = load_score(path)
        channels = render_channels(song, bpm=bpm)

        if self.viewer is None:
            self.viewer = ApuViewer(self.viewer_host, channels)
        else:
            self.viewer.load(channels)

        seconds = len(channels["mix"]) / SAMPLE_RATE
        self.status.config(text=f"{name}\n{seconds:.0f} 秒")
        self.root.title(f"RP2A03 · {name}")


def run():
    root = tk.Tk()
    App(root)
    root.mainloop()
