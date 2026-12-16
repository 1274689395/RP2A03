"""
把 MIDI 文件转成 NesApu 的乐谱 JSON。

这是唯一需要第三方库的工具（核心是零依赖的）：
    pip install mido
    python Tools/MidiToScore.py 某首曲子.mid 输出.json

自动分配规则：
    旋律轨按平均音高排序，最高的给 pulse1，次高给 pulse2，最低的给 triangle
    鼓轨（MIDI 第 10 通道）：底鼓 -> DMC，军鼓 -> 噪声 7 档，其余 -> 噪声 0 档

芯片每个通道同一时间只能发一个音，所以和弦会被简化成单音（保留最高的音）。
转完一般还要手工修一修，尤其是鼓点和休止符。
"""

import os
import sys

import mido

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from NesApu import save_score

KICKS = (35, 36)        # GM 鼓表里的底鼓
SNARES = (38, 40)       # 军鼓


def read_track(track, ticks_per_beat):
    """把一个 MIDI 轨道整理成 [(开始拍, 结束拍, 音高, 通道号)]"""
    notes, playing, time = [], {}, 0.0
    for msg in track:
        time += msg.time / ticks_per_beat
        if msg.type == "note_on" and msg.velocity > 0:
            playing[(msg.channel, msg.note)] = time
        elif msg.type in ("note_off", "note_on"):      # 力度为 0 的 note_on 也算结束
            start = playing.pop((msg.channel, msg.note), None)
            if start is not None:
                notes.append((start, time, msg.note, msg.channel))
    return notes


def to_melody(notes):
    """音符列表 -> [(音高, 拍数)]，空隙补休止符，重叠的音只保留最高的"""
    result, time = [], 0.0
    for start, end, note, channel in sorted(notes, key=lambda n: (n[0], -n[2])):
        if start < time:               # 上一个音还没唱完，跳过（和弦简化成单音）
            continue
        if start > time:
            result.append((None, start - time))
        result.append((note, end - start))
        time = end
    return result


def hits_to_track(hits):
    """鼓点 [(开始拍, 值)] -> [(值, 拍数)]，每次敲击最多响半拍"""
    result, time = [], 0.0
    for i, (start, value) in enumerate(hits):
        if start > time:
            result.append((None, start - time))
        end = hits[i + 1][0] if i + 1 < len(hits) else start + 0.5
        length = min(end - start, 0.5)
        result.append((value, length))
        time = start + length
    return result


def find_bpm(mid):
    for track in mid.tracks:
        for msg in track:
            if msg.type == "set_tempo":
                return round(mido.tempo2bpm(msg.tempo))
    return 120


def average_pitch(notes):
    return sum(note for _, _, note, _ in notes) / len(notes)


def convert(midi_path, output):
    mid = mido.MidiFile(midi_path)
    tracks = [read_track(t, mid.ticks_per_beat) for t in mid.tracks]

    drums = [n for t in tracks for n in t if n[3] == 9]          # 第 10 通道是鼓
    melodies = [[n for n in t if n[3] != 9] for t in tracks]
    melodies = sorted((t for t in melodies if t), key=average_pitch, reverse=True)

    song = {}
    if melodies:
        song["pulse1"] = to_melody(melodies[0])
        print(f"pulse1   <- 平均音高最高的轨道，{len(melodies[0])} 个音")
    if len(melodies) > 2:
        song["pulse2"] = to_melody(melodies[1])
        song["triangle"] = to_melody(melodies[-1])
        print("pulse2   <- 次高轨道，triangle <- 最低轨道")
    elif len(melodies) == 2:
        song["triangle"] = to_melody(melodies[1])
        print("triangle <- 最低的轨道")

    if drums:
        song["noise"] = hits_to_track([(n[0], 7 if n[2] in SNARES else 0)
                                       for n in drums if n[2] not in KICKS])
        song["dmc"] = hits_to_track([(n[0], 0) for n in drums if n[2] in KICKS])
        print(f"鼓轨     <- {len(drums)} 个鼓点（底鼓进 DMC，其余进噪声）")

    save_score(song, output, name=os.path.splitext(os.path.basename(midi_path))[0],
               bpm=find_bpm(mid))
    print(f"已保存 {output}，接着运行：python -m NesApu {output}")


if __name__ == "__main__":
    convert(sys.argv[1], sys.argv[2])
