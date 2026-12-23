"""
打包入口：双击 Build.bat 会把这里打包成 RP2A03.exe。

打包好的 exe 是单文件，双击就能用：左边选曲子，右边看波形、听声音，
还可以直接导入音频扒成 8bit，不需要安装 Python。

启动画面：打包时通过 PyInstaller 的 --splash 指定 assets/Splash.png。
bootloader 在解包之前就把这张图弹出来，所以双击的瞬间就有反馈；
随后每加载好一部分就更新一次百分比文字，全部就绪后自动关闭、进入主窗口。

带 --selftest 参数时不打开主窗口，只跑一遍渲染和音频解码，用来在 CI 里
验证打包进去的 numpy / soundfile / 乐谱资源都是好的。
"""

import os
import sys
import tempfile
import traceback


class Splash:
    """启动画面。源码运行时没有 pyi_splash，自动退化为什么都不做"""

    def __init__(self):
        self.module = None
        try:
            import pyi_splash               # 只有 PyInstaller 打包后才存在
            self.module = pyi_splash
        except Exception:                   # 没打包、或启动画面连接失败，都不影响启动
            pass

    def progress(self, percent, text):
        if not self.module:
            return
        filled = int(percent / 100 * 20)
        bar = "█" * filled + "░" * (20 - filled)
        try:
            self.module.update_text(f"{text}  {bar}  {percent}%")
        except Exception:                   # 启动画面挂了也不能影响启动
            pass

    def close(self):
        if self.module:
            try:
                self.module.close()
            except Exception:
                pass


def self_test():
    """CI 用：不开主窗口，检查打包后的关键依赖是否正常，结果写进 selftest.log"""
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


def main():
    if "--selftest" in sys.argv:
        return self_test()

    splash = Splash()
    splash.progress(8, "正在初始化")

    import numpy                            # 最耗时的一步，先单独加载，进度才真实
    splash.progress(35, "正在加载音频引擎")

    from NesApu.Channels import SAMPLE_RATE  # noqa: F401  预热音频内核
    from NesApu.Song import demo_song        # noqa: F401
    splash.progress(60, "正在加载界面")

    from NesApu.App import run
    splash.progress(88, "正在准备曲库")

    hold = float(os.environ.get("RP2A03_SPLASH_HOLD", "0"))   # 调试用：让启动画面多停几秒
    if hold:
        import time
        splash.progress(100, "加载完成")
        time.sleep(hold)

    splash.progress(100, "加载完成")
    splash.close()
    run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
