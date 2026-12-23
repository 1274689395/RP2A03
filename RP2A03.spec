# -*- mode: python ; coding: utf-8 -*-
"""
RP2A03 的打包描述文件。Build.bat / Build.sh / GitHub Actions 都用它。

    python -m PyInstaller --noconfirm --clean RP2A03.spec

之所以用 spec 而不是一堆命令行参数：PyInstaller 的启动画面文字
（位置、字号、颜色）只能在 Splash(...) 里配置，命令行做不到。
"""

from PyInstaller.building.splash import Splash

block_cipher = None

a = Analysis(
    ['Launcher.py'],
    pathex=[],
    binaries=[],
    datas=[('Scores', 'Scores')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

splash = Splash(
    'assets/Splash.png',
    binaries=a.binaries,
    datas=a.datas,
    text_pos=(70, 338),          # 文字左下角坐标；不写这个参数就完全不显示进度文字
    text_size=13,
    text_color='#d8d8d8',        # 默认是黑色，深底图上会看不见
    text_default='正在加载 0%',
    always_on_top=True,
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    splash,
    splash.binaries,
    [],
    name='RP2A03',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,               # windowed：双击不弹黑框
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
