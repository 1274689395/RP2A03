"""
把 Scores 里的乐谱导出成网页查看器用的数据。

    python Tools/BuildWebViewer.py

每首曲子输出两份文件到 Web/data/：
    <key>.json   乐谱（浏览器里现场合成波形，所以只有几 KB）
    <key>.mp3    混音，用来播放（惯性开关靠浏览器端的低通滤镜实现）

另外写一份 manifest.json 列出曲目。波形不直接存，是因为一首三分钟的曲子
五条通道的 PCM 有 70MB，而乐谱只有几十 KB——浏览器按同一套算法自己合成，
既小又和桌面版一致。
"""

import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from NesApu import load_score, render_channels, write_wav

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCORES = os.path.join(ROOT, "Scores")
OUT = os.path.join(ROOT, "Web", "data")

# 桌上那几首经典的顺序，剩下按文件名排
ORDER = ["MarioOverworld", "MarioUnderground", "LifeFlow", "Chiptune",
         "DoubleDragonStyle", "NinjaGaidenStyle", "CodeNameViperStyle", "Demo"]


def encode_mp3(samples, path):
    """混音先写成临时 wav，再交给 ffmpeg 压成 mp3"""
    wav = os.path.join(tempfile.gettempdir(), "web_viewer.wav")
    write_wav(wav, samples)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav,
                    "-b:a", "128k", "-ar", "44100", "-ac", "1", path], check=True)


def main():
    os.makedirs(OUT, exist_ok=True)
    keys = [os.path.splitext(name)[0] for name in os.listdir(SCORES) if name.endswith(".json")]
    keys.sort(key=lambda k: (ORDER.index(k) if k in ORDER else len(ORDER), k))

    manifest = []
    for key in keys:
        name, bpm, song = load_score(os.path.join(SCORES, key + ".json"))
        channels = render_channels(song, bpm=bpm)
        seconds = len(channels["mix"]) / 44100

        with open(os.path.join(OUT, key + ".json"), "w", encoding="utf-8") as f:
            json.dump({"name": name, "bpm": bpm, "song": song}, f,
                      ensure_ascii=False, separators=(",", ":"))

        mp3 = os.path.join(OUT, key + ".mp3")
        encode_mp3(channels["mix"], mp3)

        manifest.append({"key": key, "name": name, "bpm": bpm,
                         "seconds": round(seconds, 2),
                         "mp3_kb": round(os.path.getsize(mp3) / 1024)})
        print(f"{key:22s} {seconds:6.1f}s  {manifest[-1]['mp3_kb']:5d} KB mp3  {name}")

    with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    total = sum(item["mp3_kb"] for item in manifest)
    print(f"共 {len(manifest)} 首，音频合计 {total} KB")


if __name__ == "__main__":
    main()
