"""
命令行入口：

    python -m NesApu                           内置示例曲，保存为 Demo.wav
    python -m NesApu gui                       打开波形查看器（需要图形界面）
    python -m NesApu Scores/Chiptune.json      渲染指定的乐谱文件
    python -m NesApu gui Scores/Demo.json      在界面里打开指定的乐谱
    python -m NesApu gui 140                   最后跟一个数字可以指定 BPM
"""

import os
import sys

from .Channels import SAMPLE_RATE
from .Mixer import write_wav
from .Score import load_score
from .Song import demo_song, render_channels


def main():
    args = sys.argv[1:]
    score_path = next((a for a in args if a.endswith(".json")), None)
    bpm = next((int(a) for a in args if a.isdigit()), None)

    if score_path:
        name, score_bpm, song = load_score(score_path)
        bpm = bpm or score_bpm                       # 乐谱自带速度，命令行可以覆盖
        output = os.path.splitext(score_path)[0] + ".wav"
    else:
        name, song = "Demo", demo_song()
        bpm = bpm or 120
        output = "Demo.wav"

    print(f"正在渲染《{name}》，BPM={bpm}…")
    channels = render_channels(song, bpm=bpm)

    if "gui" in args:
        from .Gui import run_viewer                  # 只有打开界面时才用到 Tkinter
        run_viewer(channels)
    else:
        write_wav(output, channels["mix"])
        seconds = len(channels["mix"]) / SAMPLE_RATE
        print(f"{output} 已生成：{seconds:.1f} 秒，{SAMPLE_RATE}Hz 单声道")


if __name__ == "__main__":
    main()
