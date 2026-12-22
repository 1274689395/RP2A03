"""
命令行入口：

    python -m NesApu                            内置示例曲，保存为 Demo.wav
    python -m NesApu app                        打开播放器：左边曲库、右边波形
    python -m NesApu gui                        打开桌面查看器（需要图形界面）
    python -m NesApu web                        导出网页查看器（不需要图形界面）
    python -m NesApu Scores/Chiptune.json       渲染指定的乐谱文件
    python -m NesApu gui Scores/Demo.json       在桌面查看器里打开指定的乐谱
    python -m NesApu web Scores/Demo.json       导出指定的乐谱为网页
    python -m NesApu web Scores/Demo.json --seconds=60   只导出前 60 秒
    python -m NesApu gui 140                    最后跟一个数字可以指定 BPM
"""

import os
import sys

from .Channels import SAMPLE_RATE
from .Mixer import write_wav
from .Score import load_score
from .Song import demo_song, render_channels


def main():
    args = sys.argv[1:]

    if "app" in args:                                # 播放器：带曲库列表
        from .App import run
        run()
        return

    score_path = next((a for a in args if a.endswith(".json")), None)
    bpm = next((int(a) for a in args if a.isdigit()), None)
    seconds_arg = next((a.split("=")[1] for a in args if a.startswith("--seconds=")), None)
    max_seconds = float(seconds_arg) if seconds_arg else None

    if score_path:
        name, score_bpm, song = load_score(score_path)
        bpm = bpm or score_bpm                       # 乐谱自带速度，命令行可以覆盖
    else:
        name, song = "Demo", demo_song()
        bpm = bpm or 120
    base = os.path.splitext(score_path)[0] if score_path else "Demo"

    print(f"正在渲染《{name}》，BPM={bpm}…")
    channels = render_channels(song, bpm=bpm)

    if "gui" in args:
        from .Gui import run_viewer                  # 只有打开桌面界面时才用到 Tkinter
        run_viewer(channels)
    elif "web" in args:
        from .Web import build_html
        path = base + ".html"
        with open(path, "w", encoding="utf-8") as f:
            f.write(build_html(channels, name, max_seconds))
        print(f"{path} 已生成，用浏览器打开即可")
    else:
        path = base + ".wav"
        write_wav(path, channels["mix"])
        seconds = len(channels["mix"]) / SAMPLE_RATE
        print(f"{path} 已生成：{seconds:.1f} 秒，{SAMPLE_RATE}Hz 单声道")


if __name__ == "__main__":
    main()
