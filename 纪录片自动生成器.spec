# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

# opencc（简繁转换）的字典 / 配置数据必须一并收集
oc_datas, oc_bins, oc_hidden = collect_all('opencc')


a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=[('ffmpeg.exe', '.')] + oc_bins,
    datas=[('workflows', 'workflows'), ('ui', 'ui'), ('core', 'core')] + oc_datas,
    hiddenimports=[
        'core', 'core.paths', 'core.config', 'core.app_logger', 'core.models',
        'core.text_splitter', 'core.workflow_map', 'core.llm', 'core.comfyui',
        'core.video', 'core.subtitle', 'core.pipeline', 'core.csv_reader',
        'core.bonsai',
        'ui', 'ui.theme', 'ui.worker', 'ui.shot_model', 'ui.node_map_dialog',
        'ui.content_tab', 'ui.settings_tab', 'ui.main_window',
        'opencc',
        'docx', 'docx.opc',
        'win32com', 'win32com.client', 'pythoncom',
    ] + oc_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='纪录片自动生成器',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='纪录片自动生成器',
)
