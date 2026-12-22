"""
音高检测：数过零次数，配合音名换算。

方波和三角波每个周期正好穿过中点两次，所以

    频率 = (过零次数 - 1) / (2 × 首尾过零点的时间差)

过零点用线性插值定位，精度足够显示音名。整个过程用 numpy 一次算完，
界面上每 100 毫秒刷新一次也不会拖慢播放。
"""

import math

import numpy as np

from .Channels import SAMPLE_RATE

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def detect_pitch(buf, start, size=3072, sr=SAMPLE_RATE):
    """返回从 buf[start] 开始这一小段的频率，静音或判断不出时返回 None"""
    seg = np.asarray(buf[start:start + size], dtype=np.float32)
    if len(seg) < 256:
        return None
    hi, lo = float(seg.max()), float(seg.min())
    if hi - lo < 2:                      # 幅度太小，当作静音
        return None

    shifted = seg - (hi + lo) / 2
    signs = shifted[:-1] < 0
    crossing = np.nonzero(signs != (shifted[1:] < 0))[0]
    if len(crossing) < 4:
        return None

    before, after = shifted[crossing], shifted[crossing + 1]
    points = crossing + (-before / (after - before))      # 线性插值出过零位置
    span = points[-1] - points[0]
    if span <= 0:
        return None
    freq = (len(points) - 1) * sr / (2 * span)
    return freq if 30 < freq < 4000 else None


def freq_to_note(freq):
    """频率换算成音名和音分偏差，例如 442Hz -> ("A4", +7.8)"""
    midi = 69 + 12 * math.log2(freq / 440.0)
    nearest = int(round(midi))
    name = NOTE_NAMES[nearest % 12] + str(nearest // 12 - 1)
    return name, (midi - nearest) * 100


def midi_to_name(midi):
    """MIDI 音高转音名，60 -> "C4"，0 当休止符"""
    return "--" if not midi else NOTE_NAMES[midi % 12] + str(midi // 12 - 1)


def pitch_track(buf, step=0.05, sr=SAMPLE_RATE):
    """把整条波形按固定间隔扫一遍，返回每个时刻的音高（MIDI 的十倍，0 表示没有）"""
    hop = int(step * sr)
    track = []
    for start in range(0, len(buf), hop):
        freq = detect_pitch(buf, start, sr=sr)
        track.append(round((69 + 12 * math.log2(freq / 440)) * 10) if freq else 0)
    return track
