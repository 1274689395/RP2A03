"""
乐谱文件：一首曲子保存成一个 .json 文件，方便分享和手工修改。

文件长这样：

    {
        "name": "我的曲子",
        "bpm": 140,
        "tracks": {
            "pulse1":   [["A4", 0.5], ["C5", 0.5], [null, 1]],
            "pulse2":   [[57, 1], [60, 1]],
            "triangle": [["A2", 0.5], ["A3", 0.5]],
            "noise":    [[0, 0.5], [7, 0.5]],
            "dmc":      [[0, 0.5], [null, 0.5]]
        }
    }

规则：
    音高   旋律通道（pulse1 / pulse2 / triangle）可以写音名 "C4"、"A#3"，也可以直接写 MIDI 数字
           噪声通道写 0~15 的档位，DMC 通道随便写个数字（非 null 就触发一次采样）
    拍数   1 就是一拍，0.5 是八分音符
    null   休止符
"""

import json

# 音名 -> 半音序号。只用升号 #，不写降号，简单一点
NOTE_INDEX = {"C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5,
              "F#": 6, "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11}
MELODY_TRACKS = ("pulse1", "pulse2", "triangle")


def note_to_midi(note):
    """音名转 MIDI 数字："C4" -> 60，"A#3" -> 58；本来就是数字就原样返回"""
    if isinstance(note, (int, float)):
        return int(note)
    pitch = note.rstrip("0123456789-").upper()     # 音名部分，例如 "C#"
    octave = int(note[len(pitch):])                # 剩下的就是八度
    return NOTE_INDEX[pitch] + (octave + 1) * 12


def load_score(path):
    """读乐谱文件，返回 (曲名, bpm, 轨道字典)。轨道字典可以直接交给 render_channels"""
    with open(path, encoding="utf-8") as f:
        score = json.load(f)

    song = {}
    for name, track in score["tracks"].items():
        song[name] = [(note_to_midi(note) if name in MELODY_TRACKS and note is not None else note,
                       beats)
                      for note, beats in track]
    return score.get("name", "未命名"), score.get("bpm", 120), song


def save_score(song, path, name="未命名", bpm=120):
    """把轨道字典保存成乐谱文件。为了好读，每行写 8 个音符"""
    blocks = []
    for track, notes in song.items():
        items = [f"[{json.dumps(note, ensure_ascii=False)}, {beats}]" for note, beats in notes]
        rows = ["   " + ", ".join(items[i:i + 8]) for i in range(0, len(items), 8)]
        blocks.append(f'  "{track}": [\n' + ",\n".join(rows) + "\n  ]")

    text = ("{\n"
            f' "name": {json.dumps(name, ensure_ascii=False)},\n'
            f' "bpm": {bpm},\n'
            ' "tracks": {\n' + ",\n".join(blocks) + "\n }\n}\n")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
