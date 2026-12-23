"""
混音与导出：把五个通道的声音合成一个波形，再写成 wav 文件。

全部用 numpy 做向量运算，五条 700 万采样点的轨道混起来不到 0.3 秒。
"""

import math
import wave

import numpy as np

from .Channels import SAMPLE_RATE

BLOCK = 1 << 14                 # 高通滤波分块长度，块内用累加和代替逐点递推
SPEAKER_CUTOFF = 5000.0         # 电视喇叭/输出级惯性的等效截止频率
SPEAKER_TAPS = 96               # 指数响应截断长度（约 8 个时间常数）


def high_pass(buf, cutoff=37.0, sr=SAMPLE_RATE):
    """
    真机输出端的一阶高通滤波，用来去掉直流偏置。

    递推式是 y[n] = a * (y[n-1] + x[n] - x[n-1])，本来是逐点循环。
    这里换一种等价写法：把每块的递推展开成加权求和，用累加和一次算完，
    结果和逐点循环完全一致（差异只有浮点舍入级别）。
    """
    buf = np.asarray(buf, dtype=np.float64)
    a = math.exp(-2 * math.pi * cutoff / sr)
    rise = 2 * math.pi * cutoff / sr                 # = -ln(a)，用来把权重拉回 1 附近
    index = np.arange(min(BLOCK, len(buf)))
    fade_in = np.exp(rise * index)                   # a 的 -k 次方
    fade_out = np.exp(-rise * (index + 1))           # a 的 k+1 次方

    out = np.empty_like(buf)
    prev, y = 0.0, 0.0
    for start in range(0, len(buf), BLOCK):
        block = buf[start:start + BLOCK]
        steps = np.diff(block, prepend=prev)         # x[n] - x[n-1]
        prev = block[-1]
        acc = y + np.cumsum(steps * fade_in[:len(block)])
        y = float(fade_out[len(block) - 1] * acc[-1])
        out[start:start + len(block)] = fade_out[:len(block)] * acc
    return out


def speaker_kernel(cutoff=SPEAKER_CUTOFF, taps=SPEAKER_TAPS, poles=2):
    """模拟喇叭惯性的因果低通核：两级 RC 串联的指数响应

    不用线性相位（窗函数 sinc）的原因：那种滤波器会在跳变“之前”就开始塌陷
    （Gibbs 预振铃），物理上不存在——纸盆不可能在电压还没变时就先动。
    RC 是因果的，跳变之后指数逼近新值，和示波器上真实喇叭的输出一致。
    """
    alpha = 1 - math.exp(-2 * math.pi * cutoff / SAMPLE_RATE)
    kernel = alpha * (1 - alpha) ** np.arange(taps)
    for _ in range(poles - 1):
        kernel = np.convolve(kernel, kernel)
    return (kernel / kernel.sum()).astype(np.float32)


SPEAKER_KERNEL = speaker_kernel()
SPEAKER_ALPHA = 1 - math.exp(-2 * math.pi * SPEAKER_CUTOFF / SAMPLE_RATE)
POLE_BLOCK = 512                 # 一极滤波每块的长度，块内展开成累加和

_weights = {}


def _pole_weights(alpha, block=POLE_BLOCK):
    """块内展开要用的 beta^k 和 beta^-k，同一个 alpha 只算一次"""
    key = (alpha, block)
    if key not in _weights:
        beta = 1.0 - alpha
        k = np.arange(block)
        _weights[key] = (np.power(beta, k), np.power(1.0 / beta, k))
    return _weights[key]


def one_pole(samples, alpha, block=POLE_BLOCK):
    """一极低通 y[n] = y[n-1] + alpha * (x[n] - y[n-1])，因果、只依赖过去

    逐点递推在 Python 里太慢，而整首一次性展开成累加和又会因为权重 beta^-n 溢出，
    所以按 512 个采样一块：块内用 cumsum 一次算完，块与块之间只传一个 y 值。
    """
    data = np.asarray(samples, dtype=np.float64)
    out = np.empty_like(data)
    beta_pow, weight = _pole_weights(alpha, block)
    beta = 1.0 - alpha
    y = 0.0
    for start in range(0, len(data), block):
        piece = data[start:start + block]
        n = len(piece)
        acc = np.cumsum(piece * weight[:n])           # sum_j x[j] * beta^-j
        out[start:start + n] = alpha * beta_pow[:n] * acc + beta_pow[:n] * beta * y
        y = out[start + n - 1]
    return out


def speaker_filter(samples):
    """给整首曲子加喇叭惯性：两级 RC 串联（就是 SPEAKER_KERNEL 那个核）

    等价于跟那个 191 抽头的核做卷积，但直接跑两遍一极滤波就够了，
    700 万采样点从 1.2 秒降到 0.35 秒，结果差在 1e-9 量级。
    """
    return one_pole(one_pole(samples, SPEAKER_ALPHA), SPEAKER_ALPHA).astype(np.float32)


def normalize(buf, peak=0.9):
    """整体缩放到指定峰值，避免削波"""
    buf = np.asarray(buf, dtype=np.float32)
    scale = float(np.abs(buf).max()) or 1.0
    return buf * (peak / scale)


def mix(channels):
    """channels 是 render_channels 用的那个字典，返回 -1~1 的最终波形

    用的是 2A03 的非线性混音公式：两个方波走一路，三角波/噪声/DMC 走另一路，
    两路都不是简单相加，音量越大“压缩感”越明显——这就是那个味儿。

    分母为零时会自然得到 0（95.88 / inf），所以整段一起算，
    不用先挑出“有声音的采样点”——省掉两次几百万元素的布尔索引复制。
    """
    pulse = channels["pulse1"] + channels["pulse2"]
    tnd = (channels["triangle"] / 8227 + channels["noise"] / 12241
           + channels["dmc"] / 22638)

    with np.errstate(divide="ignore", invalid="ignore"):
        pulse_out = (95.88 / (8128 / pulse + 100)).astype(np.float64)
        tnd_out = (159.79 / (1 / tnd + 100)).astype(np.float64)
    return normalize(high_pass(pulse_out + tnd_out))


def write_wav(path, samples, sr=SAMPLE_RATE):
    """把 -1~1 的浮点波形写成 16bit 单声道 wav"""
    data = np.clip(np.asarray(samples, dtype=np.float32) * 32767, -32767, 32767)
    with wave.open(path, 'w') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data.astype("<i2").tobytes())
