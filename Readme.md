# RP2A03 · NesApu

用 Python 仿真红白机（FC/NES）的音频芯片 RP2A03，把 8bit 游戏音乐的那种味道跑出来。

可以单独导出 wav，也可以打开波形界面：五个通道在毫秒级时间窗里的真实波形、当前时刻的频谱、独立的播放进度条；
还能直接把一首真实音频（mp3 / wav / flac …）一键扒成 8bit 版本。

在线试听（不用下载）：<https://37rc3bi3gys9l1249af.traesite.cn>

**只依赖 numpy**：渲染全部向量化，一首 2 分 43 秒的曲子 0.8 秒就能合成完，界面点任何按钮都不会卡。
音频解码用 `soundfile`（打不开的格式再退回 ffmpeg），打包成 exe 时这些都内嵌，用户端不需要装任何东西。

## 功能

- **五个通道**：两个方波（4 种占空比）、一个三角波（32 级阶梯）、一个噪声（15bit LFSR）、一个采样通道（DMC，1bit delta 编码）
- **芯片同款混音**：各通道先算出 DAC 原始值，再套 2A03 的非线性混音公式，最后高通滤掉直流分量
- **导入 → 转换 → 保存**：左侧先「导入现代音乐…」只选文件（路径显示在按钮下面，不会自己开始扒），
  再点「开始转换」才开工，转换中可随时「中止」；转完点「保存 8bit 音乐…」自选位置导出 wav（可勾选加喇叭惯性）。
  2 分 43 秒的曲子全程约 4 秒（扒谱 2.3s + 合成 0.8s + 惯性滤波 0.7s）
- **波形界面**：五条通道的真实波形（横轴时间窗 2–50ms 可切、纵轴振幅）、第 6 条是当前时刻的频谱（横轴频率线性、纵轴 dB）、独立进度条、音名 / 频率 / 音分
- **「惯性」开关**：关 = 理想 DAC 的直角阶梯和原始输出；开 = 叠两级 RC 响应（截止 5kHz），模拟输出级和纸盆的惯性。
  **画面、播放的声音、频谱同时跟着变**，播放中切换会从当前位置重新起播；命令行导出加 `--speaker` 也是同一组滤波
- **一键扒谱**：导入音频 → 谐波显著度 + Viterbi 追踪旋律和贝斯、和弦琶音、鼓点分类 → 直接播放
- **编曲很简单**：一首曲子就是几条 `[(音高, 拍数), ...]` 的列表

## 目录结构

```
NesApu/                 仿真器包
├── __init__.py         对外接口（from NesApu import ...）
├── __main__.py         命令行入口：python -m NesApu
├── Channels.py         四个通道的波形合成（numpy 向量化），DMC 编解码
├── Mixer.py            非线性混音、高通滤波、归一化、写 wav
├── Song.py             乐谱渲染成波形，示例曲《小星星》
├── Score.py            乐谱文件的读写（JSON，支持音名）
├── Transcribe.py       扒谱：音频 -> 旋律 / 贝斯 / 和弦 / 鼓点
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
Tools/AudioToScore.py   音频转乐谱（命令行入口，算法在 NesApu/Transcribe.py）
Tools/MakeSplash.py     生成启动画面图片
Web/engine.js           浏览器版合成引擎（和 Channels.py 逐样本对齐）
Web/transcribe.js       浏览器版扒谱（Transcribe.py 的移植）
Web/transcribe-worker.js 把扒谱放进 Worker，界面不卡
Web/viewer.html         在线波形查看器，可导入音频直接转换
assets/Splash.png       启动画面（PyInstaller --splash 使用）
Demo.wav                示例曲的输出（可用命令重新生成）
Readme.md               本文件
```

## 运行

需要 Python 3.8 以上，先装两个包，界面部分需要图形界面（桌面系统或带显示的远程环境）。

```bash
pip install numpy soundfile
```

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
- 界面分四块：工具栏（播放/暂停、时间窗 2/5/10/20/50ms、右侧音高读数）、独立的进度条一行、
  五条通道的波形（横轴是当前时刻前后 2–50 毫秒、纵轴是振幅，画的是真实采样点，所以方波是方的、三角波是 32 级阶梯、噪声是乱跳的）、
  最底下是混音的频谱（横轴 0–22.05kHz 线性、纵轴 −78–0 dB，并用虚线标出主频）
- 「导入音频并转换…」选一个 mp3 / wav / flac，后台自动扒谱、生成 8bit 版本并直接播放
- 「打开乐谱…」可以临时打开放在任何位置的 json

因为渲染和扒谱都放在后台线程，转换时按钮只是变灰、状态栏滚动进度，窗口本身不会假死。

双击 exe 会**立刻弹出启动画面**（[assets/Splash.png](assets/Splash.png)，像素风标题 + 五通道与混音的六条波形），
解包和加载 numpy 的过程中实时显示「正在加载音频引擎 ▓▓▓░░ 60%」这样的进度文字，
全部就绪后自动关闭、进入主窗口。想换皮肤就改 [Tools/MakeSplash.py](Tools/MakeSplash.py) 再重新生成图片。

第一次运行会在 exe 旁边生成 `Scores` 文件夹并放进去三个示例乐谱；把新转出来的 json 丢进去，重启程序就会出现在列表里。

Linux / macOS 用 `./Build.sh`，产物是 `dist/RP2A03`。

## 网页版查看器

`python -m NesApu web 乐谱.json` 会生成一个同名的 `.html`，**双击用浏览器打开就能看波形、听声音**。音频以 base64 内嵌在页面里，所以不需要起服务器，也可以直接丢到任意静态托管上。

界面和桌面版一致：六条音轨、竖向进度条和实时音高，空格播放、←→ 快进快退、点击定位。适合在没有图形界面的机器上用——生成 HTML 只需要 Python，看图听声交给浏览器。

每条轨道底部有一排 **LED 电平条**，播放时按该通道当前的音量从绿到黄到红逐格点亮：安静时段明显变短，鼓点一响就窜满，能直观看出五个通道各自在干什么。

在线版：<https://37rc3bi3gys9l1249af.traesite.cn>（首页可以直接试听 30 秒，也能打开完整播放器）。

现成的两个：`Scores/Chiptune.html`（884KB）和 `Scores/LifeFlow.html`（9MB，内嵌了完整音频）。

## 在线查看器（不用装软件）

`Web/viewer.html` 是波形查看器的网页版：浏览器里用同一套算法现场合成五条通道，
时间窗、惯性开关、频谱、进度条、播放全都和桌面版一致。

    python Tools/BuildWebViewer.py      # 生成 Web/data（每首一份乐谱 + 一份 mp3）
    cd Web && python -m http.server     # 本地打开 http://localhost:8000/viewer.html

线上地址：https://37rc3bi3gys9l1249af.traesite.cn/viewer.html

波形不预存：一首三分钟的曲子五条通道的 PCM 有 70MB，而乐谱只有几十 KB，
浏览器按 `Web/engine.js`（和 `Channels.py` 同一套算法）现场合成，刷新时只算可见窗口。
`node` 下可以核对两边是否一致：Demo 曲 108 万采样里，三角波/噪声/DMC 完全相同，
方波只有 0.02% 的采样差 1（浮点取整）。

### 在网页里直接扒谱

点「导入音频并转换…」选一首本地的 mp3 / wav / m4a / ogg / flac，浏览器就会自己扒谱，
不用装 Python 也不用上传到任何服务器（文件只在本机内存里走一遍）：

    AudioContext 解码 → Web/transcribe.js（重采样、频谱、旋律/贝斯/和弦/鼓点）→ Web/engine.js 合成

`Web/transcribe.js` 是 `NesApu/Transcribe.py` 的逐函数移植，同样用谐波显著度 + Viterbi 追声部、
频谱通量找鼓点、自相关估 BPM、量化到 1/32 拍。换采样率的结果也一致：

    30 秒片段（44.1kHz / 22.05kHz 输入）  Python：BPM 120 · 旋律 45 · 贝斯 11 · 鼓点 26
                                         浏览器：BPM 120 · 旋律 45 · 贝斯 11 · 鼓点 26

计算放在 `Web/transcribe-worker.js` 里跑，所以扒谱时界面不卡，遮罩上会显示当前步骤和百分比。
转换完成的曲子会加进下拉框，来去自由，选中即可播放和看波形。

浏览器端的几个热点都做过针对性处理：频谱用打包成复数的实数 FFT（2048 点一次只算 1024 点复数）、
重采样在整数步进（44.1k → 22.05k）时省掉一半乘加、网格和分道底色画一次存进离屏画布。
一首 2 分 43 秒的曲子：扒谱 4.2s → 2.8s（重采样 0.58s → 0.39s，STFT 2.0s → 1.2s），合成 0.2s。

## 界面操作

桌面版和网页版的操作一样：

| 操作 | 效果 |
|---|---|
| 空格 / 播放按钮 | 播放、暂停 |
| 停止按钮 | 停止并回到开头 |
| ← → | 快退 / 快进 5 秒 |
| Home | 回到开头 |
| 点击或拖动进度条 | 定位到该位置 |
| 点 2ms / 5ms / 10ms / 20ms / 50ms | 切换波形的时间窗 |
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

没有现成 MIDI 时，可以直接拿原始音频硬扒。界面里点「导入音频并转换…」，或者用命令行：

```bash
python -m NesApu convert 生命流.mp3 Scores/ShengMingLiu.json
python -m NesApu app                        # 在播放器里听
```

算法在 [NesApu/Transcribe.py](NesApu/Transcribe.py)，处理流程：

1. 解码成 22050Hz 单声道（`soundfile` 直接读 mp3/flac/ogg，m4a 之类退回 ffmpeg），先低通再重采样
2. 2048 点 / 256 跳的短时傅里叶变换，得到频谱图
3. **谐波求和**：给每个候选音高（每半音一个）建一个“权重模板”，把它 1~12 次谐波的位置都点亮，权重逐次衰减；模板乘以频谱就是该音高的显著度。基频很弱的人声、钢琴低音区也能靠泛音认出来
4. **Viterbi 追踪**：在时间轴上找一条总分最高的音高路径，跳得越远扣分越多，于是得到连贯的旋律线而不是逐帧乱跳；再给一点“偏爱高音”的倾向，避免被低音区的泛音拽走。贝斯用同样的办法在 26~48 音域单独追一条
5. **和弦**：12 维色度做时间平滑，再和 24 个三和弦模板（12 个根音 × 大/小）比对，根音和贝斯对得上就加权；方波一次只能发一个音，所以和弦用十六分音符琶音弹出来
6. **鼓**：频谱通量找起音，按低/中/高频能量分成底鼓（DMC）、军鼓、踩镲（噪声通道），太弱的起音丢掉
7. **节拍**：起音包络自相关估 BPM（带常见速度的先验），再利用重音位置对齐拍点，最后所有音符量化到 1/32 音符的网格

质量用**已知答案**的回归测试守住（把已知乐谱渲染成音频再扒回来，逐帧比对音级）：

| 素材 | 旋律还原 | 贝斯还原 | 检出 BPM |
|---|---|---|---|
| 《小星星》（内置示例） | 97% | 98% | 120（真 120） |
| Chiptune 循环 | 90% | 99% | 140（真 140） |
| 合成的流行曲（旋律+和弦+很响的贝斯+鼓） | 97% | 96% | 99（真 100） |

真实歌曲里人声、混响、密集伴奏仍然会让个别音抓错，结果当草稿看，可以在生成的 json 里手工修。

### 示例：《生命流》

`Music/LifeFlow.mp3` 是《明日方舟》登录界面的《生命流》，从这里下载：
<https://static.prts.wiki/music/music/beta1_180603/m_sys_void_combine.mp3>

```bash
python Tools/AudioToScore.py Music/LifeFlow.mp3 Scores/LifeFlow.json
python -m NesApu Scores/LifeFlow.json          # 生成 Scores/LifeFlow.wav
python -m NesApu gui Scores/LifeFlow.json      # 界面里看波形
```

2 分 42 秒的原曲转出 319 个旋律音、113 个贝斯音、162 个鼓点，以及每拍一个的琶音和弦。和原曲逐帧对比：

- 贝斯音级吻合 **94%**（旧版 49%）
- 起音位置吻合 **86%**（旧版 58%）
- 检出 BPM 120（原曲 60 的一半，同一套拍网格）

原曲是氛围编曲，频谱里没有一条清晰的主旋律——能量主要分布在稳定的谐波堆叠和快速变化的和声上，所以这一版的重点是**贝斯线 + 和声进行 + 节奏**，而不是硬凑一条旋律：旋律通道仍然按显著度追一条最高声部，和弦则交给琶音通道，听起来才像“同一首曲子换了个音源”。

版权属于原作者，`Music/` 里的音频和转出的 8bit 版本仅供个人学习。

## 实现思路

1. **发声**：每个通道用相位累加器，但整个音符一次性用 numpy 算完（`相位 = 起点相位 + 步长 × 采样序号`），不逐采样循环，也不追求逐时钟（cycle-accurate）仿真。方波比较相位与占空比，三角波查 32 级阶梯表，噪声查 LFSR 的完整周期表，DMC 按固定速率重采样。
2. **包络**：方波和噪声用线性衰减，听起来更接近 NES 的衰减包络。
3. **混音**：不是简单相加，而是用芯片的非线性公式：

   ```
   pulse_out = 95.88 / (8128 / (pulse1 + pulse2) + 100)
   tnd_out   = 159.79 / (1 / (triangle/8227 + noise/12241 + dmc/22638) + 100)
   output    = pulse_out + tnd_out
   ```

4. **输出**：37Hz 一阶高通去直流，归一化后写成 16bit 单声道 wav。递推滤波通常只能逐点循环，这里把每块的递推展开成加权累加和，同样用 numpy 一次算完（结果和逐点循环的差异在 1e-14 量级）。
5. **音高检测**：方波和三角波每个周期正好两次穿过中点，数过零次数再对过零点做线性插值即可，比自相关更不容易误判八度。

## 有意简化的地方

- 没有 frame counter、length counter、sweep 单元的精确时序
- 方波没有做抗混叠（PolyBLEP 之类），高音会有轻微毛刺，听感反而接近真机
- 噪声只做 15bit 长模式，没做 93 步短模式
- DMC 的 delta 累加器简化成 0~127 直接加减

## 经典红白机 BGM（复刻素材）

`Scores` 里放了 5 首经典红白机风格曲目，每首都是一份乐谱文档 + 一份波形文档：

| 文件 | 内容 | 还原度 |
|---|---|---|
| `MarioOverworld.json` / `.wav` | 超级马里奥 · 地上 BGM | 按公开简谱逐音录入 |
| `MarioUnderground.json` / `.wav` | 超级马里奥 · 地下 BGM | 按公开简谱逐音录入 |
| `DoubleDragonStyle.json` / `.wav` | 双截龙风格练习 | **不是原曲**。原曲：FC《双截龙》Mission 1「City Slums」 |
| `NinjaGaidenStyle.json` / `.wav` | 忍者龙剑传风格练习 | **不是原曲**。原曲：FC《忍者龙剑传》1-1「The Dragon Ninja」 |
| `CodeNameViperStyle.json` / `.wav` | 人间兵器风格练习 | **不是原曲**。原曲：FC《人间兵器》第一关 BGM |

标「风格练习」的三首是仿作，只借鉴原作手法，不改用原曲名——网上找不到可靠简谱，就不冒充原曲。

- `.json` 是乐谱：五条轨道 + `[(音高, 拍数), ...]`，可以直接改音、改节奏
- `.wav` 是波形：16bit 单声道 44.1kHz，就是这首曲子的波形数据
- 全部由 [Tools/ClassicScores.py](Tools/ClassicScores.py) 生成，改完重跑即可
- 在线试听：<https://37rc3bi3gys9l1249af.traesite.cn/classics.html>

拿它们做回归验证的结果：WAV 与重新渲染逐样本一致（最大差 0），说明渲染是确定性的；
把生成的 WAV 再喂给扒谱器，贝斯音级还原 0.80~0.98。旋律重提取在“密集伴奏 + 短促旋律”的编曲上会打折（0.4~0.9），
这是算法已知的薄弱环节——真实歌曲的转换质量以 `LifeFlow` 那组指标为准（贝斯 94% / 起音 86%）。

音乐版权属于原作者，这些复刻仅供学习交流与软件功能验证。

## 下一步可以做

- 加 NSF 文件解析，直接播放真实游戏音乐数据
- 给方波加带限合成、补上 sweep 和长度计数器，更贴近真机
- 扒谱加上“人声分离”前处理（比如 U-Net 之类的分离模型），能进一步提升流行歌的旋律准确率
