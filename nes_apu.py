#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RP2A03（FC/NES 的 CPU+APU）音频部分简易仿真器 —— 纯标准库，无第三方依赖。

五个通道：
    Pulse1 / Pulse2   方波，占空比 12.5% / 25% / 50% / 75%
    Triangle          三角波，32 级阶梯（真机上三角波没有音量控制）
    Noise             噪声，15bit LFSR，16 档周期
    DMC               采样通道，1bit delta 编码 + 16 档速率

做法：每个通道先算出芯片 DAC 的原始数值（0..15，DMC 为 0..127），
再用 2A03 的经典非线性混音公式合成，最后高通滤掉直流分量。
刻意不做逐时钟（cycle-accurate）仿真，按采样点推进相位，代码短、听感对。

运行：python nes_apu.py   ->  生成 demo.wav
"""

import math
import wave
from array import array

SAMPLE_RATE = 44100
CPU_CLOCK = 1789773          # NTSC 2A03 主频

# ---------- 芯片内置数据表 ----------
DUTY_TABLE = (0.125, 0.25, 0.50, 0.75)                       # 4 种占空比
TRI_TABLE = list(range(15, -1, -1)) + list(range(16))        # 32 步阶梯 15..0,0..15
# 噪声 16 档周期（单位：CPU 周期 / 每次 LFSR 移位）
NOISE_PERIODS = (4, 8, 16, 32, 64, 96, 128, 160, 202, 254, 380, 508, 762, 1016, 2034, 4068)
# DMC 16 档位速率（单位：CPU 周期 / 每个 bit）
DMC_CYCLES = (428, 380, 340, 320, 286, 254, 226, 214, 190, 160, 142, 128, 106, 85, 72, 54)


def midi_to_freq(note):
    """MIDI 音高 -> 频率，A4(69) = 440Hz"""
    return 440.0 * 2.0 ** ((note - 69) / 12.0)


# ---------- 通道 1/2：方波 ----------
class Pulse:
    def __init__(self, duty_index=2):
        self.duty = DUTY_TABLE[duty_index]
        self.phase = 0.0

    def render(self, buf, start, length, freq, volume=15, decay=True):
        """把 length 个采样写进 buf[start:]，输出 0..volume 的单极性方波"""
        step = freq / SAMPLE_RATE
        for i in range(length):
            level = volume if self.phase < self.duty else 0
            if decay:                       # 线性衰减，模拟 NES 的包络
                level *= (length - i) / length
            buf[start + i] += level
            self.phase += step
            if self.phase >= 1.0:
                self.phase -= 1.0


# ---------- 通道 3：三角波 ----------
class Triangle:
    def __init__(self):
        self.phase = 0.0

    def render(self, buf, start, length, freq, volume=15):
        step = freq / SAMPLE_RATE
        gain = volume / 15.0
        for i in range(length):
            buf[start + i] += TRI_TABLE[int(self.phase * 32) % 32] * gain
            self.phase += step
            if self.phase >= 1.0:
                self.phase -= 1.0


# ---------- 通道 4：噪声 ----------
def _make_noise_sequence():
    """15bit LFSR 走完一整个周期（32767 个输出 bit），后面直接查表"""
    bits, reg = [], 1
    for _ in range(32767):
        reg = (reg >> 1) | (((reg ^ (reg >> 1)) & 1) << 14)
        bits.append(reg & 1)
    return bits


NOISE_BITS = _make_noise_sequence()


class Noise:
    def __init__(self):
        self.phase = 0.0

    def render(self, buf, start, length, period_index=0, volume=15, decay=True):
        step = (CPU_CLOCK / NOISE_PERIODS[period_index]) / SAMPLE_RATE
        for i in range(length):
            level = volume if NOISE_BITS[int(self.phase)] == 0 else 0
            if decay:
                level *= (length - i) / length
            buf[start + i] += level
            self.phase += step
            if self.phase >= 32767:
                self.phase -= 32767


# ---------- 通道 5：DMC 采样 ----------
class DMC:
    def __init__(self, rate_index=15):
        self.pcm = []                                        # 已解码的 0..127 序列
        self.rate = CPU_CLOCK / DMC_CYCLES[rate_index]       # bit 速率（Hz）
        self.pos = 0.0

    def load(self, pcm):
        self.pcm = pcm

    def render(self, buf, start, length):
        """每次调用都是一次触发：从头播放当前采样"""
        self.pos = 0.0
        step = self.rate / SAMPLE_RATE
        for i in range(length):
            idx = int(self.pos)
            if idx >= len(self.pcm):
                break
            buf[start + i] += self.pcm[idx]
            self.pos += step


def dmc_encode(pcm):
    """把 8bit PCM 编成 DMC 的 1bit delta 流（该 bit 为 1 则 +2，否则 -2）"""
    bits, cur = [], 0
    for target in pcm:
        bit = 1 if target > cur else 0
        cur = max(0, min(127, cur + (2 if bit else -2)))
        bits.append(bit)
    data = bytearray()
    for i in range(0, len(bits), 8):
        byte = 0
        for j, b in enumerate(bits[i:i + 8]):       # 低位先播放
            byte |= b << j
        data.append(byte)
    return bytes(data)


def dmc_decode(data):
    """1bit delta 流 -> 0..127 的播放序列"""
    out, cur = [], 0
    for byte in data:
        for j in range(8):
            cur = max(0, min(127, cur + (2 if (byte >> j) & 1 else -2)))
            out.append(cur)
    return out


# ---------- 混音：2A03 的经典非线性公式 ----------
def nes_mix(pulse1, pulse2, triangle, noise, dmc, length):
    out = [0.0] * length
    for i in range(length):
        p = pulse1[i] + pulse2[i]
        pulse = 95.88 / (8128.0 / p + 100.0) if p > 0 else 0.0
        tnd_in = triangle[i] / 8227.0 + noise[i] / 12241.0 + dmc[i] / 22638.0
        tnd = 159.79 / (1.0 / tnd_in + 100.0) if tnd_in > 0 else 0.0
        out[i] = pulse + tnd
    return out


def highpass(buf, fc=37.0):
    """真机输出端的一阶高通，去掉直流偏置"""
    a = math.exp(-2 * math.pi * fc / SAMPLE_RATE)
    out, y, prev = [0.0] * len(buf), 0.0, 0.0
    for i, x in enumerate(buf):
        y = a * (y + x - prev)
        prev = x
        out[i] = y
    return out


def normalize(buf, peak=0.9):
    m = max(abs(x) for x in buf) or 1.0
    return [x * peak / m for x in buf]


# ---------- 编曲：把 [ (音高, 拍数), ... ] 渲染成波形 ----------
def render_channels(song, bpm=120.0, tail=0.6,
                    pulse1_vol=15, pulse2_vol=7, triangle_vol=15, noise_vol=9):
    """渲染整首曲子，返回各通道单独的波形（芯片 DAC 值）和混合结果（-1..1）"""
    beat = 60.0 / bpm
    total_beats = max(sum(b for _, b in t) for t in song.values() if t)
    total = int((total_beats * beat + tail) * SAMPLE_RATE)

    p1, p2 = [0.0] * total, [0.0] * total
    tri, noi, dmc_buf = [0.0] * total, [0.0] * total, [0.0] * total

    ch_pulse1, ch_pulse2 = Pulse(2), Pulse(1)        # 50% 与 25% 占空比
    ch_tri, ch_noise = Triangle(), Noise()
    ch_dmc = DMC(15)
    ch_dmc.load(dmc_decode(dmc_encode(make_kick(ch_dmc.rate))))

    def walk(track, play):
        t = 0.0
        for note, beats in track:
            d = beats * beat
            if note is not None:
                play(int(t * SAMPLE_RATE), int(d * SAMPLE_RATE), note)
            t += d

    walk(song.get("pulse1", ()),
         lambda s, n, k: ch_pulse1.render(p1, s, n, midi_to_freq(k), pulse1_vol))
    walk(song.get("pulse2", ()),
         lambda s, n, k: ch_pulse2.render(p2, s, n, midi_to_freq(k), pulse2_vol))
    walk(song.get("triangle", ()),
         lambda s, n, k: ch_tri.render(tri, s, n, midi_to_freq(k), triangle_vol))
    walk(song.get("noise", ()),
         lambda s, n, k: ch_noise.render(noi, s, n, k, noise_vol))
    walk(song.get("dmc", ()),
         lambda s, n, k: ch_dmc.render(dmc_buf, s, n))

    return {"pulse1": p1, "pulse2": p2, "triangle": tri, "noise": noi,
            "dmc": dmc_buf, "mix": normalize(highpass(nes_mix(p1, p2, tri, noi, dmc_buf, total)))}


def render_song(song, **kwargs):
    """只要最终混音波形"""
    return render_channels(song, **kwargs)["mix"]


def make_kick(rate, ms=110):
    """合成一段底鼓 PCM（按 DMC 的 bit 速率采样），用来喂采样通道"""
    n = int(rate * ms / 1000)
    out, phase = [], 0.0
    for i in range(n):
        t = i / rate
        freq = 55 + 150 * math.exp(-t * 40)       # 音高快速下滑
        phase += 2 * math.pi * freq / rate
        out.append(int(64 + 60 * math.sin(phase) * math.exp(-t * 32)))
    return out


def write_wav(path, samples, sr=SAMPLE_RATE):
    data = array('h', (max(-32767, min(32767, int(s * 32767))) for s in samples))
    with wave.open(path, 'w') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data.tobytes())


# ---------- 示例曲：小星星（含伴奏 / 鼓） ----------
def demo_song():
    C, D, E, F, G, A = 60, 62, 64, 65, 67, 69
    melody = [
        (C, 1), (C, 1), (G, 1), (G, 1), (A, 1), (A, 1), (G, 2),
        (F, 1), (F, 1), (E, 1), (E, 1), (D, 1), (D, 1), (C, 2),
        (G, 1), (G, 1), (F, 1), (F, 1), (E, 1), (E, 1), (D, 2),
        (G, 1), (G, 1), (F, 1), (F, 1), (E, 1), (E, 1), (D, 2),
        (C, 1), (C, 1), (G, 1), (G, 1), (A, 1), (A, 1), (G, 2),
        (F, 1), (F, 1), (E, 1), (E, 1), (D, 1), (D, 1), (C, 2),
    ]
    harmony = [(n - 12, b) for n, b in melody]                 # 低八度副旋律

    chords = [36, 36, 41, 36,  41, 36, 43, 36,
              36, 41, 36, 43,  36, 41, 36, 43,
              36, 36, 41, 36,  41, 36, 43, 36]
    bass = []
    for root in chords:                                        # 每和弦 2 拍：根音 + 高八度
        for _ in range(2):
            bass += [(root, 0.5), (root + 12, 0.5)]

    hats, kicks = [], []
    for i in range(96):                                        # 48 拍 × 2 个八分音符
        bar = i % 8
        hats.append((7 if bar in (2, 6) else 0, 0.5))          # 2、4 拍换成军鼓音色
        kicks.append((0 if bar in (0, 4) else None, 0.5))      # 1、3 拍踩底鼓

    return {"pulse1": melody, "pulse2": harmony, "triangle": bass,
            "noise": hats, "dmc": kicks}


if __name__ == "__main__":
    audio = render_song(demo_song(), bpm=120)
    write_wav("demo.wav", audio)
    print(f"demo.wav 已生成：{len(audio) / SAMPLE_RATE:.1f} 秒，{SAMPLE_RATE}Hz 单声道")
