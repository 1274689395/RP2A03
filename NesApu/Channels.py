"""
RP2A03 的四个发声通道：两个方波、一个三角波、一个噪声、一个采样（DMC）。

每个通道对象都长一个样，只有一个方法需要记住：

    play_note(buf, start, length, note)

意思是“把一段声音加到 buf 里”：
    buf     波形列表，一个元素就是一个采样点
    start   从第几个采样点开始
    length  这段声音持续多少个采样点
    note    音高。方波/三角波用 MIDI 音高（69 = A4 = 440Hz），
            噪声用 0~15 的档位，DMC 忽略它（有音符就播放一次采样）

通道输出的是芯片 DAC 的原始数值（0~15，DMC 为 0~127），混音在 Mixer 模块。
"""

import math

SAMPLE_RATE = 44100          # 导出音频的采样率，不是芯片参数
CPU_CLOCK = 1789773          # NTSC 2A03 主频，噪声和 DMC 的速率由它换算

# 芯片内置的数据表
DUTY_TABLE = (0.125, 0.25, 0.50, 0.75)                       # 方波的 4 种占空比
TRI_TABLE = list(range(15, -1, -1)) + list(range(16))        # 三角波 32 级阶梯：15..0,0..15
NOISE_PERIODS = (4, 8, 16, 32, 64, 96, 128, 160,             # 噪声 16 档周期（CPU 周期/次移位）
                 202, 254, 380, 508, 762, 1016, 2034, 4068)
DMC_CYCLES = (428, 380, 340, 320, 286, 254, 226, 214,        # DMC 16 档速率（CPU 周期/bit）
              190, 160, 142, 128, 106, 85, 72, 54)


def midi_to_freq(note):
    """MIDI 音高转频率：69 = A4 = 440Hz，每高 12 个音频率翻倍"""
    return 440.0 * 2.0 ** ((note - 69) / 12.0)


def decay_envelope(i, length):
    """衰减包络：音符开头最响（1），结尾归零（0），中间线性过渡"""
    return (length - i) / length


class Pulse:
    """方波通道。duty_index 选占空比，volume 是 0~15 的音量"""

    def __init__(self, duty_index=2, volume=15):
        self.duty = DUTY_TABLE[duty_index]
        self.volume = volume
        self.phase = 0.0               # 相位，0~1 之间循环，一个循环就是一个周期

    def play_note(self, buf, start, length, note):
        step = midi_to_freq(note) / SAMPLE_RATE      # 每个采样点相位前进多少
        for i in range(length):
            # 相位落在占空比之内输出高电平，否则输出 0
            level = self.volume if self.phase < self.duty else 0
            buf[start + i] += level * decay_envelope(i, length)
            self.phase += step
            if self.phase >= 1.0:
                self.phase -= 1.0


class Triangle:
    """三角波通道。真机上它没有音量控制，这里保留 volume 只是为了方便调平衡"""

    def __init__(self, volume=15):
        self.volume = volume
        self.phase = 0.0

    def play_note(self, buf, start, length, note):
        step = midi_to_freq(note) / SAMPLE_RATE
        gain = self.volume / 15.0
        for i in range(length):
            index = int(self.phase * 32) % 32        # 一个周期查 32 次表
            buf[start + i] += TRI_TABLE[index] * gain
            self.phase += step
            if self.phase >= 1.0:
                self.phase -= 1.0


def make_noise_bits():
    """让 15bit LFSR 走完一整个周期（32767 个输出 bit），之后直接查表即可"""
    bits, reg = [], 1
    for _ in range(32767):
        reg = (reg >> 1) | (((reg ^ (reg >> 1)) & 1) << 14)
        bits.append(reg & 1)
    return bits


NOISE_BITS = make_noise_bits()


class Noise:
    """噪声通道。note 是 0~15 的档位，数字越小噪声越“嘶”，越大越“闷”"""

    def __init__(self, volume=15):
        self.volume = volume
        self.phase = 0.0

    def play_note(self, buf, start, length, note):
        step = CPU_CLOCK / NOISE_PERIODS[note] / SAMPLE_RATE
        for i in range(length):
            level = self.volume if NOISE_BITS[int(self.phase)] == 0 else 0
            buf[start + i] += level * decay_envelope(i, length)
            self.phase += step
            if self.phase >= 32767:
                self.phase -= 32767


class DMC:
    """采样通道：按固定速率播放一段 1bit delta 编码的采样"""

    def __init__(self, rate_index=15):
        self.pcm = []                                   # 解码后的采样，取值 0~127
        self.rate = CPU_CLOCK / DMC_CYCLES[rate_index]  # 每秒播放多少 bit
        self.pos = 0.0

    def load(self, pcm):
        self.pcm = pcm

    def play_note(self, buf, start, length, note):
        self.pos = 0.0                                  # 每次触发都从头播放
        step = self.rate / SAMPLE_RATE
        for i in range(length):
            index = int(self.pos)
            if index >= len(self.pcm):                  # 采样放完就静音
                break
            buf[start + i] += self.pcm[index]
            self.pos += step


def dmc_encode(pcm):
    """8bit PCM 编成 DMC 的 1bit delta 流：这一位是 1 就 +2，否则 -2"""
    bits, cur = [], 0
    for target in pcm:
        bit = 1 if target > cur else 0
        cur = max(0, min(127, cur + (2 if bit else -2)))
        bits.append(bit)
    data = bytearray()
    for i in range(0, len(bits), 8):                    # 8 个 bit 打包成一个字节，低位先播
        byte = 0
        for j, bit in enumerate(bits[i:i + 8]):
            byte |= bit << j
        data.append(byte)
    return bytes(data)


def dmc_decode(data):
    """1bit delta 流解码回 0~127 的播放序列"""
    out, cur = [], 0
    for byte in data:
        for j in range(8):
            cur = max(0, min(127, cur + (2 if (byte >> j) & 1 else -2)))
            out.append(cur)
    return out
