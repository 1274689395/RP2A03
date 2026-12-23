/*
 * 扒谱算法的浏览器版：和 NesApu/Transcribe.py 是同一套流程。
 *
 *     解码好的单声道波形 -> 重采样 22050 -> 短时傅里叶 -> 谐波求和 + Viterbi 追旋律/贝斯
 *     -> 色度认和弦 -> 频谱通量找鼓点 -> 自相关估 BPM -> 量化成五通道乐谱
 *
 * 全部是纯函数，不碰 DOM，可以直接在 Web Worker 里跑：
 *     importScripts('engine.js', 'transcribe.js');
 *     const result = RP2A03T.transcribeFromSamples(mono, 44100, (pct, text) => ...);
 */
(function (root) {
  const TARGET_SR = 22050;
  const N_FFT = 2048;
  const HOP = 256;
  const FRAME_RATE = TARGET_SR / HOP;         // 86.13 帧/秒
  const BINS = N_FFT / 2 + 1;
  const GRID = 0.125;                          // 量化网格：1/32 音符
  const TAIL_LENGTH = 0.05;

  // ------------------------------------------------------------ 基础工具
  const hanning = (n) => {
    const w = new Float32Array(n);
    for (let i = 0; i < n; i++) w[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (n - 1));
    return w;
  };

  const sinc = (x) => (x === 0 ? 1 : Math.sin(Math.PI * x) / (Math.PI * x));

  // Python 的 round 是"四舍六入五成双"，网格对齐要跟它一致，否则节奏会错位
  function pyRound(value) {
    const floor = Math.floor(value);
    const diff = value - floor;
    if (diff > 0.5) return floor + 1;
    if (diff < 0.5) return floor;
    return floor % 2 === 0 ? floor : floor + 1;
  }

  function median(values) {
    const sorted = Float32Array.from(values).sort();
    const middle = sorted.length >> 1;
    return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
  }

  // numpy 的 percentile（线性插值）
  function percentile(values, q) {
    const sorted = Float32Array.from(values).sort();
    if (!sorted.length) return 0;
    const position = (sorted.length - 1) * q / 100;
    const low = Math.floor(position), high = Math.ceil(position);
    if (low === high) return sorted[low];
    return sorted[low] + (sorted[high] - sorted[low]) * (position - low);
  }

  // ------------------------------------------------------------ 重采样
  function resample(data, sr, target = TARGET_SR) {
    if (sr === target) return Float32Array.from(data);
    const n = 21, half = 10;
    const kernel = new Float32Array(n);
    let total = 0;
    for (let i = 0; i < n; i++) {
      const x = 2 * 0.45 * target / sr * (i - half);
      kernel[i] = sinc(x) * (0.54 - 0.46 * Math.cos(2 * Math.PI * i / (n - 1)));
      total += kernel[i];
    }
    for (let i = 0; i < n; i++) kernel[i] /= total;

    const out = new Float32Array(Math.floor(data.length * target / sr));
    const step = sr / target;
    const len = data.length;
    for (let i = 0; i < out.length; i++) {
      const position = i * step;
      const left = Math.floor(position);
      const frac = position - left;
      if (frac === 0) {
        // 44.1k → 22.05k 这类整数步进最常见：只要一个整数位置的滤波值，省掉一半乘加
        let a = 0;
        for (let k = 0; k < n; k++) {
          const index = left + k - half;
          if (index >= 0 && index < len) a += data[index] * kernel[k];
        }
        out[i] = a;
        continue;
      }
      // 先算两个相邻整数位置的滤波值，再线性插值（等价于"先低通再 np.interp"）
      let a = 0, b = 0;
      for (let k = 0; k < n; k++) {
        const indexA = left + k - half, indexB = indexA + 1;
        if (indexA >= 0 && indexA < len) a += data[indexA] * kernel[k];
        if (indexB >= 0 && indexB < len) b += data[indexB] * kernel[k];
      }
      out[i] = a + (b - a) * frac;
    }
    return out;
  }

  // ------------------------------------------------------------ 频谱
  function stft(data) {
    const frames = 1 + Math.max(0, data.length - N_FFT) / HOP | 0;
    const window = hanning(N_FFT);
    const out = new Float32Array(frames * BINS);
    const buffer = new Float64Array(N_FFT);
    const re = new Float64Array(BINS), im = new Float64Array(BINS);
    const rfft = root.RP2A03.rfft;
    for (let f = 0; f < frames; f++) {
      const base = f * HOP;
      for (let i = 0; i < N_FFT; i++) buffer[i] = (data[base + i] || 0) * window[i];
      rfft(buffer, re, im);
      const offset = f * BINS;
      for (let k = 0; k < BINS; k++) out[offset + k] = Math.sqrt(re[k] * re[k] + im[k] * im[k]);
    }
    return { frames, bins: BINS, data: out };
  }

  function frameEnergy(mag) {
    const out = new Float32Array(mag.frames);
    for (let f = 0; f < mag.frames; f++) {
      let sum = 0;
      const offset = f * BINS;
      for (let k = 0; k < BINS; k++) sum += mag.data[offset + k] ** 2;
      out[f] = Math.sqrt(sum / BINS);
    }
    return out;
  }

  const binFreq = (k) => k * TARGET_SR / N_FFT;

  function chroma(mag) {
    // 每个频点属于哪个音级（低于 55Hz 的直接不要）
    const className = new Int8Array(BINS).fill(-1);
    for (let k = 0; k < BINS; k++) {
      const freq = binFreq(k);
      if (freq <= 55) continue;
      const pitch = 12 * Math.log2(freq / 440);
      className[k] = ((Math.round(pitch) % 12) + 12) % 12;
    }
    const out = new Float32Array(12 * mag.frames);
    for (let f = 0; f < mag.frames; f++) {
      const offset = f * BINS;
      const sums = new Float32Array(12);
      for (let k = 0; k < BINS; k++) {
        const pc = className[k];
        if (pc >= 0) sums[pc] += mag.data[offset + k];
      }
      let total = 0;
      for (let i = 0; i < 12; i++) total += sums[i];
      total += 1e-9;
      for (let i = 0; i < 12; i++) out[i * mag.frames + f] = sums[i] / total;
    }
    return out;
  }

  function salienceMatrix(low, high, harmonics = 12, decay = 0.84) {
    // 稀疏权重：每个候选音高只点亮二十几个频点，比稠密矩阵快两个数量级
    const notes = [];
    for (let note = low; note <= high; note++) notes.push(note);
    const binHz = TARGET_SR / N_FFT;
    const rows = notes.map((note) => {
      const freq = 440 * Math.pow(2, (note - 69) / 12);
      const acc = new Map();
      for (let h = 1; h <= harmonics; h++) {
        const target = freq * h;
        if (target > TARGET_SR / 2 * 0.97) break;
        const position = target / binHz;
        const left = Math.floor(position);
        const frac = position - left;
        const weight = Math.pow(decay, h - 1);
        acc.set(left, (acc.get(left) || 0) + weight * (1 - frac));
        if (left + 1 < BINS) acc.set(left + 1, (acc.get(left + 1) || 0) + weight * frac);
      }
      let sum = 0;
      for (const value of acc.values()) sum += value;
      const bins = [], weights = [];
      for (const [bin, value] of acc) {
        if (bin < 0 || bin >= BINS) continue;
        bins.push(bin);
        weights.push(sum ? value / sum : 0);
      }
      return { bins: Int32Array.from(bins), weights: Float32Array.from(weights) };
    });
    return { notes, rows };
  }

  function normalise(score, states, frames) {
    const out = new Float32Array(score.length);
    for (let f = 0; f < frames; f++) {
      let peak = 0;
      for (let s = 0; s < states; s++) peak = Math.max(peak, score[s * frames + f]);
      const scale = peak + 1e-9;
      for (let s = 0; s < states; s++) out[s * frames + f] = score[s * frames + f] / scale;
    }
    return out;
  }

  function viterbi(score, states, frames, penalty) {
    const dist = new Float32Array(states * states);
    for (let i = 0; i < states; i++) {
      for (let j = 0; j < states; j++) dist[i * states + j] = -penalty * Math.abs(i - j);
    }
    const back = new Int16Array(states * frames);
    let best = Float32Array.from(score.subarray(0, states));
    const candidate = new Float32Array(states);
    for (let t = 1; t < frames; t++) {
      const next = new Float32Array(states);
      for (let j = 0; j < states; j++) {
        let top = -1e30, choice = 0;
        for (let i = 0; i < states; i++) {
          const value = best[i] + dist[i * states + j];
          if (value > top) { top = value; choice = i; }
        }
        candidate[j] = top;
        back[j * frames + t] = choice;
        next[j] = score[j * frames + t] + top;
      }
      best = next;
    }
    let last = 0, top = -1e30;
    for (let s = 0; s < states; s++) if (best[s] > top) { top = best[s]; last = s; }
    const path = new Int16Array(frames);
    path[frames - 1] = last;
    for (let t = frames - 1; t > 0; t--) path[t - 1] = back[path[t] * frames + t];
    return path;
  }

  function medianFilter(values, size) {
    const pad = size >> 1;
    const out = new Float32Array(values.length);
    const window = new Float32Array(size);
    for (let i = 0; i < values.length; i++) {
      for (let k = 0; k < size; k++) {
        const index = Math.min(Math.max(i + k - pad, 0), values.length - 1);
        window[k] = values[index];
      }
      out[i] = median(window);
    }
    return out;
  }

  function trackVoice(mag, low, high, penalty, harmonics, decay, tilt) {
    const { notes, rows } = salienceMatrix(low, high, harmonics, decay);
    const states = notes.length, frames = mag.frames;
    const strength = new Float32Array(states * frames);
    for (let f = 0; f < frames; f++) {
      const offset = f * BINS;
      for (let s = 0; s < states; s++) {
        const row = rows[s];
        let sum = 0;
        for (let k = 0; k < row.bins.length; k++) {
          sum += row.weights[k] * mag.data[offset + row.bins[k]];
        }
        strength[s * frames + f] = sum;
      }
    }
    let score = normalise(strength, states, frames);
    if (tilt) {
      for (let s = 0; s < states; s++) {
        const bonus = tilt * s;
        for (let f = 0; f < frames; f++) score[s * frames + f] += bonus;
      }
    }
    const path = viterbi(score, states, frames, penalty);
    const pitch = new Float32Array(frames);
    for (let f = 0; f < frames; f++) pitch[f] = notes[path[f]];
    return pitch;
  }

  // ------------------------------------------------------------ 鼓
  function onsetEnvelope(mag) {
    const flux = new Float32Array(mag.frames);
    for (let f = 1; f < mag.frames; f++) {
      let sum = 0;
      const now = f * BINS, before = (f - 1) * BINS;
      for (let k = 0; k < BINS; k++) {
        const diff = Math.log1p(mag.data[now + k] * 10) - Math.log1p(mag.data[before + k] * 10);
        if (diff > 0) sum += diff;
      }
      flux[f] = sum / BINS;
    }
    return flux;
  }

  function pickPeaks(flux, minGap = 0.06, delta = 0.9) {
    const width = (Math.floor(FRAME_RATE * 1.0) | 1);
    const half = width >> 1;
    const localMedian = new Float32Array(flux.length);
    const spread = new Float32Array(flux.length);
    const window = new Float32Array(width);
    for (let i = 0; i < flux.length; i++) {
      for (let k = 0; k < width; k++) {
        const index = Math.min(Math.max(i + k - half, 0), flux.length - 1);
        window[k] = flux[index];
      }
      const sorted = Float32Array.from(window).sort();
      localMedian[i] = sorted[half];
      let mean = 0;
      for (let k = 0; k < width; k++) mean += window[k];
      mean /= width;
      let variance = 0;
      for (let k = 0; k < width; k++) variance += (window[k] - mean) ** 2;
      spread[i] = Math.sqrt(variance / width);
    }

    const peaks = [];
    let last = -1e9;
    for (let i = 0; i < flux.length; i++) {
      const previous = flux[(i - 1 + flux.length) % flux.length];
      const next = flux[(i + 1) % flux.length];
      if (flux[i] > localMedian[i] + delta * spread[i] + 1e-6
          && flux[i] >= previous && flux[i] >= next) {
        if (i - last >= minGap * FRAME_RATE) { peaks.push(i); last = i; }
      }
    }
    return peaks;
  }

  function bandEnergies(mag) {
    const bands = [[30, 160], [160, 2500], [2500, TARGET_SR / 2]];
    const ranges = bands.map(([low, high]) => {
      const from = Math.max(0, Math.ceil(low / (TARGET_SR / N_FFT)));
      const to = Math.min(BINS, Math.ceil(high / (TARGET_SR / N_FFT)));
      return [from, to];
    });
    return ranges.map(([from, to]) => {
      const out = new Float32Array(mag.frames);
      for (let f = 0; f < mag.frames; f++) {
        let sum = 0;
        const offset = f * BINS;
        for (let k = from; k < to; k++) sum += mag.data[offset + k] ** 2;
        out[f] = Math.sqrt(sum);
      }
      return out;
    });
  }

  function drumHits(mag, flux, strengthFloor = 70) {
    const peaks = pickPeaks(flux);
    if (!peaks.length) return { noise: [], kick: [], peaks };
    const [low, mid, high] = bandEnergies(mag);
    const strengths = Float32Array.from(peaks.map((i) => flux[i]));
    const cutoff = percentile(strengths, strengthFloor);
    const noise = [], kick = [];
    peaks.forEach((index, position) => {
      if (strengths[position] < cutoff) return;
      const total = low[index] + mid[index] + high[index] + 1e-9;
      const lowShare = low[index] / total, midShare = mid[index] / total,
            highShare = high[index] / total;
      const time = index / FRAME_RATE;
      if (highShare > 0.12 && highShare > lowShare) noise.push([time, 1]);
      else if (midShare > 0.35) noise.push([time, 8]);
      else if (lowShare > 0.45) kick.push([time, 0]);
    });
    return { noise, kick, peaks };
  }

  // ------------------------------------------------------------ 和声
  const TRIADS = [];
  for (let root = 0; root < 12; root++) {
    TRIADS.push([root, [0, 4, 7]]);
    TRIADS.push([root, [0, 3, 7]]);
  }

  function smoothChroma(ch, seconds = 0.25) {
    const width = Math.max(3, (Math.floor(seconds * FRAME_RATE) | 1));
    const kernel = new Float32Array(width);
    let total = 0;
    for (let i = 0; i < width; i++) {
      kernel[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * (i + 1) / (width + 1));
      total += kernel[i];
    }
    for (let i = 0; i < width; i++) kernel[i] /= total;

    const frames = ch.length / 12;
    const out = new Float32Array(ch.length);
    const half = width >> 1;
    for (let row = 0; row < 12; row++) {
      for (let f = 0; f < frames; f++) {
        let sum = 0;
        for (let k = 0; k < width; k++) {
          const index = Math.min(Math.max(f + k - half, 0), frames - 1);
          sum += ch[row * frames + index] * kernel[k];
        }
        out[row * frames + f] = sum;
      }
    }
    return out;
  }

  function detectChords(ch, frames, bassClasses) {
    const total = ch.length / 12;
    const chords = [];
    for (let i = 0; i < frames.length; i++) {
      const frame = frames[i];
      let best = [0, [0, 4, 7]], bestScore = -1e9;
      let columnSum = 0;
      for (let pc = 0; pc < 12; pc++) columnSum += ch[pc * total + frame];
      for (const [root, offsets] of TRIADS) {
        let inside = 0;
        for (const offset of offsets) inside += ch[((root + offset) % 12) * total + frame];
        let score = inside - 0.35 * (columnSum - inside);
        if (bassClasses && root === bassClasses[i]) score += 0.2;
        if (score > bestScore) { bestScore = score; best = [root, offsets]; }
      }
      chords.push(best);
    }
    return chords;
  }

  function holdChords(chords, minRepeat = 2) {
    const out = chords.slice();
    let index = 0;
    while (index < out.length) {
      let stop = index;
      while (stop < out.length && out[stop][0] === out[index][0]
             && out[stop][1].join() === out[index][1].join()) stop++;
      if (stop - index < minRepeat && index > 0) {
        for (let k = index; k < stop; k++) out[k] = out[index - 1];
      }
      index = stop;
    }
    return out;
  }

  // ------------------------------------------------------------ 音高 -> 音符
  function runs(values) {
    const out = [];
    if (!values.length) return out;
    let start = 0;
    for (let i = 1; i <= values.length; i++) {
      if (i === values.length || values[i] !== values[start]) {
        out.push([start, i, values[start]]);
        start = i;
      }
    }
    return out;
  }

  function pitchToEvents(pitch, active, minFrames = 3, mergeGap = 5) {
    const note = new Int16Array(pitch.length);
    for (let i = 0; i < pitch.length; i++) {
      note[i] = active[i] ? Math.round(pitch[i]) : 0;
    }
    const events = [];
    for (const [start, end, value] of runs(note)) {
      if (value === 0) continue;
      const last = events[events.length - 1];
      if (last && last[2] === value && start - last[1] <= mergeGap) last[1] = end;
      else events.push([start, end, value]);
    }
    return events.filter((e) => e[1] - e[0] >= minFrames)
      .map(([start, end, value]) => [start * HOP / TARGET_SR, end * HOP / TARGET_SR, value]);
  }

  function fitOctave(events, low, high) {
    if (!events.length) return events;
    const middle = median(events.map((e) => e[2]));
    const centre = (low + high) / 2;
    const shift = 12 * pyRound((centre - middle) / 12);
    return events.map(([s, e, n]) => [s, e, Math.max(0, Math.min(127, n + shift))]);
  }

  function legato(events, maxGap = 0.09, minLength = 0.09) {
    if (!events.length) return events;
    const out = [events[0].slice()];
    for (let i = 1; i < events.length; i++) {
      const [start, end, note] = events[i];
      const previous = out[out.length - 1];
      if (start - previous[1] >= 0 && start - previous[1] <= maxGap) previous[1] = start;
      out.push([start, end, note]);
    }
    for (const event of out) event[1] = Math.max(event[1], event[0] + minLength);
    return out;
  }

  const round3 = (value) => Math.round(value * 1000) / 1000;

  function quantize(events, bpm, grid = GRID) {
    if (!events.length) return [];
    const track = [];
    let cursor = 0;
    for (const [start, end, value] of events) {
      let begin = pyRound((start * bpm / 60) / grid) * grid;
      const length = Math.max(grid, pyRound(((end - start) * bpm / 60) / grid) * grid);
      begin = Math.max(begin, 0, cursor);
      if (begin > cursor) track.push([null, round3(begin - cursor)]);
      track.push([value, round3(length)]);
      cursor = begin + length;
    }
    return track;
  }

  function estimateTempo(flux, low = 60, high = 190) {
    const mean = flux.reduce((a, b) => a + b, 0) / flux.length;
    const signal = Float32Array.from(flux, (v) => v - mean);
    const size = 1 << (2 * signal.length - 1).toString(2).length;
    const re = new Float64Array(size), im = new Float64Array(size);
    for (let i = 0; i < signal.length; i++) re[i] = signal[i];
    const fft = root.RP2A03.fft;
    fft(re, im);
    for (let i = 0; i < size; i++) {
      const power = re[i] * re[i] + im[i] * im[i];
      re[i] = power; im[i] = 0;
    }
    inverseFft(re, im);
    const corr = new Float32Array(signal.length);
    const scale = corr0(re, size);
    for (let i = 0; i < signal.length; i++) corr[i] = re[i] / scale;

    let bestBpm = 120, bestScore = -1e9;
    for (let lag = 1; lag < corr.length; lag++) {
      const bpm = 60 * FRAME_RATE / lag;
      if (bpm < low || bpm > high) continue;
      const prior = Math.exp(-0.5 * (Math.log2(bpm / 120) / 0.55) ** 2);
      const score = corr[lag] * prior;
      if (score > bestScore) { bestScore = score; bestBpm = bpm; }
    }

    const period = 60 * FRAME_RATE / bestBpm;
    let bestPhase = 0, bestGain = -1e9;
    for (let offset = 0; offset < period; offset += 1) {
      let gain = 0;
      for (let position = offset; position < flux.length; position += period) {
        gain += flux[Math.round(position)];
      }
      if (gain > bestGain) { bestGain = gain; bestPhase = offset; }
    }
    return { bpm: bestBpm, phase: bestPhase / FRAME_RATE };
  }

  function corr0(re, size) { return re[0] || 1e-9; }

  function inverseFft(re, im) {
    const n = re.length;
    for (let i = 0; i < n; i++) im[i] = -im[i];
    root.RP2A03.fft(re, im);
    for (let i = 0; i < n; i++) { re[i] /= n; im[i] = -im[i] / n; }
  }

  // ------------------------------------------------------------ 组装
  function place(pitchClass, low, high) {
    let note = low + (((pitchClass - low) % 12) + 12) % 12;
    if (note > high) note -= 12;
    return note;
  }

  function arpeggioTrack(chords, active, offsetBeats, levels) {
    const track = [];
    if (offsetBeats > 0) track.push([null, round3(offsetBeats)]);
    chords.forEach(([root, offsets], index) => {
      if (active && !active[index]) { track.push([null, 1]); return; }
      let order = [0, 1, 2, 3];
      if (levels) {
        const ratio = levels[index];
        if (ratio < 0.55) { track.push([null, 1]); return; }
        if (ratio < 0.8) order = [0];
        else if (ratio < 1.05) order = [0, 2];
      }
      const tones = offsets.map((o) => ((root + o) % 12 + 12) % 12).sort((a, b) => a - b);
      const pitches = tones.map((tone) => place(tone, 55, 70));
      pitches.push(pitches[0]);
      const span = 1 / order.length;
      for (const slot of order) track.push([pitches[slot], Math.round(span * 10000) / 10000]);
    });
    return track;
  }

  function hitsToTrack(hits, bpm, length) {
    const track = [];
    let cursor = 0;
    for (const [time, value] of hits.slice().sort((a, b) => a[0] - b[0])) {
      const begin = pyRound((time * bpm / 60) / GRID) * GRID;
      if (begin < cursor) continue;
      if (begin > cursor) track.push([null, round3(begin - cursor)]);
      track.push([value, length]);
      cursor = begin + length;
    }
    return track;
  }

  function beatFrames(bpm, phase, duration, frames) {
    const beats = Math.max(1, Math.floor(duration * bpm / 60));
    const out = new Int32Array(beats);
    for (let i = 0; i < beats; i++) {
      const frame = Math.floor((phase + i * 60 / bpm) * FRAME_RATE);
      out[i] = Math.min(Math.max(frame, 0), frames - 1);
    }
    return out;
  }

  // ------------------------------------------------------------ 主流程
  function transcribeFromSamples(samples, sampleRate, progress) {
    const notify = progress || (() => {});
    notify(10, "正在重采样…");
    const data = resample(samples, sampleRate);
    const duration = data.length / TARGET_SR;
    if (duration < 1.0) throw new Error("音频太短了，至少要 1 秒");

    notify(25, "正在分析频谱…");
    const mag = stft(data);
    const flux = onsetEnvelope(mag);
    const { bpm, phase } = estimateTempo(flux);

    notify(55, "正在追踪旋律…");
    const energy = frameEnergy(mag);
    const gateCut = Math.max(percentile(energy, 90) * 0.06, 1e-4);
    const gate = Float32Array.from(energy, (value) => (value > gateCut ? 1 : 0));

    let melody = trackVoice(mag, 58, 88, 0.35, 8, 0.75, 0.02);
    melody = medianFilter(melody, 5);
    let melodyEvents = pitchToEvents(melody, gate);
    melodyEvents = fitOctave(legato(melodyEvents), 60, 79);

    notify(70, "正在追踪贝斯…");
    let bass = trackVoice(mag, 26, 48, 0.5, 6, 0.7, -0.01);
    bass = medianFilter(bass, 7);
    let bassEvents = legato(pitchToEvents(bass, gate, 5));
    if (bassEvents.length) {
      const centre = median(bassEvents.map((e) => e[2]));
      if (centre < 36) bassEvents = bassEvents.map(([s, e, n]) => [s, e, n + 12]);
    }

    notify(80, "正在识别和声…");
    const chromaMap = smoothChroma(chroma(mag));
    const beatIndex = beatFrames(bpm, phase, duration, mag.frames);
    const bassClasses = Int32Array.from(beatIndex, (frame) => {
      const index = Math.min(Math.max(frame, 0), bass.length - 1);
      return ((Math.round(bass[index]) % 12) + 12) % 12;
    });
    const chords = holdChords(detectChords(chromaMap, beatIndex, bassClasses), 2);

    const active = new Uint8Array(beatIndex.length);
    const levels = new Float32Array(beatIndex.length);
    let silentLevel = 0;
    const loud = [];
    for (let i = 0; i < beatIndex.length; i++) {
      active[i] = gate[beatIndex[i]];
      if (gate[beatIndex[i]]) loud.push(energy[beatIndex[i]]);
    }
    if (loud.length) {
      const reference = median(loud);
      for (let i = 0; i < beatIndex.length; i++) {
        levels[i] = active[i] ? energy[beatIndex[i]] / (reference + 1e-9) : silentLevel;
      }
    }

    notify(90, "正在找鼓点…");
    const { noise, kick } = drumHits(mag, flux);

    notify(96, "正在整理乐谱…");
    const song = {
      pulse1: quantize(melodyEvents, bpm),
      pulse2: arpeggioTrack(chords, active, phase * bpm / 60, levels),
      triangle: quantize(bassEvents, bpm),
      noise: hitsToTrack(noise, bpm, 0.125),
      dmc: hitsToTrack(kick, bpm, 0.25),
    };

    return {
      name: "",
      bpm: Math.round(bpm * 10) / 10,
      song,
      stats: `BPM ${bpm.toFixed(0)} · 旋律 ${melodyEvents.length} 音 · 贝斯 ${bassEvents.length} 音 · `
             + `鼓点 ${noise.length + kick.length} 个`,
    };
  }

  const api = { TARGET_SR, resample, stft, transcribeFromSamples, estimateTempo,
                percentile, median, pyRound };
  root.RP2A03T = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
