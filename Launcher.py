"""
打包入口：双击 Build.bat 会把这里打包成 RP2A03.exe。

打包好的 exe 是单文件，双击就能用：左边选曲子，右边看波形、听声音，
还可以直接导入音频扒成 8bit，不需要安装 Python。

带 --selftest 参数时不打开窗口，只跑一遍渲染和音频解码，用来在 CI 里
验证打包进去的 numpy / soundfile / 乐谱资源都是好的。
"""

import os
import sys
import tempfile
import traceback


def self_test():
    """CI 用：不开窗口，检查打包后的关键依赖是否正常，结果写进 selftest.log"""
    lines = []
    try:
        from NesApu.Channels import SAMPLE_RATE
        from NesApu.Mixer import write_wav
        from NesApu.Song import demo_song, render_channels

        channels = render_channels(demo_song(), bpm=120)
        path = os.path.join(tempfile.gettempdir(), "rp2a03_selftest.wav")
        write_wav(path, channels["mix"])
        lines.append(f"render ok: {len(channels['mix']) / SAMPLE_RATE:.1f}s")

        sample = next((os.path.join(folder, "Music", "LifeFlow.mp3")
                       for folder in (os.getcwd(), os.path.dirname(os.path.abspath(sys.argv[0])))
                       if os.path.exists(os.path.join(folder, "Music", "LifeFlow.mp3"))), None)
        if sample:
            from NesApu.Transcribe import load_audio
            data = load_audio(sample)
            lines.append(f"decode ok: {len(data) / 22050:.1f}s")
        else:
            lines.append("decode skipped: 找不到 Music/LifeFlow.mp3")

        bundled = os.path.join(getattr(sys, "_MEIPASS", ""), "Scores")
        lines.append(f"bundled scores: {len(os.listdir(bundled)) if os.path.isdir(bundled) else 0}")
        status = 0
    except Exception:
        lines.append(traceback.format_exc())
        status = 1

    with open("selftest.log", "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return status


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(self_test())

    from NesApu.App import run
    run()
