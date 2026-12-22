"""
把一首曲子导出成一个自包含的 HTML 页面：用浏览器打开就能看波形、听声音。

    音频以 base64 内嵌在页面里，不需要起服务器、不需要装任何东西，
    双击文件就行（也可以放到任意静态网站上）。

    python -m NesApu web Scores/LifeFlow.json              导出完整版
    python -m NesApu web Scores/LifeFlow.json --seconds=60 只导出前 60 秒
"""

import base64
import json
import os
import tempfile

from .Channels import SAMPLE_RATE
from .Mixer import write_wav
from .Pitch import pitch_track
from .Theme import LANES

WEB_RATE = 22050        # 网页里用一半采样率，文件小一半，听感几乎无差别
COLUMNS = 1200          # 每条波形压缩成多少列


def make_audio(mix, max_seconds=None):
    """波形 -> base64 的 wav 字符串"""
    samples = mix if max_seconds is None else mix[:int(max_seconds * SAMPLE_RATE)]
    path = os.path.join(tempfile.gettempdir(), "nes_apu_web.wav")
    write_wav(path, samples[::2], WEB_RATE)
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def make_envelope(buf, columns=COLUMNS):
    """把一个通道压成 columns 列的 [最小值, 最大值]，缩放到 -100~100 的整数"""
    peak = max(abs(min(buf)), abs(max(buf))) or 1.0
    data = []
    for x in range(columns):
        left = int(x * len(buf) / columns)
        right = max(int((x + 1) * len(buf) / columns), left + 1)
        column = buf[left:right]
        data.append(round(min(column) / peak * 100))
        data.append(round(max(column) / peak * 100))
    return data


def build_html(channels, title="RP2A03", max_seconds=None):
    """拼出一个完整的 HTML 页面字符串"""
    duration = len(channels["mix"]) / SAMPLE_RATE
    if max_seconds:
        duration = min(duration, max_seconds)

    data = {
        "title": title,
        "duration": round(duration, 2),
        "columns": COLUMNS,
        "lanes": [{"label": label, "color": color, "data": make_envelope(channels[name])}
                  for name, label, color in LANES],
        "pitch": pitch_track(channels["pulse1"])[:int(duration * 20) + 1],
    }

    html = HTML.replace("__DATA__", json.dumps(data, ensure_ascii=False))
    return html.replace("__AUDIO__", make_audio(channels["mix"], max_seconds))


HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RP2A03 波形查看器</title>
<style>
  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; background: #1b1b1b; color: #c8c8c8;
               font: 13px/1.4 "Microsoft YaHei", "PingFang SC", Helvetica, sans-serif; }
  #bar { display: flex; align-items: center; gap: 8px; padding: 7px 10px; background: #232323; }
  #bar button { background: #3a3a3a; color: #fff; border: 0; padding: 5px 14px;
                border-radius: 3px; cursor: pointer; font-size: 13px; }
  #bar button:hover { background: #4a4a4a; }
  .hint { color: #7a7a7a; font-size: 12px; margin-left: 8px; }
  #main { display: flex; height: calc(100% - 42px); }
  #plot { position: relative; flex: 1; min-width: 0; }
  #plot canvas { position: absolute; left: 0; top: 0; width: 100%; height: 100%; }
  #over { pointer-events: none; }
  #wave { cursor: crosshair; }
  #side { width: 168px; background: #232323; padding: 10px 12px;
          display: flex; flex-direction: column; gap: 6px; }
  .cap { color: #7a7a7a; font-size: 11px; }
  #pbar { position: relative; flex: 1; background: #141414; border-radius: 3px;
          overflow: hidden; cursor: pointer; min-height: 120px; }
  #fill { position: absolute; left: 0; bottom: 0; width: 100%; height: 0; background: #4ec9b0; }
  #mark { position: absolute; left: 0; width: 100%; height: 2px; background: #ffd866; bottom: 0; }
  #time { text-align: center; font-family: Consolas, monospace; font-size: 12px; }
  #line { height: 1px; background: #2f2f2f; margin: 6px 0; }
  #note { text-align: center; font-size: 26px; font-weight: bold; color: #ffd866; line-height: 1.1; }
  #freq { text-align: center; font-family: Consolas, monospace; font-size: 12px; }
  #cents { position: relative; height: 16px; margin-top: 4px; }
  #cents::before { content: ""; position: absolute; left: 50%; top: 0; bottom: 0; width: 1px; background: #555; }
  #cents .end { position: absolute; top: 2px; font-size: 10px; color: #666; }
  #needle { position: absolute; width: 4px; height: 12px; top: 2px; left: 50%;
            margin-left: -2px; background: #ffd866; border-radius: 1px; }
</style>
</head>
<body>
<div id="bar">
  <button id="play">▶ 播放</button>
  <button id="stop">■ 停止</button>
  <span class="hint">空格 播放/暂停 · ← → 快进快退 · 点击波形或进度条定位</span>
</div>
<div id="main">
  <div id="plot">
    <canvas id="wave"></canvas>
    <canvas id="over"></canvas>
  </div>
  <aside id="side">
    <div class="cap">播放进度</div>
    <div id="pbar"><div id="fill"></div><div id="mark"></div></div>
    <div id="time">0:00.0 / 0:00.0</div>
    <div id="line"></div>
    <div class="cap">音高</div>
    <div id="note">--</div>
    <div id="freq">0.0 Hz</div>
    <div id="cents"><span class="end" style="left:0">-50</span>
      <span class="end" style="right:0">+50</span><span id="needle"></span></div>
  </aside>
</div>
<script>
const DATA = __DATA__;
const AUDIO_B64 = "__AUDIO__";
const NAMES = ["C","C#","D","D#","E","F","F#","G","G#","A","A#","B"];

const wave = document.getElementById("wave");
const over = document.getElementById("over");
const ctx = wave.getContext("2d");
const octx = over.getContext("2d");
const plot = document.getElementById("plot");

const audio = new Audio();
audio.preload = "auto";
audio.src = URL.createObjectURL(base64ToBlob(AUDIO_B64));

function base64ToBlob(b64) {
  const bin = atob(b64), bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Blob([bytes], { type: "audio/wav" });
}

function fmt(t) {
  const m = Math.floor(t / 60), s = Math.floor(t % 60), d = Math.floor(t * 10 % 10);
  return m + ":" + String(s).padStart(2, "0") + "." + d;
}

function rulerStep(width) {
  for (const step of [0.5, 1, 2, 5, 10, 15, 30, 60]) {
    if (step / DATA.duration * width >= 72) return step;
  }
  return 120;
}

function drawWave() {
  const dpr = window.devicePixelRatio || 1;
  const w = plot.clientWidth, h = plot.clientHeight;
  for (const c of [wave, over]) { c.width = w * dpr; c.height = h * dpr; }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  octx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#1b1b1b";
  ctx.fillRect(0, 0, w, h);

  const top = 22, laneH = (h - top) / DATA.lanes.length;
  DATA.lanes.forEach((lane, i) => {
    ctx.fillStyle = i % 2 ? "#202020" : "#1b1b1b";
    ctx.fillRect(0, top + i * laneH, w, laneH);
  });

  const step = rulerStep(w);
  ctx.strokeStyle = "#2f2f2f";
  ctx.fillStyle = "#7a7a7a";
  ctx.font = "11px Consolas, monospace";
  for (let t = 0; t <= DATA.duration; t += step) {
    const x = t / DATA.duration * w;
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
    ctx.fillText(fmt(t), x + 4, 13);
  }

  const LED_N = 26, LED_H = 13;
  DATA.lanes.forEach((lane, i) => {
    const top2 = top + i * laneH, waveH = laneH - LED_H;
    const mid = top2 + waveH / 2, amp = waveH / 2 - 5;
    ctx.strokeStyle = "#333";
    ctx.beginPath(); ctx.moveTo(0, mid); ctx.lineTo(w, mid); ctx.stroke();

    ctx.strokeStyle = lane.color;
    ctx.beginPath();
    for (let x = 0; x < w; x++) {
      const k = Math.floor(x / w * DATA.columns) * 2;
      ctx.moveTo(x + 0.5, mid - lane.data[k + 1] / 100 * amp);
      ctx.lineTo(x + 0.5, mid - lane.data[k] / 100 * amp);
    }
    ctx.stroke();

    ctx.fillStyle = "#2b2b2b";
    ctx.fillRect(8, top2 + 5, 9 + 7 * lane.label.length, 16);
    ctx.fillStyle = lane.color;
    ctx.font = "11px Consolas, monospace";
    ctx.fillText(lane.label, 13, top2 + 17);
  });

  // 电平条底格：先全画成暗的，播放时由 overlay 逐个点亮
  DATA.lanes.forEach((lane, i) => {
    const y = top + i * laneH + laneH - LED_H;
    const cell = (w - 20) / LED_N;
    for (let k = 0; k < LED_N; k++) {
      ctx.fillStyle = "#262626";
      ctx.fillRect(10 + k * cell + 1, y, cell - 2, 9);
    }
  });
  drawPlayhead();
}

const LED_N = 26, LED_H = 13;
const levels = DATA.lanes.map(() => 0);

function ledColor(index) {
  if (index >= LED_N - 3) return "#ff5f56";
  if (index >= LED_N - 8) return "#ffd866";
  return "#4ec9b0";
}

function drawLeds() {
  const w = plot.clientWidth, h = plot.clientHeight;
  const top = 22, laneH = (h - top) / DATA.lanes.length;
  const cell = (w - 20) / LED_N;
  const column = Math.max(0, Math.min(DATA.columns - 1,
                          Math.floor(audio.currentTime / DATA.duration * DATA.columns)));

  DATA.lanes.forEach((lane, i) => {
    const at = column * 2;
    const amp = Math.max(Math.abs(lane.data[at]), Math.abs(lane.data[at + 1])) / 100;
    levels[i] += (amp - levels[i]) * 0.35;      // 平滑一下，看起来像真的电平表
    const lit = Math.round(levels[i] * LED_N);
    const y = top + i * laneH + laneH - LED_H;
    for (let k = 0; k < lit; k++) {
      octx.fillStyle = ledColor(k);
      octx.fillRect(10 + k * cell + 1, y, cell - 2, 9);
    }
  });
}

function drawPlayhead() {
  const w = plot.clientWidth, h = plot.clientHeight;
  octx.clearRect(0, 0, w, h);
  drawLeds();
  const x = Math.min(audio.currentTime, DATA.duration) / DATA.duration * w;
  octx.strokeStyle = "#ffd866";
  octx.lineWidth = 1;
  octx.beginPath(); octx.moveTo(x, 0); octx.lineTo(x, h); octx.stroke();
}

const fill = document.getElementById("fill");
const mark = document.getElementById("mark");
const timeLabel = document.getElementById("time");
const noteLabel = document.getElementById("note");
const freqLabel = document.getElementById("freq");
const needle = document.getElementById("needle");

function updatePanel() {
  const pos = Math.min(audio.currentTime, DATA.duration);
  const ratio = pos / DATA.duration;
  fill.style.height = (ratio * 100) + "%";
  mark.style.bottom = "calc(" + (ratio * 100) + "% - 1px)";
  timeLabel.textContent = fmt(pos) + " / " + fmt(DATA.duration);

  const midi10 = DATA.pitch[Math.floor(pos / 0.05)] || 0;
  if (midi10) {
    const midi = midi10 / 10, near = Math.round(midi);
    const freq = 440 * Math.pow(2, (midi - 69) / 12);
    const cents = (midi - near) * 100;
    noteLabel.textContent = NAMES[((near % 12) + 12) % 12] + (Math.floor(near / 12) - 1);
    freqLabel.textContent = freq.toFixed(1) + " Hz";
    needle.style.left = "calc(" + (50 + Math.max(-50, Math.min(50, cents))) + "% )";
  } else {
    noteLabel.textContent = "--";
    freqLabel.textContent = "0.0 Hz";
    needle.style.left = "50%";
  }
}

function frame() {
  drawPlayhead();
  updatePanel();
  requestAnimationFrame(frame);
}

const playButton = document.getElementById("play");
function toggle() {
  if (audio.paused) {
    if (audio.currentTime >= DATA.duration - 0.05) audio.currentTime = 0;
    audio.play();
    playButton.textContent = "❚❚ 暂停";
  } else {
    audio.pause();
    playButton.textContent = "▶ 播放";
  }
}

function seek(t) {
  audio.currentTime = Math.max(0, Math.min(DATA.duration, t));
  drawPlayhead();
  updatePanel();
}

playButton.onclick = toggle;
document.getElementById("stop").onclick = () => {
  audio.pause();
  audio.currentTime = 0;
  playButton.textContent = "▶ 播放";
  drawPlayhead();
  updatePanel();
};

wave.onclick = e => seek(e.offsetX / plot.clientWidth * DATA.duration);
document.getElementById("pbar").onclick = e => {
  const rect = e.currentTarget.getBoundingClientRect();
  seek((1 - (e.clientY - rect.top) / rect.height) * DATA.duration);
};

document.addEventListener("keydown", e => {
  if (e.code === "Space") { e.preventDefault(); toggle(); }
  if (e.code === "ArrowLeft") seek(audio.currentTime - 5);
  if (e.code === "ArrowRight") seek(audio.currentTime + 5);
  if (e.code === "Home") seek(0);
});

window.addEventListener("resize", drawWave);
drawWave();
updatePanel();
frame();
</script>
</body>
</html>
"""
