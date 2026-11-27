#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""RTX 4080 NVENC 版大恒四相机录制控制面板。"""

import importlib.util
from pathlib import Path


BASE_SCRIPT = Path(__file__).with_name("4cam_gui.py")
spec = importlib.util.spec_from_file_location("four_cam_gui_base", BASE_SCRIPT)
if spec is None or spec.loader is None:
    raise RuntimeError(f"无法加载基础控制面板：{BASE_SCRIPT}")

base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

# 仅替换编码后端；相机、曝光、增益、帧率、码率和缓冲设置全部继承基础版。
base.VIDEO_CODEC = "h264_nvenc"
base.ENCODER_OPTIONS = {
    "preset": "p3",
    "tune": "ll",
    "rc": "cbr",
    "zerolatency": "1",
}
base.ENCODER_LABEL = "GPU / RTX 4080 NVENC"
base.WINDOW_TITLE = "大恒 4-Camera 录制控制面板 — RTX 4080 NVENC"


def main():
    base.main()


if __name__ == "__main__":
    main()
