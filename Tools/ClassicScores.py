"""
生成一批经典红白机风格的 BGM 乐谱（Scores/*.json）和对应的波形文件（Scores/*.wav）。

    python Tools/ClassicScores.py

关于还原度：
    《超级马里奥》地上 / 地下 两个是逐音对齐的扒谱（音符来自公开的简谱/笛谱记法）；
    双截龙、忍者龙剑传、人间兵器 没有找到可靠的公开简谱，这里按它们的典型风格做的
    复刻练习（驱动型贝斯 + 十六分琶音 + 密集鼓点），文件名和曲名都标了“风格”。
    这些文件同时充当软件的回归素材：渲染出来的波形可以用 Transcribe 再扒一遍做对照。

每个 BGM 存成两份文档：
    Scores/Xxx.json   乐谱：每条轨道是 [(音高, 拍数), ...]，可以直接编辑
    Scores/Xxx.wav    波形：16bit 单声道 44.1kHz，就是“这首曲子的波形数据”
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from NesApu.Mixer import write_wav
from NesApu.Score import save_score
from NesApu.Song import render_channels

SCORE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Scores")

PITCH_CLASS = {"C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5,
               "F#": 6, "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11}


def midi(name):
    """音名转 MIDI，'C#4' -> 61，'A4' -> 69；None 表示休止符"""
    if name is None:
        return None
    octave = int(name[-1])
    return 12 * (octave + 1) + PITCH_CLASS[name[:-1]]


def notes(*pairs):
    """('E5', 0.5), (None, 0.5) ... -> [(音高, 拍数)]"""
    return [(midi(name), beats) for name, beats in pairs]


def repeat(track, times):
    return track * times


def drums(beats, kick=2.0, snare=2.0, hat=0.5):
    """按拍生成鼓点：底鼓进 DMC，军鼓 / 踩镲进噪声通道"""
    kicks, noise = [], []
    position = 0.0
    while position < beats - 1e-9:
        if abs(position % kick) < 1e-9:
            kicks.append((0, hat))
        step = position % snare
        if abs(step) < 1e-9:
            noise.append((7, hat))          # 军鼓音色
        else:
            noise.append((0, hat))          # 踩镲
        position += hat
    return kicks, noise


def bass_line(roots, beats_each=4, pattern=(0, 7, 0, 7)):
    """简单的走动贝斯：每个和弦持续 beats_each 拍，按根音/五度交替"""
    track = []
    for root in roots:
        for offset in pattern:
            track.append((midi(root) + offset, beats_each / len(pattern)))
    return track


# ---------------------------------------------------------------- 超级马里奥
def mario_overworld():
    """地上 BGM：音符对齐公开的简谱（E E E C E G G / C G E A B A# A G ...）"""
    phrase_a = notes(
        ("E5", .5), ("E5", .5), (None, .5), ("E5", .5), (None, .5), ("C5", .5), ("E5", .5), (None, .5),
        ("G5", 1.0), (None, .5), ("G4", 1.0), (None, 1.0),
    )
    phrase_b = notes(
        ("C5", 1.0), (None, .5), ("G4", 1.0), (None, .5),
        ("E4", .5), (None, .5), ("A4", .5), (None, .5),
        ("B4", .5), (None, .5), ("A#4", .5), ("A4", .5), (None, .5),
        ("G4", .5), ("E5", .5), ("G5", .5), ("A5", 1.0), (None, .5),
        ("F5", .5), ("G5", 1.0), (None, .5),
        ("E5", .5), (None, .5), ("C5", .5), ("D5", .5), ("B4", 1.0), (None, 1.0),
    )
    phrase_c = notes(
        ("G5", .5), ("F#5", .5), ("F5", .5), ("D5", .5), ("E5", 1.0), (None, .5),
        ("G4", .5), ("A4", .5), ("B4", .5), ("A4", 1.0),
        ("G4", .5), ("E5", .5), ("G5", .5), ("A5", .5), ("F5", .5), ("G5", .5),
        ("E5", .5), ("C5", .5), ("D5", .5), ("B4", 1.0), (None, 1.0),
    )
    melody = phrase_a + repeat(phrase_b, 3) + phrase_c

    roots = ["C3", "G2", "C3", "G2", "C3", "G2", "C3", "G2",
             "F2", "C3", "F2", "G2", "C3", "G2", "C3", "C3"]
    bass = bass_line(roots, beats_each=4, pattern=(0, 7, 12, 7))
    total = sum(b for _, b in melody)
    kicks, noise = drums(total)
    return "超级马里奥 · 地上 BGM", 150, {
        "pulse1": melody, "pulse2": [], "triangle": bass, "noise": noise, "dmc": kicks,
    }


def mario_underground():
    """地下 BGM：C C A A A# A# 的升调动机 + F F D D D# D#"""
    cell1 = notes(("C4", .25), ("C5", .25), ("A3", .25), ("A4", .25),
                  ("A#3", .25), ("A#4", .25), (None, .5))
    cell2 = notes(("F3", .25), ("F4", .25), ("D3", .25), ("D4", .25),
                  ("D#3", .25), ("D#4", .25), (None, .5))
    tail = notes(("B3", .25), ("B4", .25), ("E4", .25), ("E5", .25), (None, 1.0))
    melody = cell1 * 3 + cell2 * 2 + cell1 * 2 + cell2 * 2 + tail

    bass = []
    for chord in ("C3", "A2", "A#2", "F2", "D2", "D#2", "C3", "A2"):
        bass += [(midi(chord), 1.0), (midi(chord) + 12, 1.0)]
    total = sum(b for _, b in melody)
    kicks, noise = drums(total, kick=2.0, snare=4.0, hat=0.5)
    return "超级马里奥 · 地下 BGM", 140, {
        "pulse1": melody, "pulse2": [], "triangle": bass * 2, "noise": noise, "dmc": kicks,
    }


# ---------------------------------------------------------------- 风格复刻
def double_dragon_style():
    """双截龙风格：E 小调驱动型贝斯 + 强硬的主旋律（复刻练习）"""
    riff = notes(("E4", .5), ("G4", .5), ("A4", .5), ("B4", .5),
                 ("A4", .5), ("G4", .5), ("E4", 1.0))
    answer = notes(("B4", .5), ("C5", .5), ("B4", .5), ("A4", .5),
                   ("G4", .5), ("E4", .5), ("D4", 1.0))
    melody = (riff * 2 + answer * 2) * 2

    bass = []
    for _ in range(4):
        for root in ("E2", "E2", "C2", "D2"):
            bass += [(midi(root), .5), (midi(root) + 12, .5),
                     (midi(root), .5), (midi(root) + 7, .5)]
    total = sum(b for _, b in melody)
    kicks, noise = drums(total, kick=1.0, snare=2.0, hat=0.5)
    return "双截龙风格练习（非原曲 · 原曲 Mission 1「City Slums」）", 148, {
        "pulse1": melody, "pulse2": [], "triangle": bass, "noise": noise, "dmc": kicks,
    }


def ninja_gaiden_style():
    """忍者龙剑传风格：D 小调十六分琶音 + 快速旋律（复刻练习）"""
    arp = notes(("D4", .25), ("F4", .25), ("A4", .25), ("D5", .25),
                ("A4", .25), ("F4", .25), ("D4", .25), ("A3", .25))
    lead = notes(("D5", .5), ("E5", .5), ("F5", .5), ("A5", .5),
                 ("G5", .5), ("F5", .5), ("E5", .5), ("D5", .5))
    melody = (arp * 2 + lead) * 2 + (arp * 2 + lead)
    bass = []
    for _ in range(4):
        for root in ("D2", "D2", "A#1", "C2"):
            bass += [(midi(root), .25)] * 8
    total = sum(b for _, b in melody)
    kicks, noise = drums(total, kick=1.0, snare=1.0, hat=0.25)
    return "忍者龙剑传风格练习（非原曲 · 原曲 1-1「The Dragon Ninja」）", 168, {
        "pulse1": melody, "pulse2": [], "triangle": bass, "noise": noise, "dmc": kicks,
    }


def code_name_viper_style():
    """人间兵器风格：A 小调进行曲 + 军鼓点（复刻练习）"""
    theme = notes(("A4", .5), ("C5", .5), ("E5", .5), ("D5", .5),
                  ("C5", .5), ("B4", .5), ("A4", 1.0),
                  ("E4", .5), ("A4", .5), ("C5", .5), ("B4", .5),
                  ("A4", .5), ("G4", .5), ("E4", 1.0))
    counter = notes(("E5", .5), ("E5", .5), ("D5", .5), ("C5", .5),
                    ("B4", 1.0), ("G4", 1.0))
    melody = (theme * 2 + counter + theme) * 2
    bass = []
    for _ in range(4):
        for root in ("A2", "A2", "F2", "E2"):
            bass += [(midi(root), 1.0), (midi(root) + 7, .5), (midi(root) + 12, .5)]
    total = sum(b for _, b in melody)
    kicks, noise = drums(total, kick=2.0, snare=1.0, hat=0.5)
    return "人间兵器风格练习（非原曲 · 原曲第一关 BGM）", 132, {
        "pulse1": melody, "pulse2": [], "triangle": bass, "noise": noise, "dmc": kicks,
    }


PIECES = {
    "MarioOverworld": mario_overworld,
    "MarioUnderground": mario_underground,
    "DoubleDragonStyle": double_dragon_style,
    "NinjaGaidenStyle": ninja_gaiden_style,
    "CodeNameViperStyle": code_name_viper_style,
}


def main():
    os.makedirs(SCORE_DIR, exist_ok=True)
    for filename, builder in PIECES.items():
        name, bpm, song = builder()
        json_path = os.path.join(SCORE_DIR, filename + ".json")
        wav_path = os.path.join(SCORE_DIR, filename + ".wav")
        save_score(song, json_path, name=name, bpm=bpm)
        channels = render_channels(song, bpm=bpm)
        write_wav(wav_path, channels["mix"])
        seconds = len(channels["mix"]) / 44100
        count = sum(1 for note, _ in song["pulse1"] if note is not None)
        print(f"{filename:20s} {seconds:5.1f}s  {bpm} BPM  旋律 {count:3d} 音  -> {wav_path}")


if __name__ == "__main__":
    main()
