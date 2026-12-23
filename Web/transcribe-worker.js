/*
 * 扒谱 Worker：主线程只负责解码文件，剩下的重活都在这里做。
 *
 * 收到 {samples: Float32Array, sampleRate, name}
 * 回传 {type:'progress', pct, text} 若干次，最后 {type:'done', ...}
 * 或者 {type:'error', message}
 *
 * done 里带两样东西：
 *   channels —— 五条通道的 DAC 原始值，交给查看器画波形
 *   mix      —— 已经过高通和归一化的最终波形，主线程直接包成 WAV 播放
 */
importScripts('engine.js', 'transcribe.js');

const SR = RP2A03.SR;
const HP_ALPHA = Math.exp(-2 * Math.PI * 37 / SR);   // 2A03 输出端的一阶高通

/* 混音 + 高通 + 归一到 0.9，和 NesApu/Mixer.py 的 mix() 是同一套流程 */
function renderMix(channels) {
  const total = channels.length;
  const out = new Float32Array(total);
  let peak = 0;
  let previousIn = 0, previousOut = 0;

  for (let i = 0; i < total; i++) {
    const x = RP2A03.mixAt(channels, i);
    const y = HP_ALPHA * (previousOut + x - previousIn);
    previousIn = x;
    previousOut = y;
    out[i] = y;
    const magnitude = Math.abs(y);
    if (magnitude > peak) peak = magnitude;
  }

  const scale = peak > 0 ? 0.9 / peak : 1;
  for (let i = 0; i < total; i++) out[i] *= scale;
  return out;
}

self.onmessage = (event) => {
  const { samples, sampleRate, name } = event.data;
  const notify = (pct, text) => self.postMessage({ type: 'progress', pct, text });

  try {
    const result = RP2A03T.transcribeFromSamples(samples, sampleRate, notify);
    notify(96, '正在合成波形…');

    const channels = RP2A03.synth(result.song, result.bpm);
    const mix = renderMix(channels);

    self.postMessage({
      type: 'done',
      name,
      bpm: result.bpm,
      stats: result.stats,
      length: channels.length,
      channels,
      mix,
    }, [channels.pulse1.buffer, channels.pulse2.buffer, channels.triangle.buffer,
        channels.noise.buffer, channels.dmc.buffer, mix.buffer]);
  } catch (error) {
    self.postMessage({ type: 'error', message: (error && error.message) || String(error) });
  }
};
