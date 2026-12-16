"""
命令行入口：

    python -m NesApu            渲染示例曲，保存为 Demo.wav
    python -m NesApu gui        打开波形查看器（需要图形界面）
    python -m NesApu gui 140    顺便指定速度，单位 BPM
"""

import sys

from .Channels import SAMPLE_RATE
from .Mixer import write_wav
from .Song import demo_song, render_channels


def main():
    args = sys.argv[1:]
    bpm = int(args[-1]) if args and args[-1].isdigit() else 120

    print("正在渲染音频…")
    channels = render_channels(demo_song(), bpm=bpm)

    if "gui" in args:
        from .Gui import run_viewer          # 只有打开界面时才用到 Tkinter
        run_viewer(channels)
    else:
        write_wav("Demo.wav", channels["mix"])
        seconds = len(channels["mix"]) / SAMPLE_RATE
        print(f"Demo.wav 已生成：{seconds:.1f} 秒，{SAMPLE_RATE}Hz 单声道")


if __name__ == "__main__":
    main()
