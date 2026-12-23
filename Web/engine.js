/*
 * RP2A03 芯片合成器的浏览器版：和 NesApu/Channels.py、Mixer.py 用的是同一套算法。
 *
 * 输出的是芯片 DAC 的原始数值（方波/三角波/噪声 0~15 或 9，DMC 0~127），
 * 用 Int8Array 存，一首三分钟的曲子五条通道只占 36MB。
 *
 * 浏览器里：
 *     <script src="engine.js"></script>
 *     const ch = RP2A03.synth(song, bpm);
 * 命令行里：
 *     const { synth } = require('./engine.js');
 */
(function (root) {
  const SR = 44100, CLOCK = 1789773;
  const DUTY = [0.125, 0.25, 0.5, 0.75];
  const TRI = (() => {
    const a = [];
    for (let i = 15; i >= 0; i--) a.push(i);
    for (let i = 0; i < 16; i++) a.push(i);
    return a;
  })();
  const NOISE_PERIODS = [4, 8, 16, 32, 64, 96, 128, 160, 202, 254, 380, 508, 762, 1016, 2034, 4068];
  const DMC_CYCLES = [428, 380, 340, 320, 286, 254, 226, 214, 190, 160, 142, 128, 106, 85, 72, 54];
  const TAIL = 0.6;

  // 15bit LFSR 走完一整个周期（32767 个 bit），之后按相位查表
  const NOISE_BITS = (() => {
    const bits = new Uint8Array(32767);
    let reg = 1;
    for (let i = 0; i < 32767; i++) {
      reg = (reg >> 1) | (((reg ^ (reg >> 1)) & 1) << 14);
      bits[i] = reg & 1;
    }
    return bits;
  })();

  function midiToFreq(note) { return 440 * Math.pow(2, (note - 69) / 12); }

  // 底鼓：make_kick -> dmc_encode -> dmc_decode，和 Python 版逐位一致
  const DRUM = (() => {
    const rate = CLOCK / DMC_CYCLES[15];
    const n = Math.floor(rate * 110 / 1000);
    const pcm = new Int32Array(n);
    let phase = 0;
    for (let i = 0; i < n; i++) {
      const t = i / rate;
      const freq = 55 + 150 * Math.exp(-t * 40);
      phase += 2 * Math.PI * freq / rate;
      pcm[i] = (64 + 60 * Math.sin(phase) * Math.exp(-t * 32)) | 0;
    }
    let cur = 0;
    // packbits 会把最后一字节剩下的位补 0，所以解码出来的长度是 8 的倍数
    const padded = Math.ceil(n / 8) * 8;
    const bits = new Uint8Array(padded);
    for (let i = 0; i < n; i++) {
      const bit = pcm[i] > cur ? 1 : 0;
      cur = Math.max(0, Math.min(127, cur + (bit ? 2 : -2)));
      bits[i] = bit;
    }
    const out = new Float32Array(bits.length);
    cur = 0;
    for (let i = 0; i < bits.length; i++) {
      cur = Math.max(0, Math.min(127, cur + (bits[i] ? 2 : -2)));
      out[i] = cur;
    }
    return out;
  })();

  function spans(track, spb, total) {
    const list = [];
    let time = 0;
    for (const [note, beats] of track) {
      const start = Math.floor(time * SR);
      const length = Math.floor(beats * spb * SR);
      time += beats * spb;
      if (start >= total || length <= 0) continue;
      list.push({ start, length: Math.min(length, total - start), note });
    }
    return list;
  }

  function totalSamples(song, bpm) {
    const spb = 60 / bpm;
    let beats = 0;
    for (const name in song) {
      let sum = 0;
      for (const [, b] of song[name]) sum += b;
      beats = Math.max(beats, sum);
    }
    return Math.floor((beats * spb + TAIL) * SR);
  }

  function synth(song, bpm) {
    const spb = 60 / bpm;
    const total = totalSamples(song, bpm);
    const out = {};

    const pulse = (track, duty, volume) => {
      const buf = new Int8Array(total);
      let phase = 0;
      for (const s of spans(track || [], spb, total)) {
        if (s.note === null) continue;
        const step = midiToFreq(s.note) / SR;
        const len = s.length;
        for (let i = 0; i < len; i++) {
          let pos = phase + step * i;
          pos -= Math.floor(pos);
          if (pos < duty) {
            const index = s.start + i;
            const value = buf[index] + volume * (len - i) / len;
            buf[index] = value > 127 ? 127 : Math.round(value);
          }
        }
        phase = (phase + step * len) % 1.0;
      }
      return buf;
    };

    const triangle = (track) => {
      const buf = new Int8Array(total);
      let phase = 0;
      for (const s of spans(track || [], spb, total)) {
        if (s.note === null) continue;
        const step = midiToFreq(s.note) / SR;
        for (let i = 0; i < s.length; i++) {
          let pos = phase + step * i;
          pos -= Math.floor(pos);
          buf[s.start + i] += TRI[(pos * 32) | 0];
        }
        phase = (phase + step * s.length) % 1.0;
      }
      return buf;
    };

    const noise = (track, volume) => {
      const buf = new Int8Array(total);
      let phase = 0;
      for (const s of spans(track || [], spb, total)) {
        if (s.note === null) continue;
        const step = CLOCK / NOISE_PERIODS[s.note | 0] / SR;
        const len = s.length;
        for (let i = 0; i < len; i++) {
          let pos = phase + step * i;
          pos -= Math.floor(pos / 32767) * 32767;
          if (NOISE_BITS[pos | 0] === 0) {
            const index = s.start + i;
            const value = buf[index] + volume * (len - i) / len;
            buf[index] = value > 127 ? 127 : Math.round(value);
          }
        }
        phase = (phase + step * len) % 32767;
      }
      return buf;
    };

    const dmc = (track) => {
      const buf = new Int8Array(total);
      const step = CLOCK / DMC_CYCLES[15] / SR;
      for (const s of spans(track || [], spb, total)) {
        if (s.note === null) continue;
        const played = Math.min(s.length, Math.ceil(DRUM.length / step));
        for (let i = 0; i < played; i++) {
          const position = (step * i) | 0;
          if (position >= DRUM.length) break;       // 采样放完就静音
          const index = s.start + i;
          const value = buf[index] + DRUM[position];
          buf[index] = value > 127 ? 127 : value;
        }
      }
      return buf;
    };

    out.pulse1 = pulse(song.pulse1, 0.5, 15);
    out.pulse2 = pulse(song.pulse2, 0.25, 7);
    out.triangle = triangle(song.triangle);
    out.noise = noise(song.noise, 9);
    out.dmc = dmc(song.dmc);
    out.length = total;
    return out;
  }

  // 2A03 的非线性混音，取某个采样点的瞬时值
  function mixAt(ch, index) {
    const pulse = ch.pulse1[index] + ch.pulse2[index];
    let out = 0;
    if (pulse > 0) out += 95.88 / (8128 / pulse + 100);
    const tnd = ch.triangle[index] / 8227 + ch.noise[index] / 12241 + ch.dmc[index] / 22638;
    if (tnd > 0) out += 159.79 / (1 / tnd + 100);
    return out;
  }

  // 喇叭惯性：两级 RC 串联，因果，只用到当前及之前的采样
  const RC_ALPHA = 1 - Math.exp(-2 * Math.PI * 5000 / SR);
  function rcFilter(src, start, count, pad) {
    const from = Math.max(0, start - pad);
    const n = start + count - from;
    const mid = new Float32Array(n);
    let y1 = 0, y2 = 0;
    for (let i = 0; i < n; i++) {
      y1 += RC_ALPHA * (src[from + i] - y1);
      y2 += RC_ALPHA * (y1 - y2);
      mid[i] = y2;
    }
    return mid.subarray(start - from, start - from + count);
  }

  // 原地基 2 FFT，扒谱和频谱显示都用它
  function fft(re, im) {
    const n = re.length;
    for (let i = 1, j = 0; i < n; i++) {
      let bit = n >> 1;
      for (; j & bit; bit >>= 1) j ^= bit;
      j ^= bit;
      if (i < j) {
        let t = re[i]; re[i] = re[j]; re[j] = t;
        t = im[i]; im[i] = im[j]; im[j] = t;
      }
    }
    for (let len = 2; len <= n; len <<= 1) {
      const angle = -2 * Math.PI / len;
      const wr = Math.cos(angle), wi = Math.sin(angle);
      for (let i = 0; i < n; i += len) {
        let cr = 1, ci = 0;
        for (let k = 0; k < len / 2; k++) {
          const ur = re[i + k], ui = im[i + k];
          const vr = re[i + k + len / 2] * cr - im[i + k + len / 2] * ci;
          const vi = re[i + k + len / 2] * ci + im[i + k + len / 2] * cr;
          re[i + k] = ur + vr; im[i + k] = ui + vi;
          re[i + k + len / 2] = ur - vr; im[i + k + len / 2] = ui - vi;
          const nr = cr * wr - ci * wi;
          ci = cr * wi + ci * wr; cr = nr;
        }
      }
    }
  }

  // 旋转因子查表：同一个 FFT 点数只算一次 sin/cos
  const TWIDDLE = new Map();
  function twiddles(n) {
    let table = TWIDDLE.get(n);
    if (!table) {
      const half = n >> 1;
      const cos = new Float64Array(half), sin = new Float64Array(half);
      for (let k = 0; k < half; k++) {
        const angle = -2 * Math.PI * k / n;
        cos[k] = Math.cos(angle);
        sin[k] = Math.sin(angle);
      }
      table = { cos, sin };
      TWIDDLE.set(n, table);
    }
    return table;
  }

  /*
   * 实数输入的 FFT。把 N 个实数两两打包成 N/2 个复数，做一次 N/2 点的复数 FFT
   * 再拆成偶/奇两部分，计算量差不多减半。扒谱 163 秒的曲子能从 2.0 秒降到 1 秒左右。
   * 输出的 re/im 长度为 N/2+1，和 numpy.fft.rfft 对齐。
   */
  function rfft(x, outRe, outIm) {
    const n = x.length, half = n >> 1;
    const zr = new Float64Array(half), zi = new Float64Array(half);
    for (let k = 0; k < half; k++) {
      zr[k] = x[2 * k];
      zi[k] = x[2 * k + 1];
    }
    fft(zr, zi);

    const { cos, sin } = twiddles(n);
    for (let k = 0; k < half; k++) {
      const m = (half - k) % half;                       // 共轭对称的那个位置
      const evenRe = (zr[k] + zr[m]) * 0.5;
      const evenIm = (zi[k] - zi[m]) * 0.5;
      const oddRe = (zi[k] + zi[m]) * 0.5;
      const oddIm = -(zr[k] - zr[m]) * 0.5;
      outRe[k] = evenRe + cos[k] * oddRe - sin[k] * oddIm;
      outIm[k] = evenIm + cos[k] * oddIm + sin[k] * oddRe;
    }
    outRe[half] = zr[0] - zi[0];                         // 奈奎斯特频率，纯实数
    outIm[half] = 0;
  }

  const api = { SR, CLOCK, DUTY, TRI, NOISE_PERIODS, DMC_CYCLES, NOISE_BITS, DRUM,
                midiToFreq, synth, mixAt, rcFilter, totalSamples, fft, rfft };
  root.RP2A03 = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
