"""
把一段真实音频（mp3 / wav / flac / m4a / ogg）扒成 NesApu 的乐谱文件。

    pip install numpy soundfile
    python Tools/AudioToScore.py 生命流.mp3 Scores/ShengMingLiu.json
    python Tools/AudioToScore.py 生命流.mp3 --bpm=120 Scores/ShengMingLiu.json

算法在 NesApu/Transcribe.py 里，这里只是命令行入口。
扒出来的是草稿：流行歌的人声、混响、密集伴奏仍会让个别音抓错，
可以在生成的 .json 里手工修，再交给播放器（python -m NesApu app）看效果。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from NesApu.Score import save_score
from NesApu.Transcribe import transcribe


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return

    source = args[0]
    bpm = next((float(a.split("=")[1]) for a in args if a.startswith("--bpm=")), None)
    output = next((a for a in args[1:] if a.endswith(".json")),
                  os.path.splitext(source)[0] + ".json")

    name, bpm, song, stats = transcribe(source, progress=lambda m: print(m[1]), bpm=bpm)
    save_score(song, output, name=name, bpm=bpm)
    print(f"{output} 已生成：{stats}")


if __name__ == "__main__":
    main()
