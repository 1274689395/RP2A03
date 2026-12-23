"""
把一段真实音频（mp3 / wav / flac / m4a / ogg）扒成 NesApu 的五通道乐谱。

    from NesApu.Transcribe import transcribe
    name, bpm, song, stats = transcribe("Music/LifeFlow.mp3")

和早先那版“FFT 分三个频段 + 逐帧自相关”相比，这版的做法是：

    1. 解码成 22050Hz 单声道
    2. 短时傅里叶变换（2048 点 / 256 跳），得到频谱图
    3. 谐波求和：把每个候选音高的 1~12 次谐波能量加起来，得到“音高显著度”，
       这样即使基频很弱（人声、钢琴低音区常见），也能靠泛音认出音高
    4. 用 Viterbi 在时间轴上找一条“又响又连贯”的音高路径（跳跃要受罚），
       得到一条真正像旋律的音高曲线，而不是逐帧乱跳的点
    5. 低音区用同样的办法单独追一条贝斯线
    6. 频谱通量找鼓点，按低/中/高频能量分成底鼓、军鼓、踩镲
    7. 用鼓点自相关估 BPM，再把所有音符对齐到 1/32 拍网格

输出的 song 字典可以直接交给 Song.render_channels 渲染。
"""

import os
import subprocess
import tempfile
import time
import wave

import numpy as np

TARGET_SR = 22050        # 分析用采样率
N_FFT = 2048             # 93ms 一帧，低音也有足够的频率分辨率
HOP = 256                # 11.6ms 一帧
FRAME_RATE = TARGET_SR / HOP

MELODY_RANGE = (45, 93)  # A2 ~ A6，人声和主旋律基本都在这里
BASS_RANGE = (26, 48)    # D1 ~ C3

GRID = 0.125             # 量化网格：1/8 拍，也就是 1/32 音符
TAIL = 0.05              # 音符最短长度（秒）


# ---------------------------------------------------------------- 解码
def _decode_with_soundfile(path):
    import soundfile as sf
    data, sr = sf.read(path, dtype="float32", always_2d=True)
    return data.mean(axis=1), sr


class Cancelled(Exception):
    """用户按了「中止」"""


def _check(cancel):
    """每个阶段开始时看一眼有没有被中止；解码时的 ffmpeg 会被直接杀掉"""
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def _decode_with_ffmpeg(path, cancel=None):
    """soundfile 打不开的格式（比如 m4a）交给 ffmpeg"""
    wav_path = os.path.join(tempfile.gettempdir(), "nes_apu_decode.wav")
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-i", path, "-ac", "1",
                             "-ar", str(TARGET_SR), "-sample_fmt", "s16", wav_path])
    while proc.poll() is None:
        if cancel is not None and cancel.is_set():
            proc.kill()
            proc.wait()
            raise Cancelled()
        time.sleep(0.05)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 解码失败（退出码 {proc.returncode}）")
    with wave.open(wav_path) as w:
        sr = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return data.astype(np.float32) / 32768.0, sr


def load_audio(path, cancel=None):
    """把任意音频读成 22050Hz 单声道 float32"""
    errors = []
    for reader in (_decode_with_soundfile, _decode_with_ffmpeg):
        try:
            data, sr = (reader(path) if reader is _decode_with_soundfile
                        else reader(path, cancel))
            break
        except Exception as exc:                     # 换下一种解码器
            errors.append(f"{reader.__name__}: {exc}")
    else:
        raise RuntimeError("这个文件解不开（m4a/aac 需要先装 ffmpeg，或者先转成 mp3/wav）：\n"
                           + "\n".join(errors))

    if data.ndim > 1:
        data = data.mean(axis=1)
    return resample(data.astype(np.float32), sr)


def resample(data, sr, target=TARGET_SR):
    """先低通（去掉会混叠的高频）再线性插值到目标采样率"""
    if sr == target:
        return data
    n = 65
    taps = np.hamming(n)
    kernel = np.sinc(2 * 0.45 * target / sr * (np.arange(n) - (n - 1) / 2)) * taps
    kernel /= kernel.sum()
    filtered = np.convolve(data, kernel.astype(np.float32), mode="same")
    positions = np.arange(0, len(data), sr / target)
    return np.interp(positions, np.arange(len(data)), filtered).astype(np.float32)


# ---------------------------------------------------------------- 频谱
def stft(data):
    """返回幅度谱 (频点 × 帧)，分块做 rfft，避免一次吃掉几百 MB"""
    window = np.hanning(N_FFT).astype(np.float32)
    count = 1 + max(0, (len(data) - N_FFT)) // HOP
    out = np.empty((N_FFT // 2 + 1, count), dtype=np.float32)
    block = 256
    for start in range(0, count, block):
        stop = min(start + block, count)
        index = np.arange(start, stop) * HOP
        frames = data[index[:, None] + np.arange(N_FFT)[None, :]] * window
        out[:, start:stop] = np.abs(np.fft.rfft(frames, axis=1)).T
    return out


def frame_energy(mag):
    """每帧的响度，用谱的能量近似，省得再扫一遍时域"""
    return np.sqrt((mag ** 2).mean(axis=0))


def chroma(mag):
    """12 维色度：把各个频点按音名折叠起来，用来认和弦、判调、做对比"""
    freqs = np.fft.rfftfreq(N_FFT, 1 / TARGET_SR)
    keep = freqs > 55
    pitch = 12 * np.log2(freqs[keep] / 440.0)
    table = np.zeros((12, N_FFT // 2 + 1), dtype=np.float32)
    rows = np.round(pitch).astype(int) % 12
    for pc in range(12):
        table[pc, np.nonzero(keep)[0][rows == pc]] = 1.0
    out = table @ mag
    return out / (out.sum(axis=0, keepdims=True) + 1e-9)


def salience_matrix(low, high, harmonics=12, decay=0.84):
    """
    候选音高 × 频点的权重矩阵。W[i] @ 频谱 = 第 i 个候选音高的显著度。
    每个候选音高把自己的 1 次、2 次、3 次……谐波位置都点亮，权重逐次衰减。
    """
    notes = np.arange(low, high + 1)
    freqs = 440.0 * 2 ** ((notes - 69) / 12.0)
    bin_hz = TARGET_SR / N_FFT
    bins = N_FFT // 2 + 1
    weights = np.zeros((len(notes), bins), dtype=np.float32)

    for row, freq in enumerate(freqs):
        for h in range(1, harmonics + 1):
            target = freq * h
            if target > TARGET_SR / 2 * 0.97:
                break
            position = target / bin_hz
            left = int(position)
            frac = position - left
            weight = decay ** (h - 1)
            weights[row, left] += weight * (1 - frac)
            if left + 1 < bins:
                weights[row, left + 1] += weight * frac
        total = weights[row].sum()
        if total:
            weights[row] /= total
    return notes, weights


def viterbi(score, penalty=0.32, stay_bonus=0.0):
    """
    在“每帧每个候选音高的得分”里找一条总分最高的路径。
    跳得越远扣越多分，所以追出来的是连贯的旋律而不是抖动的噪点。
    """
    states, frames = score.shape
    dist = -penalty * np.abs(np.arange(states)[:, None] - np.arange(states)[None, :])
    if stay_bonus:
        dist += stay_bonus * np.eye(states)
    back = np.zeros((states, frames), dtype=np.int16)

    best = score[:, 0].copy()
    for t in range(1, frames):
        candidate = best[:, None] + dist
        choice = candidate.argmax(axis=0)
        best = score[:, t] + candidate[choice, np.arange(states)]
        back[:, t] = choice

    path = np.empty(frames, dtype=np.int16)
    path[-1] = int(best.argmax())
    for t in range(frames - 1, 0, -1):
        path[t - 1] = back[path[t], t]
    return path


def normalise(score):
    """每帧归一到 0~1，避免响的段落完全压住安静的段落"""
    peak = score.max(axis=0, keepdims=True)
    return score / (peak + 1e-9)


def median_filter(values, size=5):
    """中值滤波，抹掉音高曲线上的毛刺（不用 scipy）"""
    pad = size // 2
    padded = np.pad(values.astype(np.float32), pad, mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, size)
    return np.median(windows, axis=1)


def track_voice(mag, low, high, penalty=0.32, weights=None, harmonics=12, decay=0.84,
                tilt=0.0):
    """
    追一条声部：返回每帧的 MIDI 音高和该帧的显著度。

    tilt 是“偏爱高音”的倾向（每个半音加多少分）。给旋律用一点点，
    就能在“低音区的泛音也很响”时优先抓真正的高声部。
    """
    if weights is None:
        notes, weights = salience_matrix(low, high, harmonics, decay)
    strength = normalise(weights @ mag)
    if tilt:
        strength = strength + tilt * np.arange(len(notes), dtype=np.float32)[:, None]
    path = viterbi(strength, penalty)
    pitch = notes[path].astype(np.float32)
    confidence = strength[path, np.arange(len(path))]
    return pitch, confidence


# ---------------------------------------------------------------- 鼓
def onset_envelope(mag):
    """频谱通量：每帧比上一帧“多出来”的能量，鼓点处会突然冒尖"""
    logmag = np.log1p(mag * 10)
    flux = np.maximum(0, np.diff(logmag, axis=1)).mean(axis=0)
    flux = np.concatenate(([0.0], flux)).astype(np.float32)
    return flux


def pick_peaks(flux, frame_rate=FRAME_RATE, min_gap=0.06, delta=0.9):
    """找通量的局部峰：超过“近一秒中位数 + delta 倍离散度”才算一次敲击"""
    width = int(frame_rate * 1.0) | 1
    padded = np.pad(flux, width // 2, mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, width)
    local = np.median(windows, axis=1)
    spread = windows.std(axis=1)
    threshold = local + delta * spread + 1e-6

    peaks = np.nonzero((flux > threshold) & (flux >= np.roll(flux, 1))
                       & (flux >= np.roll(flux, -1)))[0]
    picked, last = [], -1e9
    for index in peaks:
        if index - last >= min_gap * frame_rate:
            picked.append(int(index))
            last = index
    return np.array(picked)


def band_energies(mag):
    """低/中/高三个频段的能量，用来判断是底鼓、军鼓还是踩镲"""
    freqs = np.fft.rfftfreq(N_FFT, 1 / TARGET_SR)
    bands = []
    for low, high in ((30, 160), (160, 2500), (2500, TARGET_SR / 2)):
        rows = (freqs >= low) & (freqs < high)
        bands.append(np.sqrt((mag[rows] ** 2).sum(axis=0)))
    return bands


def drum_hits(mag, flux, strength_floor=70):
    """
    鼓点三分类，直接给出噪声通道和 DMC 通道要敲的位置：
        高频多 -> 踩镲（噪声 1 档）  中频多 -> 军鼓（噪声 8 档）  低频多 -> 底鼓（DMC）
    太弱的起音扔掉，免得鼓点糊成一片。
    """
    peaks = pick_peaks(flux)
    if not len(peaks):
        return [], [], peaks
    low, mid, high = band_energies(mag)
    strength = flux[peaks]
    keep = strength >= np.percentile(strength, strength_floor)

    noise_hits, kick_hits = [], []
    total = (low[peaks] + mid[peaks] + high[peaks]) + 1e-9
    for position, index in enumerate(peaks):
        if not keep[position]:
            continue
        time = index / FRAME_RATE
        low_share = low[index] / total[position]
        mid_share = mid[index] / total[position]
        high_share = high[index] / total[position]
        if high_share > 0.12 and high_share > low_share:
            noise_hits.append((time, 1))                  # 踩镲
        elif mid_share > 0.35:
            noise_hits.append((time, 8))                  # 军鼓
        elif low_share > 0.45:
            kick_hits.append((time, 0))                   # 底鼓
    return noise_hits, kick_hits, peaks[keep]


# ---------------------------------------------------------------- 和声
TRIADS = []
for root in range(12):
    TRIADS.append((root, (0, 4, 7)))        # 大三和弦
    TRIADS.append((root, (0, 3, 7)))        # 小三和弦


def smooth_chroma(ch, seconds=0.25):
    """在时间轴上做一次平滑，免得和声一帧一变"""
    width = max(3, int(seconds * FRAME_RATE) | 1)
    kernel = np.hanning(width + 2)[1:-1]
    kernel /= kernel.sum()
    out = np.empty_like(ch)
    for row in range(ch.shape[0]):
        out[row] = np.convolve(ch[row], kernel, mode="same")
    return out


def detect_chords(ch, frames, bass_classes=None):
    """
    给每个网格点挑一个最像的三和弦（根音 + 大三/小三）。
    贝斯的音级很可靠，根音和它对上就加一点分——和弦的根音绝大多数时候就在低音上。
    """
    chords = []
    for position, frame in enumerate(frames):
        column = ch[:, frame]
        best, best_score = (0, (0, 4, 7)), -1e9
        for root, offsets in TRIADS:
            inside = [(root + o) % 12 for o in offsets]
            score = column[inside].sum() - 0.35 * (column.sum() - column[inside].sum())
            if bass_classes is not None and root == bass_classes[position]:
                score += 0.2
            if score > best_score:
                best, best_score = (root, offsets), score
        chords.append(best)
    return chords


def hold_chords(chords, min_repeat=2):
    """太短的和弦（还没站稳就换）并到前一个和弦上，减少抖动"""
    if not chords:
        return chords
    out = list(chords)
    index = 0
    while index < len(out):
        stop = index
        while stop < len(out) and out[stop] == out[index]:
            stop += 1
        if stop - index < min_repeat and index > 0:
            out[index:stop] = [out[index - 1]] * (stop - index)
        index = stop
    return out


# ---------------------------------------------------------------- 音高 -> 音符
def runs(values):
    """把 [1,1,2,2,2,3] 拆成 [(0,2,1), (2,5,2), (5,6,3)]"""
    values = np.asarray(values)
    if not len(values):
        return []
    change = np.nonzero(np.diff(values))[0] + 1
    starts = np.concatenate(([0], change))
    ends = np.concatenate((change, [len(values)]))
    return [(int(s), int(e), int(values[s])) for s, e in zip(starts, ends)]


def pitch_to_events(pitch, active, min_frames=3, merge_gap=5):
    """音高曲线 -> [(开始秒, 结束秒, MIDI)]，顺手合并被抖开的同音"""
    note = np.where(active, np.round(pitch).astype(np.int16), 0)
    events = []
    for start, end, value in runs(note):
        if value == 0:
            continue
        if events and events[-1][2] == value and start - events[-1][1] <= merge_gap:
            events[-1] = (events[-1][0], end, value)
        else:
            events.append([start, end, value])
    events = [e for e in events if e[1] - e[0] >= min_frames]

    out = []
    for start, end, value in events:
        out.append((start * HOP / TARGET_SR, end * HOP / TARGET_SR, value))
    return out


def fit_octave(events, low, high):
    """整体挪八度，让旋律落在芯片听起来最舒服的音域里"""
    if not events:
        return events
    middle = float(np.median([e[2] for e in events]))
    centre = (low + high) / 2
    shift = 12 * int(round((centre - middle) / 12))
    return [(s, e, max(0, min(127, n + shift))) for s, e, n in events]


def legato(events, max_gap=0.09, min_length=0.09):
    """把相邻音符之间的细小空隙连起来，别让旋律听起来全是断音"""
    if not events:
        return events
    out = [list(events[0])]
    for start, end, note in events[1:]:
        previous = out[-1]
        if 0 <= start - previous[1] <= max_gap:
            previous[1] = start
        out.append([start, end, note])
    for event in out:                              # 太短的音补到最短长度
        event[1] = max(event[1], event[0] + min_length)
    return [tuple(event) for event in out]


def quantize(events, bpm, grid=GRID):
    """秒 -> 拍，对齐到 1/8 拍的网格上，同时补齐休止符"""
    if not events:
        return []
    track, cursor = [], 0.0
    for start, end, value in events:
        begin = round((start * bpm / 60) / grid) * grid
        length = max(grid, round(((end - start) * bpm / 60) / grid) * grid)
        begin = max(begin, 0.0, cursor)
        if begin > cursor:
            track.append((None, round(begin - cursor, 3)))
        track.append((value, round(length, 3)))
        cursor = begin + length
    return track


# ---------------------------------------------------------------- 节拍
def estimate_tempo(flux, low=60, high=190):
    """用鼓点的自相关估速度，顺带把网格相位对齐到第一个重音"""
    signal = flux - flux.mean()
    size = 1 << (2 * len(signal) - 1).bit_length()          # 用 FFT 算自相关，比直接卷快得多
    spectrum = np.fft.rfft(signal, size)
    corr = np.fft.irfft(spectrum * np.conj(spectrum), size)[:len(signal)]
    corr = corr / (corr[0] + 1e-9)
    lags = np.arange(len(corr))
    bpms = 60 * FRAME_RATE / np.maximum(lags, 1)
    usable = (bpms >= low) & (bpms <= high) & (lags > 0)

    prior = np.exp(-0.5 * (np.log2(bpms / 120.0) / 0.55) ** 2)      # 偏爱常见速度
    score = corr * prior
    score[~usable] = -1e9
    bpm = float(bpms[int(np.argmax(score))])

    period = 60 * FRAME_RATE / bpm                                  # 一拍多少帧
    best_phase, best_gain = 0.0, -1e9
    for offset in np.arange(0, period, 1.0):                        # 相位用一帧的精度就够了
        positions = np.round(np.arange(offset, len(flux), period)).astype(int)
        positions = positions[positions < len(flux)]
        gain = float(flux[positions].sum())
        if gain > best_gain:
            best_phase, best_gain = offset, gain
    return bpm, best_phase / FRAME_RATE


# ---------------------------------------------------------------- 组装乐谱
def place(pitch_class, low, high):
    """把音级放进 [low, high] 之间最合适的那个八度"""
    note = low + (pitch_class - low) % 12
    if note > high:
        note -= 12
    return note


def arpeggio_track(chords, active=None, offset_beats=0.0, beats_per_chord=1.0, levels=None):
    """
    和弦 -> 琶音。NES 的方波同时只能发一个音，要把和弦弹出来就靠快速琶音：
    响的地方每拍四个十六分音符（根音-三度-五度-高八度根音），
    曲子变轻的地方自动减成两个音、一个音，甚至休止——这样才有原曲的强弱起伏。
    """
    track = []
    if offset_beats > 0:                                    # 第一拍之前留一小段休止
        track.append((None, round(offset_beats, 3)))
    for index, (root, offsets) in enumerate(chords):
        if active is not None and not active[index]:
            track.append((None, round(beats_per_chord, 4)))
            continue
        order = [0, 1, 2, 3]
        if levels is not None:
            ratio = levels[index]
            if ratio < 0.55:                                # 很轻的段落干脆不弹
                track.append((None, round(beats_per_chord, 4)))
                continue
            if ratio < 0.8:
                order = [0]
            elif ratio < 1.05:
                order = [0, 2]

        tones = sorted((root + offset) % 12 for offset in offsets)
        pitches = [place(tone, 55, 70) for tone in tones]        # G3 ~ A#4 之间
        pitches.append(pitches[0])                              # 最后回到根音
        span = beats_per_chord / len(order)
        for slot in order:
            track.append((pitches[slot], round(span, 4)))
    return track


def hits_to_track(hits, bpm, length=0.25):
    """鼓点时间 -> [(档位, 拍数)]，对齐网格，鼓点之间补休止"""
    track, cursor = [], 0.0
    for time, value in sorted(hits):
        begin = round((time * bpm / 60) / GRID) * GRID
        if begin < cursor:                          # 落在已经占用的格子里就丢掉
            continue
        if begin > cursor:
            track.append((None, round(begin - cursor, 3)))
        track.append((value, length))
        cursor = begin + length
    return track


def chord_frames(chroma_map, bpm, phase, duration, bass_pitch=None):
    """按拍取色度，返回每拍的和弦以及拍数"""
    beats = max(1, int(duration * bpm / 60))
    frames = np.clip(((phase + np.arange(beats) * 60 / bpm) * FRAME_RATE).astype(int),
                     0, chroma_map.shape[1] - 1)
    bass_classes = None
    if bass_pitch is not None:
        bass_classes = np.round(bass_pitch[np.clip(frames, 0, len(bass_pitch) - 1)]).astype(int) % 12
    chords = detect_chords(chroma_map, frames, bass_classes)
    return hold_chords(chords, 2), frames


def active_beats(energy, bpm, phase, duration, gate):
    """每一拍的响度水平：静音的是 0，响的是相对自身中位数的倍数（用来做强弱）"""
    beats = max(1, int(duration * bpm / 60))
    frames = np.clip(((phase + np.arange(beats) * 60 / bpm) * FRAME_RATE).astype(int),
                     0, len(energy) - 1)
    loud = energy[frames]
    level = loud / (float(np.median(loud[gate[frames]])) + 1e-9) if gate[frames].any() else loud * 0
    return gate[frames], level


def transcribe(path, progress=None, bpm=None, cancel=None):
    """
    音频 -> (曲名, BPM, song, 统计文字)。

    progress 会收到 ("progress", "文字")，界面拿它更新状态栏。
    cancel 是 threading.Event：置位后尽快停下并抛 Cancelled，
    粒度是"一个分析阶段"，重活集中在几步 numpy 调用里，所以中止最多等一两秒。
    """
    notify = progress or (lambda message: None)

    _check(cancel)
    notify(("progress", "正在解码音频…"))
    data = load_audio(path, cancel)
    _check(cancel)
    duration = len(data) / TARGET_SR
    if duration < 1.0:
        raise RuntimeError("音频太短了，至少要 1 秒")

    notify(("progress", "正在分析频谱…"))
    mag = stft(data)
    _check(cancel)
    flux = onset_envelope(mag)
    if bpm is None:
        bpm, phase = estimate_tempo(flux)
    else:
        _, phase = estimate_tempo(flux)

    notify(("progress", "正在追踪旋律和贝斯…"))
    energy = frame_energy(mag)
    gate = energy > max(float(np.percentile(energy, 90)) * 0.06, 1e-4)

    _check(cancel)
    melody, _ = track_voice(mag, 58, 88, penalty=0.35, harmonics=8, decay=0.75, tilt=0.02)
    melody = median_filter(melody, 5)
    melody_events = fit_octave(legato(pitch_to_events(melody, gate)), 60, 79)

    _check(cancel)
    bass, _ = track_voice(mag, 26, 48, penalty=0.5, harmonics=6, decay=0.7, tilt=-0.01)
    bass = median_filter(bass, 7)
    bass_events = legato(pitch_to_events(bass, gate, min_frames=5))
    if bass_events and np.median([e[2] for e in bass_events]) < 36:
        bass_events = [(s, e, n + 12) for s, e, n in bass_events]   # 低到听不见，整体升八度

    notify(("progress", "正在识别和声…"))
    _check(cancel)
    chroma_map = smooth_chroma(chroma(mag))
    chords, _ = chord_frames(chroma_map, bpm, phase, duration, bass)
    active, level = active_beats(energy, bpm, phase, duration, gate)

    notify(("progress", "正在找鼓点…"))
    _check(cancel)
    noise_hits, kick_hits, peaks = drum_hits(mag, flux)

    notify(("progress", "正在整理乐谱…"))
    _check(cancel)
    song = {
        "pulse1": quantize(melody_events, bpm),
        "pulse2": arpeggio_track(chords, active, offset_beats=phase * bpm / 60, levels=level),
        "triangle": quantize(bass_events, bpm),
        "noise": hits_to_track(noise_hits, bpm, length=0.125),
        "dmc": hits_to_track(kick_hits, bpm, length=0.25),
    }

    name = os.path.splitext(os.path.basename(path))[0]
    stats = (f"BPM {bpm:.0f} · 旋律 {len(melody_events)} 音 · 贝斯 {len(bass_events)} 音 · "
             f"鼓点 {len(noise_hits) + len(kick_hits)} 个")
    return name, round(bpm, 1), song, stats
