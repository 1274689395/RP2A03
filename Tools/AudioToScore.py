"""
把一段真实音频（mp3 / flac / m4a / wav）分析成 NesApu 的五通道乐谱。

    pip install numpy
    python Tools/AudioToScore.py 生命流.mp3 Scores/ShengMingLiu.json
    python -m NesApu gui Scores/ShengMingLiu.json

思路（尽量简单）：
    1. 用 ffmpeg 解码成 22050Hz 单声道，慢一点但够用
    2. 用 FFT 把音频切成三段：低频（贝斯）、中频（旋律）、高频（鼓）
    3. 每 23ms 取一帧，用自相关估音高，能量太小的帧当静音
    4. 连续相同音高的帧合并成一个音符，再按估计出的 BPM 对齐到十六分音符
    5. 高频段的能量突变当鼓点，交给噪声通道；强拍交给 DMC

这是“粗扒”，不是专业制谱。流行歌的和声、混响、人声会让音高检测出错，
转出来要当草稿看，再手工修。
"""

import math
import os
import subprocess
import sys
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from NesApu import save_score

TARGET_SR = 22050          # 分析用的采样率，越低越快
FRAME = 1024               # 每帧 46ms，够放下 55Hz 的一个周期
HOP = 512                  # 每 23ms 一帧
LOW_CUT, HIGH_CUT = 220, 3000    # 低/中/高频的分界
GRID = 0.25                # 对齐到十六分音符


def decode(path, wav_path):
    """任何格式都先转成 16bit 单声道 wav，省得自己写解码器"""
    if path.lower().endswith(".wav"):
        return path
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", path,
                    "-ac", "1", "-ar", str(TARGET_SR), "-sample_fmt", "s16", wav_path],
                   check=True)
    return wav_path


def read_mono(path):
    """读 wav 成 -1~1 的 numpy 数组，顺便转单声道、统一采样率"""
    with wave.open(path) as w:
        channels, sr, count = w.getnchannels(), w.getframerate(), w.getnframes()
        data = np.frombuffer(w.readframes(count), dtype=np.int16) / 32768.0
    if channels == 2:
        data = data.reshape(-1, 2).mean(axis=1)
    if sr != TARGET_SR:                      # 直接抽点，够用
        step = sr / TARGET_SR
        data = data[(np.arange(int(len(data) / step)) * step).astype(int)]
    return data


def split_bands(data):
    """用 FFT 把音频分成低、中、高三段，返回三个和原音频等长的数组"""
    spectrum = np.fft.rfft(data)
    freqs = np.fft.rfftfreq(len(data), 1 / TARGET_SR)

    def keep(low, high):
        mask = (freqs >= low) & (freqs < high)
        return np.fft.irfft(spectrum * mask, len(data))

    return keep(0, LOW_CUT), keep(LOW_CUT, HIGH_CUT), keep(HIGH_CUT, TARGET_SR / 2)


def frame_pitch(frame, fmin=55, fmax=1200):
    """自相关估音高。返回 (频率, 音量)，静音或没把握时频率为 0"""
    frame = frame - frame.mean()
    volume = float(np.sqrt((frame ** 2).mean()))
    if volume < 0.01:
        return 0.0, volume

    corr = np.correlate(frame, frame, mode="full")[len(frame) - 1:]
    corr = corr / (len(frame) - np.arange(len(frame)))   # 重叠越少乘的项越少，先拉平这个偏差
    corr = corr / corr[0]
    low, high = int(TARGET_SR / fmax), int(TARGET_SR / fmin)
    window = corr[low:high]
    peak = window.max()
    if peak < 0.3:                            # 相关性太差，认为没有明确音高
        return 0.0, volume

    # 从短 lag 往长 lag 找第一个“局部极大且足够高”的位置：
    # 低音在很短 lag 上相关性也很高，不要求局部极大就会被误判成高音
    for lag in range(1, len(window) - 1):
        above = window[lag] >= 0.9 * peak
        bigger_than_neighbors = window[lag] >= window[lag - 1] and window[lag] >= window[lag + 1]
        if above and bigger_than_neighbors:
            return TARGET_SR / (low + lag), volume
    return TARGET_SR / (low + int(np.argmax(window))), volume


def analyze_notes(data, fmin, fmax):
    """逐帧分析，把连续相同音高的帧合并成音符，返回 [(开始秒, 结束秒, MIDI 音高)]"""
    notes, current = [], None
    hop_time = HOP / TARGET_SR
    for i in range(0, len(data) - FRAME, HOP):
        freq, _ = frame_pitch(data[i:i + FRAME], fmin, fmax)
        midi = 0 if freq == 0 else 69 + 12 * math.log2(freq / 440)
        time = i / TARGET_SR

        if current and midi and abs(midi - current["midi"]) < 0.7:
            current["end"] = time + hop_time
        else:
            if current:
                notes.append(current)
            current = {"start": time, "end": time + hop_time, "midi": midi} if midi else None

    if current:
        notes.append(current)
    return [(n["start"], n["end"], round(n["midi"]))
            for n in notes if n["end"] - n["start"] > 0.08]


def estimate_bpm(data):
    """用音量包络的自相关猜速度：找 60~200 BPM 里最明显的周期"""
    frames = np.array([np.sqrt((data[i:i + FRAME] ** 2).mean())
                       for i in range(0, len(data) - FRAME, HOP)])
    frames = frames - frames.mean()
    corr = np.correlate(frames, frames, mode="full")[len(frames) - 1:]
    fps = TARGET_SR / HOP
    low, high = int(fps * 60 / 200), int(fps * 60 / 60)
    lag = low + int(np.argmax(corr[low:high]))
    return 60 * fps / lag


def find_onsets(high_band):
    """高频段音量突然变大的地方就是鼓点，返回秒数列表"""
    frames = np.array([np.sqrt((high_band[i:i + FRAME] ** 2).mean())
                       for i in range(0, len(high_band) - FRAME, HOP)])
    changes = np.diff(frames)
    threshold = changes.mean() + 1.5 * changes.std()
    onsets, last = [], -99
    for i, change in enumerate(changes):
        time = i * HOP / TARGET_SR
        if change > threshold and time - last > 0.12:
            onsets.append((time, change))
            last = time
    return onsets


def to_track(notes, bpm, transpose=0):
    """音符列表 -> [(音高, 拍数)]，空缺补休止符"""
    seconds_per_beat = 60 / bpm
    track, time = [], 0.0
    for start, end, midi in notes:
        begin = round(start / seconds_per_beat / GRID) * GRID
        length = max(GRID, round((end - start) / seconds_per_beat / GRID) * GRID)
        if begin < time:
            begin = time
        if begin > time:
            track.append((None, round(begin - time, 3)))
        track.append((midi + transpose, length))
        time = begin + length
    return track


def onsets_to_track(onsets, bpm, values):
    """鼓点 -> [(音高, 拍数)]，每个鼓点响十六分音符"""
    seconds_per_beat = 60 / bpm
    track, time = [], 0.0
    for i, (start, _) in enumerate(onsets):
        begin = round(start / seconds_per_beat / GRID) * GRID
        if begin < time:
            continue
        if begin > time:
            track.append((None, round(begin - time, 3)))
        track.append((values[i % len(values)], GRID))
        time = begin + GRID
    return track


def convert(path, output):
    wav_path = os.path.join("/tmp", "nes_apu_input.wav")
    data = read_mono(decode(path, wav_path))
    seconds = len(data) / TARGET_SR
    print(f"已解码：{seconds:.1f} 秒")

    bass_band, melody_band, high_band = split_bands(data)

    print("正在估计速度…")
    bpm = round(estimate_bpm(data))
    print(f"估计 BPM = {bpm}")

    print("正在分析贝斯和旋律…")
    bass = analyze_notes(bass_band, fmin=40, fmax=250)      # 贝斯音域
    melody = analyze_notes(melody_band, fmin=180, fmax=1200)  # 旋律音域
    print(f"贝斯 {len(bass)} 个音，旋律 {len(melody)} 个音")

    print("正在找鼓点…")
    onsets = find_onsets(high_band)
    print(f"找到 {len(onsets)} 个鼓点")

    # 鼓点里能量最大的一批当底鼓交给 DMC，其余交给噪声
    strong = [o for o in onsets if o[1] > np.percentile([c for _, c in onsets], 70)] if onsets else []
    soft = [o for o in onsets if o not in strong]

    song = {
        "pulse1": to_track(melody, bpm),
        "pulse2": to_track(melody, bpm, transpose=-12),
        "triangle": to_track(bass, bpm),
        "noise": onsets_to_track(soft, bpm, [0, 7]),
        "dmc": onsets_to_track(strong, bpm, [0]),
    }
    save_score(song, output, name=os.path.splitext(os.path.basename(path))[0], bpm=bpm)
    print(f"已保存 {output}")
    print(f"接着运行：python -m NesApu gui {output}")


if __name__ == "__main__":
    convert(sys.argv[1], sys.argv[2])
