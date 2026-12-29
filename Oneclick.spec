# -*- mode: python ; coding: utf-8 -*-
# Build: python -m PyInstaller Oneclick.spec
# O .env NÃO é embutido: o Oneclick.exe lê o .env da mesma pasta em que estiver.
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = collect_submodules('assistente_ia') + collect_submodules('anthropic')

a = Analysis(
    ['Oneclick.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'openai', 'matplotlib', 'numpy', 'pandas', 'IPython'],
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
    name='Oneclick',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icone.ico'],
    version='version_info.txt',
)
