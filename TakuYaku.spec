# -*- mode: python ; coding: utf-8 -*-
import sys

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

a = Analysis(
    ['launcher.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('pipeline.py', '.'),
        ('translate_pdf.py', '.'),
        ('check_translation.py', '.'),
        ('glossary.example.tsv', '.'),
        ('LICENSE', '.'),
    ],
    hiddenimports=['pipeline', 'translate_pdf', 'check_translation', 'pymupdf',
                   'certifi'],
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
    [],
    exclude_binaries=True,
    name='TakuYaku',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # WindowsではUPX圧縮がDefenderの誤検出を招きやすいため切る
    upx=IS_MACOS,
    # 終了方法が見えるようコンソールを表示する
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/TakuYaku.ico' if IS_WINDOWS else 'assets/TakuYaku.png'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=IS_MACOS,
    upx_exclude=[],
    name='TakuYaku',
)
