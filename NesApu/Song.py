"""
乐谱渲染：一首曲子 = 几条轨道，一条轨道 = 一串 (音高, 拍数)。

    song = {
        "pulse1":   [(60, 1), (64, 1), (67, 2)],   # 主旋律
        "pulse2":   [(48, 1), (52, 1), (55, 2)],   # 副旋律
        "triangle": [(36, 0.5), (48, 0.5)] * 4,    # 贝斯
        "noise":    [(0, 0.5)] * 8,                # 鼓点（数字是噪声档位）
        "dmc":      [(0, 0.5), (None, 0.5)] * 4,   # 采样（None 表示休止）
    }

音高用 MIDI 数字（60 = 中央 C），None 表示休止；拍数可以是小数。
"""

from functools import lru_cache

import numpy as np

from .Channels import (CPU_CLOCK, DMC_CYCLES, SAMPLE_RATE, dmc_decode, dmc_encode,
                       dmc_wave, noise_wave, pulse_wave, triangle_wave)
from .Mixer import mix

TAIL_SECONDS = 0.6       # 曲尾多留一点时间，让最后一个音自然衰减
CHANNELS = ("pulse1", "pulse2", "triangle", "noise", "dmc")


def make_kick(rate, ms=110):
    """合成一段底鼓：音高快速下滑 + 音量指数衰减。rate 是 DMC 的播放速率"""
    t = np.arange(int(rate * ms / 1000)) / rate
    freq = 55 + 150 * np.exp(-t * 40)
    phase = np.cumsum(2 * np.pi * freq / rate)
    return (64 + 60 * np.sin(phase) * np.exp(-t * 32)).astype(np.int32)


@lru_cache(maxsize=4)
def drum_sample(rate_index=15):
    """给 DMC 通道准备一个合成出来的底鼓采样，走一遍真正的 1bit 编解码"""
    rate = CPU_CLOCK / DMC_CYCLES[rate_index]
    return dmc_decode(dmc_encode(make_kick(rate)))


def render_channels(song, bpm=120):
    """
    渲染整首曲子，返回一个字典：
        pulse1 / pulse2 / triangle / noise / dmc   各通道单独的波形
        mix                                        混音后的最终波形
    每一条都是 numpy 的 float32 数组，长度相同。
    """
    seconds_per_beat = 60.0 / bpm
    total_beats = max([sum(beats for note, beats in track) for track in song.values()] or [0])
    total_samples = int((total_beats * seconds_per_beat + TAIL_SECONDS) * SAMPLE_RATE)

    def track(name):
        return song.get(name, [])

    buffers = {
        "pulse1": pulse_wave(track("pulse1"), seconds_per_beat, total_samples, duty=0.5, volume=15),
        "pulse2": pulse_wave(track("pulse2"), seconds_per_beat, total_samples, duty=0.25, volume=7),
        "triangle": triangle_wave(track("triangle"), seconds_per_beat, total_samples),
        "noise": noise_wave(track("noise"), seconds_per_beat, total_samples, volume=9),
        "dmc": dmc_wave(track("dmc"), seconds_per_beat, total_samples, drum_sample()),
    }
    buffers["mix"] = mix(buffers)
    return buffers


def render_song(song, bpm=120):
    """只要最终混音波形时用这个方法"""
    return render_channels(song, bpm)["mix"]


def demo_song():
    """示例曲《小星星》：主旋律 + 低八度副旋律 + 贝斯 + 鼓"""
    C, D, E, F, G, A = 60, 62, 64, 65, 67, 69
    melody = [
        (C, 1), (C, 1), (G, 1), (G, 1), (A, 1), (A, 1), (G, 2),
        (F, 1), (F, 1), (E, 1), (E, 1), (D, 1), (D, 1), (C, 2),
        (G, 1), (G, 1), (F, 1), (F, 1), (E, 1), (E, 1), (D, 2),
        (G, 1), (G, 1), (F, 1), (F, 1), (E, 1), (E, 1), (D, 2),
        (C, 1), (C, 1), (G, 1), (G, 1), (A, 1), (A, 1), (G, 2),
        (F, 1), (F, 1), (E, 1), (E, 1), (D, 1), (D, 1), (C, 2),
    ]
    harmony = [(n - 12, b) for n, b in melody]                  # 副旋律低八度

    chords = [36, 36, 41, 36,  41, 36, 43, 36,                  # 每个和弦 2 拍
              36, 41, 36, 43,  36, 41, 36, 43,
              36, 36, 41, 36,  41, 36, 43, 36]
    bass = []
    for root in chords:                                         # 根音和高八度交替
        for _ in range(2):
            bass += [(root, 0.5), (root + 12, 0.5)]

    hats, kicks = [], []
    for i in range(96):                                         # 48 拍，每拍两个八分音符
        bar = i % 8
        hats.append((7 if bar in (2, 6) else 0, 0.5))           # 第 2、4 拍换成军鼓音色
        kicks.append((0 if bar in (0, 4) else None, 0.5))       # 第 1、3 拍踩底鼓

    return {"pulse1": melody, "pulse2": harmony, "triangle": bass,
            "noise": hats, "dmc": kicks}
