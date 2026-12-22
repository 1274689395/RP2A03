# RP2A03 · NesApu

用纯 Python 标准库仿真红白机（FC/NES）的音频芯片 RP2A03，把 8bit 游戏音乐的那种味道跑出来。

可以单独导出 wav，也可以打开一个类似 Adobe Audition 的波形界面：五个通道的波形、播放进度条、实时音高显示。

**零依赖**：只用 Python 自带的 `math` / `wave` / `tkinter` 等标准库，不需要 `pip install`。

## 功能

- **五个通道**：两个方波（4 种占空比）、一个三角波（32 级阶梯）、一个噪声（15bit LFSR）、一个采样通道（DMC，1bit delta 编码）
- **芯片同款混音**：各通道先算出 DAC 原始值，再套 2A03 的非线性混音公式，最后高通滤掉直流分量
- **波形界面**：六条音轨（五通道 + 混音）、黄色播放头、竖向进度条、音名 / 频率 / 音分偏差
- **编曲很简单**：一首曲子就是几条 `[(音高, 拍数), ...]` 的列表

## 目录结构

```
NesApu/                 仿真器包
├── __init__.py         对外接口（from NesApu import ...）
├── __main__.py         命令行入口：python -m NesApu
├── Channels.py         四个通道类：Pulse / Triangle / Noise / DMC，以及 DMC 编解码
├── Mixer.py            非线性混音、高通滤波、归一化、写 wav
├── Song.py             乐谱渲染成波形，示例曲《小星星》
├── Score.py            乐谱文件的读写（JSON，支持音名）
├── Pitch.py            音高检测（过零法）与音名换算
├── Theme.py            界面配色和音轨定义，桌面版和网页版共用
├── App.py              播放器：左边曲库、右边波形
├── Gui.py              Tkinter 波形界面、系统播放器封装
└── Web.py              导出网页版查看器（单个 HTML 文件）
Launcher.py             打包入口（Build.bat 用它生成 exe）
Build.bat / Build.sh    一键打包脚本
Scores/                 乐谱文件，一首曲子一个 .json
Music/                  用来转换的原始音频（示例：LifeFlow.mp3）
Tools/MidiToScore.py    MIDI 转乐谱（需要 pip install mido）
Tools/AudioToScore.py   音频转乐谱（需要 pip install numpy + ffmpeg）
Demo.wav                示例曲的输出（可用命令重新生成）
Readme.md               本文件
```

## 运行

需要 Python 3.8 以上，界面部分需要图形界面（桌面系统或带显示的远程环境）。

```bash
# 渲染示例曲，生成 Demo.wav
python -m NesApu

# 打开播放器（左边曲库、右边波形）
python -m NesApu app

# 打开波形界面
python -m NesApu gui

# 渲染乐谱文件（wav 保存在乐谱旁边）
python -m NesApu Scores/Chiptune.json

# 在界面里打开乐谱文件
python -m NesApu gui Scores/Chiptune.json

# 导出网页版查看器（不需要图形界面）
python -m NesApu web Scores/Chiptune.json

# 只导出前 60 秒，文件小一些
python -m NesApu web Scores/Chiptune.json --seconds=60

# 指定速度（BPM），会覆盖乐谱里写的速度
python -m NesApu gui 140
```

## 打包成 exe

**直接用现成的**：仓库根目录的 `RP2A03.exe`（23MB，Windows 64 位）是打包好的单文件程序，下载下来双击即可，不需要 Python。

它由 GitHub Actions 在 Windows 环境里自动构建（见 `.github/workflows/build.yml`），每次推送代码都会重新打包。

想自己打包，在 Windows 上双击 `Build.bat`：

```
dist\RP2A03.exe
```

这个 exe 是单文件、带界面、不需要 Python 环境。双击打开后：

- 左边是**曲库列表**，列出 `Scores` 文件夹里的所有乐谱，点一下换歌
- 右边是六条通道波形、播放进度条和实时音高
- 下方「打开乐谱…」可以临时打开放在任何位置的 json

第一次运行会在 exe 旁边生成 `Scores` 文件夹并放进去三个示例乐谱；把新转出来的 json 丢进去，重启程序就会出现在列表里。

Linux / macOS 用 `./Build.sh`，产物是 `dist/RP2A03`。

## 网页版查看器

`python -m NesApu web 乐谱.json` 会生成一个同名的 `.html`，**双击用浏览器打开就能看波形、听声音**。音频以 base64 内嵌在页面里，所以不需要起服务器，也可以直接丢到任意静态托管上。

界面和桌面版一致：左边六条音轨波形，右边竖向进度条和实时音高，空格播放、←→ 快进快退、点击定位。适合在没有图形界面的机器上用——生成 HTML 只需要 Python，看图听声交给浏览器。

每条轨道底部有一排 **LED 电平条**，播放时按该通道当前的音量从绿到黄到红逐格点亮：安静时段明显变短，鼓点一响就窜满，能直观看出五个通道各自在干什么。

现成的两个：`Scores/Chiptune.html`（884KB）和 `Scores/LifeFlow.html`（9MB，内嵌了完整音频）。

## 界面操作

桌面版和网页版的操作一样：

| 操作 | 效果 |
|---|---|
| 空格 / 播放按钮 | 播放、暂停 |
| 停止按钮 | 停止并回到开头 |
| ← → | 快退 / 快进 5 秒 |
| Home | 回到开头 |
| 点击波形 | 播放头跳到该位置 |
| 点击右侧进度条 | 按高度跳转 |
| 拖动窗口边缘 | 波形自动重绘 |

右侧音高面板依次“听”PULSE1 → TRIANGLE → PULSE2，哪个通道有声就显示哪个的音高；休止时保留上一个读数 0.3 秒，避免闪烁。

播放用的是系统自带播放器：Windows `winsound`、macOS `afplay`、Linux 依次尝试 `aplay` / `paplay` / `ffplay`。暂停和跳转的实现方式是“从目标位置切一段音频重写临时 wav 再播放”，因此不需要处理各种播放器的定位接口。

## 写自己的曲子

```python
from NesApu import render_channels, write_wav

song = {
    # (MIDI 音高, 拍数)，60 = 中央 C，None = 休止，拍数可以是小数
    "pulse1":   [(60, 1), (64, 1), (67, 1), (72, 2)],
    "pulse2":   [(48, 1), (52, 1), (55, 1), (60, 2)],
    "triangle": [(36, 0.5), (48, 0.5)] * 4,
    "noise":    [(0, 0.5)] * 8,              # 数字是噪声档位 0~15
    "dmc":      [(0, 0.5), (None, 0.5)] * 4, # 非 None 就触发一次采样
}

channels = render_channels(song, bpm=140)
write_wav("MySong.wav", channels["mix"])

# 也可以单独导出某一条通道，方便检查
write_wav("OnlyBass.wav", [x / 15 for x in channels["triangle"]])
```

MIDI 音高速查：C4=60、D4=62、E4=64、F4=65、G4=67、A4=69、B4=71、C5=72；每加减 12 就是升降一个八度。

## 乐谱文件

一首曲子存成一个 `.json`，放在 `Scores/` 里，可以直接手工编辑。`Scores/Demo.json` 是内置示例曲的完整版本，`Scores/Chiptune.json` 是一段原创的 8 小节循环，全部用音名书写，适合当模板抄。

```json
{
 "name": "我的曲子",
 "bpm": 140,
 "tracks": {
  "pulse1": [
   ["A4", 0.5], ["C5", 0.5], ["E5", 1], [null, 1]
  ],
  "triangle": [
   ["A2", 0.5], ["A3", 0.5]
  ],
  "noise": [[0, 0.5], [7, 0.5]],
  "dmc": [[0, 0.5], [null, 0.5]]
 }
}
```

- 旋律通道（`pulse1` / `pulse2` / `triangle`）的音高可以写音名 `"C4"`、`"A#3"`，也可以写 MIDI 数字；只用升号 `#`，不写降号
- `noise` 写 0~15 的档位，`dmc` 写任意非 null 的数字表示敲一下
- `null` 是休止符，拍数 1 是一拍、0.5 是八分音符
- 缺哪条轨道就不发声，不用五条都写满

代码里读写：

```python
from NesApu import load_score, save_score

name, bpm, song = load_score("Scores/Chiptune.json")
save_score(song, "Scores/Copy.json", name=name, bpm=bpm)
```

## 把经典 BGM 转进来

游戏原声大多有粉丝扒好的 MIDI（例如 VGMusic 网站按游戏收录了大量红白机 MIDI），转成乐谱只要一条命令：

```bash
pip install mido
python Tools/MidiToScore.py 某首曲子.mid Scores/MySong.json
python -m NesApu gui Scores/MySong.json
```

转换器会自动分配通道（音高最高的轨 → pulse1，次高 → pulse2，最低 → triangle，鼓轨拆成噪声 + DMC），并把和弦简化成单音。**转出来通常还要手工修一修**，尤其是鼓点和声部取舍——原曲的编排比芯片的五个通道复杂得多。

另外也可以找 NSF 文件（游戏音乐的实际代码转储），用 NSFPlay 之类的播放器直接听原声，再对照着手工扒谱。

注意：这些曲子的版权属于原作方，扒谱文件仅供个人学习，不要二次发布。

## 把音频直接转成 8bit

没有现成 MIDI 时，可以拿原始音频硬扒：

```bash
pip install numpy
python Tools/AudioToScore.py 生命流.mp3 Scores/ShengMingLiu.json
python -m NesApu gui Scores/ShengMingLiu.json
```

[Tools/AudioToScore.py](Tools/AudioToScore.py) 的处理流程：

1. 用 ffmpeg 解码成 22050Hz 单声道
2. 用 FFT 切成低频（贝斯）、中频（旋律）、高频（鼓）三段
3. 每 23ms 一帧，用自相关估音高，连续同音高的帧合并成音符
4. 用音量包络的自相关估计 BPM，音符对齐到十六分音符
5. 高频段的能量突变当鼓点，强的进 DMC、弱的进噪声

这是粗扒，不是专业制谱：人声、混响、和弦会让音高检测出错，结果适合当草稿，再手工修。用内置的《小星星》测试，前 15 个音里 13 个正确。

### 示例：《生命流》

`Music/LifeFlow.mp3` 是《明日方舟》登录界面的《生命流》，从这里下载：
<https://static.prts.wiki/music/music/beta1_180603/m_sys_void_combine.mp3>

```bash
python Tools/AudioToScore.py Music/LifeFlow.mp3 Scores/LifeFlow.json
python -m NesApu Scores/LifeFlow.json          # 生成 Scores/LifeFlow.wav
python -m NesApu gui Scores/LifeFlow.json      # 界面里看波形
```

2 分 42 秒的原曲转出 469 个旋律音、439 个贝斯音、193 个鼓点。和原曲逐帧对比，中频音高走向有 73% 的帧落在 1 个半音以内。原曲是氛围编曲、没有明显鼓组，所以速度检测不可靠，这里直接按 62.5ms 的网格量化，不猜 BPM。

版权属于原作者，`Music/` 里的音频和转出的 8bit 版本仅供个人学习。

## 实现思路

1. **发声**：每个通道用相位累加器，按采样点推进，不追求逐时钟（cycle-accurate）仿真。方波比较相位与占空比，三角波查 32 级阶梯表，噪声查 LFSR 的完整周期表，DMC 按固定速率重采样。
2. **包络**：方波和噪声用线性衰减，听起来更接近 NES 的衰减包络。
3. **混音**：不是简单相加，而是用芯片的非线性公式：

   ```
   pulse_out = 95.88 / (8128 / (pulse1 + pulse2) + 100)
   tnd_out   = 159.79 / (1 / (triangle/8227 + noise/12241 + dmc/22638) + 100)
   output    = pulse_out + tnd_out
   ```

4. **输出**：37Hz 一阶高通去直流，归一化后写成 16bit 单声道 wav。
5. **音高检测**：方波和三角波每个周期正好两次穿过中点，数过零次数再对过零点做线性插值即可，比自相关更不容易误判八度。

## 有意简化的地方

- 没有 frame counter、length counter、sweep 单元的精确时序
- 方波没有做抗混叠（PolyBLEP 之类），高音会有轻微毛刺，听感反而接近真机
- 噪声只做 15bit 长模式，没做 93 步短模式
- DMC 的 delta 累加器简化成 0~127 直接加减

## 下一步可以做

- 用 `mido` 读 MIDI 文件，按音域拆到两个方波和三角波，鼓轨映射到噪声 / DMC，就能把现代音乐转成 8bit
- 加 NSF 文件解析，直接播放真实游戏音乐数据
- 给方波加带限合成、补上 sweep 和长度计数器，更贴近真机
