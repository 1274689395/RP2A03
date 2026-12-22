"""
NesApu —— RP2A03（红白机音频芯片）仿真器，只用 Python 标准库。

最小用法：

    from NesApu import demo_song, render_channels, write_wav

    channels = render_channels(demo_song(), bpm=120)
    write_wav("Demo.wav", channels["mix"])

channels 字典里还有 pulse1 / pulse2 / triangle / noise / dmc 五条通道各自的波形，
可以单独拿出来看或导出。
"""

from .Channels import (CPU_CLOCK, SAMPLE_RATE, DMC, Noise, Pulse, Triangle,
                       dmc_decode, dmc_encode, midi_to_freq)
from .Mixer import mix, write_wav
from .Pitch import detect_pitch, freq_to_note, pitch_track
from .Score import load_score, note_to_midi, save_score
from .Song import demo_song, make_kick, render_channels, render_song
from .Web import build_html
