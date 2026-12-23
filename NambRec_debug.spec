# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['camera_recorder_gui.py'],
    pathex=[],
    binaries=[('C:/Users/IT 9Sing/AppData/Local/Python/pythoncore-3.14-64/Lib/site-packages/imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v9.0.2.exe', '.')],
    datas=[('Logo_NambRec.ico', '.'), ('C:/Users/IT 9Sing/AppData/Local/Python/pythoncore-3.14-64/Lib/site-packages/cv2/data', 'cv2/data')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='NambRec_debug',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['Logo_NambRec.ico'],
)
