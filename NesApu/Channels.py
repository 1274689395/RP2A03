"""
RP2A03 的四个发声通道：两个方波、一个三角波、一个噪声、一个采样（DMC）。

每个通道都长一个样，只有一个函数需要记住：

    buf = pulse_wave(track, seconds_per_beat, total_samples, duty, volume)

意思是“把一条轨道 [(音高, 拍数), ...] 合成成一条波形”，返回 numpy 数组。
音高：方波/三角波用 MIDI 数字（69 = A4 = 440Hz），
      噪声用 0~15 的档位，DMC 忽略它（有音符就播放一次采样）。

通道输出的是芯片 DAC 的原始数值（0~15，DMC 为 0~127），混音在 Mixer 模块。
内部全部走 numpy 向量化，一首三分钟的歌也在毫秒级完成，不会卡界面。
"""

import math

import numpy as np

SAMPLE_RATE = 44100          # 导出音频的采样率，不是芯片参数
CPU_CLOCK = 1789773          # NTSC 2A03 主频，噪声和 DMC 的速率由它换算

# 芯片内置的数据表
DUTY_TABLE = (0.125, 0.25, 0.50, 0.75)                       # 方波的 4 种占空比
TRI_TABLE = np.array(list(range(15, -1, -1)) + list(range(16)), dtype=np.float32)  # 32 级阶梯
NOISE_PERIODS = (4, 8, 16, 32, 64, 96, 128, 160,             # 噪声 16 档周期（CPU 周期/次移位）
                 202, 254, 380, 508, 762, 1016, 2034, 4068)
DMC_CYCLES = (428, 380, 340, 320, 286, 254, 226, 214,        # DMC 16 档速率（CPU 周期/bit）
              190, 160, 142, 128, 106, 85, 72, 54)


def midi_to_freq(note):
    """MIDI 音高转频率：69 = A4 = 440Hz，每高 12 个音频率翻倍"""
    return 440.0 * 2.0 ** ((note - 69) / 12.0)


def note_spans(track, seconds_per_beat, total_samples):
    """把 [(音高, 拍数), ...] 展开成 [(起始采样点, 长度, 音高), ...]"""
    spans, time = [], 0.0
    for note, beats in track:
        start = int(time * SAMPLE_RATE)
        length = int(beats * seconds_per_beat * SAMPLE_RATE)
        time += beats * seconds_per_beat
        if start >= total_samples or length <= 0:
            continue
        spans.append((start, min(length, total_samples - start), note))
    return spans


def _decay(length):
    """衰减包络：音符开头最响（1），结尾归零（0），中间线性过渡"""
    return (length - np.arange(length)) / length


def pulse_wave(track, seconds_per_beat, total_samples, duty=0.5, volume=15):
    """方波通道：相位落在占空比之内输出高电平，否则输出 0"""
    buf = np.zeros(total_samples, dtype=np.float32)
    phase = 0.0
    for start, length, note in note_spans(track, seconds_per_beat, total_samples):
        if note is None:
            continue
        step = midi_to_freq(note) / SAMPLE_RATE
        positions = (phase + step * np.arange(length)) % 1.0
        level = (positions < duty).astype(np.float32) * (volume * _decay(length))
        buf[start:start + length] += level
        phase = (phase + step * length) % 1.0
    return buf


def triangle_wave(track, seconds_per_beat, total_samples, volume=15):
    """三角波通道：一个周期查 32 次表。真机上它没有音量控制，volume 只是用来调平衡"""
    buf = np.zeros(total_samples, dtype=np.float32)
    phase = 0.0
    gain = volume / 15.0
    for start, length, note in note_spans(track, seconds_per_beat, total_samples):
        if note is None:
            continue
        step = midi_to_freq(note) / SAMPLE_RATE
        positions = (phase + step * np.arange(length)) % 1.0
        buf[start:start + length] += TRI_TABLE[(positions * 32).astype(np.int32) % 32] * gain
        phase = (phase + step * length) % 1.0
    return buf


def make_noise_bits():
    """让 15bit LFSR 走完一整个周期（32767 个输出 bit），之后直接查表即可"""
    bits, reg = np.empty(32767, dtype=np.uint8), 1
    for i in range(32767):
        reg = (reg >> 1) | (((reg ^ (reg >> 1)) & 1) << 14)
        bits[i] = reg & 1
    return bits


NOISE_BITS = make_noise_bits()


def noise_wave(track, seconds_per_beat, total_samples, volume=15):
    """噪声通道：音高 0~15 是档位，数字越小越“嘶”，越大越“闷”"""
    buf = np.zeros(total_samples, dtype=np.float32)
    phase = 0.0
    for start, length, note in note_spans(track, seconds_per_beat, total_samples):
        if note is None:
            continue
        step = CPU_CLOCK / NOISE_PERIODS[int(note)] / SAMPLE_RATE
        positions = (phase + step * np.arange(length)) % 32767.0
        level = (NOISE_BITS[positions.astype(np.int64)] == 0).astype(np.float32)
        buf[start:start + length] += level * (volume * _decay(length))
        phase = (phase + step * length) % 32767.0
    return buf


def dmc_wave(track, seconds_per_beat, total_samples, pcm, rate_index=15):
    """采样通道：按固定速率播放一段 1bit delta 编码的采样，每次触发都从头播放"""
    buf = np.zeros(total_samples, dtype=np.float32)
    pcm = np.asarray(pcm, dtype=np.float32)
    step = CPU_CLOCK / DMC_CYCLES[rate_index] / SAMPLE_RATE
    for start, length, note in note_spans(track, seconds_per_beat, total_samples):
        if note is None or not len(pcm):
            continue
        index = (step * np.arange(length)).astype(np.int64)
        played = min(length, int(np.ceil(len(pcm) / step)))     # 采样放完就静音
        buf[start:start + played] += pcm[index[:played]]
    return buf


def dmc_encode(pcm):
    """8bit PCM 编成 DMC 的 1bit delta 流：这一位是 1 就 +2，否则 -2"""
    out, cur = np.empty(len(pcm), dtype=np.uint8), 0
    for i, target in enumerate(pcm):
        bit = 1 if target > cur else 0
        cur = max(0, min(127, cur + (2 if bit else -2)))
        out[i] = bit
    return np.packbits(out, bitorder="little").tobytes()


def dmc_decode(data):
    """1bit delta 流解码回 0~127 的播放序列"""
    bits = np.unpackbits(np.frombuffer(data, dtype=np.uint8), bitorder="little")
    out = np.empty(len(bits), dtype=np.float32)
    cur = 0
    for i, bit in enumerate(bits):
        cur = max(0, min(127, cur + (2 if bit else -2)))
        out[i] = cur
    return out
