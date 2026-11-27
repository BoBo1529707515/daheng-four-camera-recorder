#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
4-Camera Unified Recording to MP4 (Daheng Galaxy SDK + PyAV)
=============================================================
统一开启 4 台大恒 MER2-501-79U3M 黑白 USB3.0 相机，同步录制为 MP4 文件。

默认参数: 20fps, 曝光 20000us, 增益 20dB, 码率 30Mbps, 自动曝光/增益关闭

用法:
    python 4cam_record.py                            # 录制直到 Ctrl+C
    python 4cam_record.py --duration 60              # 录制 60 秒自动停止
    python 4cam_record.py --output D:\MyVideos       # 指定输出目录
    python 4cam_record.py --fps 15 --bitrate 20      # 15fps, 20Mbps 码率
    python 4cam_record.py --exposure 10000 --gain 10  # 覆盖曝光/增益

⚠ 运行前请关闭 GalaxyView！Galaxy SDK 不允许两个程序同时访问相机。

依赖:
    - Galaxy SDK (E:\GalaxySDK\GalaxySDK)
    - numpy, pillow, av (PyAV)
"""

import sys
import os
import time
import threading
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass, field

# ── Galaxy SDK 路径 ──────────────────────────────────────────
from portable_config import setup_sdk, OUTPUT, CAMERAS
GALAXY_SDK = setup_sdk()
sys.path.insert(0, str(GALAXY_SDK / "Development" / "Samples" / "Python"))
os.environ["PATH"] = os.pathsep.join([
    str(GALAXY_SDK / "APIDll" / "Win64"),
    str(GALAXY_SDK / "GenICam" / "bin" / "Win64_x64"),
    str(GALAXY_SDK),
    os.environ.get("PATH", "")
])

import gxipy as gx
import numpy as np
import av


# ═══════════════════════════════════════════════════════════════
# 相机位置 → SN 映射（固定命名，不受 USB 枚举顺序影响）
# ═══════════════════════════════════════════════════════════════

CAM_POSITIONS: dict[str, str] = dict(CAMERAS)

# ═══════════════════════════════════════════════════════════════
# 默认配置（可用命令行参数覆盖）
# ═══════════════════════════════════════════════════════════════

@dataclass
class Config:
    """录制全局配置"""
    output_dir: Path = OUTPUT
    fps: int = 20                         # 目标帧率
    duration: float = 0                   # 录制时长（秒），0 = 直到 Ctrl+C
    exposure_us: float = 20000.0           # 曝光时间 (us)，必须 float
    gain_db: float = 20.0                 # 增益 (dB)
    bitrate_mbps: int = 30                # MP4 码率 (Mbps)，0 = 用 CRF 模式
    crf: int = 18                         # CRF 质量（仅在 bitrate=0 时生效）
    preset: str = "fast"                 # x264 速度预设，20fps 5MP 用 fast 避免跳变


# ═══════════════════════════════════════════════════════════════
# 相机录像器（每台相机一个实例，独立线程）
# ═══════════════════════════════════════════════════════════════

class CameraRecorder:
    """单台相机的录制器，运行在独立线程中"""

    def __init__(self, cam, name: str, sn: str, config: Config, session_dir: Path, session_tag: str):
        self.cam = cam
        self.name = name
        self.sn = sn
        self.cfg = config
        self.session_dir = session_dir
        self.session_tag = session_tag

        self._running = False
        self._thread: threading.Thread | None = None
        self._frame_count = 0
        self._start_time = 0.0
        self._error: str | None = None
        self._ready_event = threading.Event()
        self._start_event = threading.Event()

    def start(self):
        """开启流并启动录制线程"""
        self._running = True
        self.cam.stream_on()
        self._thread = threading.Thread(target=self._record_loop, daemon=True, name=self.name)
        self._thread.start()
        self._ready_event.wait()  # 等线程准备好

    def stop(self):
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=8)
        self.cam.stream_off()

    @property
    def frame_count(self) -> int:
        return self._frame_count

    @property
    def error(self) -> str | None:
        return self._error

    # ── 内部录制循环 ──

    def _record_loop(self):
        """录制主循环：取帧 → 编码 MP4"""
        try:
            raw = self.cam.data_stream[0].get_image(timeout=5000)
            if raw is None:
                self._error = "首帧超时"
                self._ready_event.set()
                return

            w, h = raw.get_width(), raw.get_height()
            print(f"[{self.name}] 分辨率: {w}×{h}, SN={self.sn}")

            output_path = self.session_dir / f"{self.name}_{self.session_tag}.mp4"
            container = av.open(str(output_path), "w")
            stream = container.add_stream("libx264", rate=self.cfg.fps)
            stream.width = w
            stream.height = h
            stream.pix_fmt = "yuv420p"
            if self.cfg.bitrate_mbps > 0:
                stream.options = {
                    "b": str(self.cfg.bitrate_mbps * 1_000_000),
                    "preset": self.cfg.preset,
                }
            else:
                stream.options = {"crf": str(self.cfg.crf), "preset": self.cfg.preset}

            print(f"[{self.name}] → {output_path.name}")

            self._ready_event.set()
            self._start_event.wait()

            self._start_time = time.perf_counter()
            self._frame_count = 0
            self._encode_frame(raw, stream, container)
            self._frame_count = 1
            t_last_status = time.perf_counter()

            while self._running:
                raw = self.cam.data_stream[0].get_image(timeout=1000)
                if raw is None:
                    continue
                if raw.get_status() == gx.GxFrameStatusList.INCOMPLETE:
                    continue

                self._encode_frame(raw, stream, container)
                self._frame_count += 1

                now = time.perf_counter()
                if now - t_last_status >= 2.0:
                    elapsed = now - self._start_time
                    fps_actual = self._frame_count / elapsed if elapsed > 0 else 0
                    print(f"[{self.name}] 已录 {self._frame_count} 帧, "
                          f"实际 {fps_actual:.1f} fps, 帧ID={raw.get_frame_id()}")
                    t_last_status = now
                raw = self.cam.data_stream[0].get_image(timeout=1000)
                if raw is None:
                    continue

                if raw.get_status() == gx.GxFrameStatusList.INCOMPLETE:
                    continue

                self._encode_frame(raw, stream, container)
                self._frame_count += 1

                # 每秒输出一次状态
                now = time.perf_counter()
                if now - t_last_status >= 2.0:
                    elapsed = now - self._start_time
                    fps_actual = self._frame_count / elapsed if elapsed > 0 else 0
                    print(f"[{self.name}] 已录 {self._frame_count} 帧, "
                          f"实际 {fps_actual:.1f} fps, 帧ID={raw.get_frame_id()}")
                    t_last_status = now

            # 冲洗编码器缓冲区
            for packet in stream.encode():
                container.mux(packet)
            container.close()

            elapsed = time.perf_counter() - self._start_time
            fps_actual = self._frame_count / elapsed if elapsed > 0 else 0
            print(f"[{self.name}] ✅ 完成: {self._frame_count} 帧, "
                  f"{fps_actual:.1f} fps, {output_path}")

        except Exception as e:
            self._error = str(e)
            print(f"[{self.name}] ❌ 错误: {e}")

    def _encode_frame(self, raw, stream, container):
        """将 Galaxy raw_image 编码写入 MP4（mono→gray 直接编码，省 3× 内存）"""
        arr = raw.get_numpy_array()
        if arr is None:
            return

        # 确保 contiguous（PyAV 要求）
        if not arr.flags['C_CONTIGUOUS']:
            arr = np.ascontiguousarray(arr)

        # mono → 'gray'，ffmpeg 自动 swscale → yuv420p + h264
        frame = av.VideoFrame.from_ndarray(arr, format='gray')
        frame.pts = self._frame_count  # PTS = 帧序号，搭配 rate=FPS，时长精准

        for packet in stream.encode(frame):
            container.mux(packet)


# ═══════════════════════════════════════════════════════════════
# 配置相机参数
# ═══════════════════════════════════════════════════════════════

def configure_camera(cam, config: Config):
    """统一配置相机参数（曝光、增益、触发模式等）"""
    rdf = cam.get_remote_device_feature_control()

    # ── 连续采集模式 ──
    try:
        rdf.get_enum_feature("TriggerMode").set("Off")
    except Exception as e:
        print(f"  ⚠ 设置 TriggerMode 失败: {e}")

    # ── 关闭自动曝光，设手动曝光时间 ──
    try:
        rdf.get_enum_feature("ExposureAuto").set("Off")
    except Exception as e:
        print(f"  ⚠ 设置 ExposureAuto=Off 失败: {e}")

    try:
        exp_feat = rdf.get_float_feature("ExposureTime")
        exp_range = exp_feat.get_range()
        val = float(max(exp_range["min"], min(config.exposure_us, exp_range["max"])))
        exp_feat.set(val)
        print(f"  ExposureTime = {val:.0f} us  [Auto=Off]  (range {exp_range['min']:.0f}–{exp_range['max']:.0f})")
    except Exception as e:
        print(f"  ⚠ 设置 ExposureTime 失败: {e}")

    # ── 关闭自动增益，设手动增益 ──
    try:
        rdf.get_enum_feature("GainAuto").set("Off")
    except Exception as e:
        print(f"  ⚠ 设置 GainAuto=Off 失败: {e}")

    try:
        gain_feat = rdf.get_float_feature("Gain")
        gain_range = gain_feat.get_range()
        val = max(gain_range["min"], min(config.gain_db, gain_range["max"]))
        gain_feat.set(val)
        print(f"  Gain = {val:.2f} dB  [Auto=Off]  (range {gain_range['min']:.2f}–{gain_range['max']:.2f})")
    except Exception as e:
        print(f"  ⚠ 设置 Gain 失败: {e}")

    # ── 锁定相机采集帧率（不让硬件跑满）──
    try:
        rdf.get_enum_feature("AcquisitionFrameRateMode").set(1)  # 0=Off, 1=On
    except Exception as e:
        print(f"  ⚠ 设置 AcquisitionFrameRateMode=On 失败: {e}")
    try:
        rdf.get_float_feature("AcquisitionFrameRate").set(float(config.fps))
        print(f"  AcquisitionFrameRate = {config.fps} fps  [硬件锁定]")
    except Exception as e:
        print(f"  ⚠ 设置 AcquisitionFrameRate 失败: {e}（相机将按曝光时间自由运行）")

    # 带宽限制关闭（USB3 无需限速）
    try:
        cam.DeviceLinkThroughputLimitMode.set(gx.GxDeviceLinkThroughputLimitMode.OFF)
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════
# 主程序
# ═══════════════════════════════════════════════════════════════

def parse_args():
    """简易命令行参数解析"""
    args = {"output_dir": None, "fps": None, "duration": None,
            "exposure": None, "gain": None, "bitrate": None,
            "crf": None, "preset": None}
    argv = sys.argv[1:]
    i = 0
    while i < len(argv):
        if argv[i] in ("--output", "-o") and i + 1 < len(argv):
            args["output_dir"] = argv[i + 1]; i += 2
        elif argv[i] == "--fps" and i + 1 < len(argv):
            args["fps"] = int(argv[i + 1]); i += 2
        elif argv[i] == "--duration" and i + 1 < len(argv):
            args["duration"] = float(argv[i + 1]); i += 2
        elif argv[i] == "--exposure" and i + 1 < len(argv):
            args["exposure"] = float(argv[i + 1]); i += 2
        elif argv[i] == "--gain" and i + 1 < len(argv):
            args["gain"] = float(argv[i + 1]); i += 2
        elif argv[i] == "--crf" and i + 1 < len(argv):
            args["crf"] = int(argv[i + 1]); i += 2
        elif argv[i] == "--preset" and i + 1 < len(argv):
            args["preset"] = argv[i + 1]; i += 2
        elif argv[i] == "--bitrate" and i + 1 < len(argv):
            args["bitrate"] = int(argv[i + 1]); i += 2
        elif argv[i] in ("-h", "--help"):
            print(__doc__)
            sys.exit(0)
        else:
            i += 1
    return args


def main():
    args = parse_args()

    # 构建配置
    cfg = Config()
    if args["output_dir"]:  cfg.output_dir = Path(args["output_dir"])
    if args["fps"]:         cfg.fps = args["fps"]
    if args["duration"]:    cfg.duration = args["duration"]
    if args["exposure"]:    cfg.exposure_us = args["exposure"]
    if args["gain"]:        cfg.gain_db = args["gain"]
    if args["bitrate"] is not None: cfg.bitrate_mbps = args["bitrate"]
    if args["crf"] is not None:     cfg.crf = args["crf"]
    if args["preset"]:      cfg.preset = args["preset"]

    print("=" * 60)
    print("大恒 Galaxy 4-Camera Unified MP4 Recorder")
    print(f"输出目录: {cfg.output_dir}")
    print(f"帧率: {cfg.fps} fps  时长: {cfg.duration if cfg.duration > 0 else '直到 Ctrl+C'}")
    if cfg.bitrate_mbps > 0:
        print(f"码率: {cfg.bitrate_mbps} Mbps")
    else:
        print(f"CRF: {cfg.crf}")
    print(f"预设: {cfg.preset}  曝光: {cfg.exposure_us:.0f}us  增益: {cfg.gain_db:.0f}dB")
    print("=" * 60)

    # ── 0. 检查 GalaxyView 是否在运行 ──
    try:
        import subprocess
        result = subprocess.run(
            ['tasklist', '/FI', 'IMAGENAME eq GalaxyView.exe', '/FO', 'CSV', '/NH'],
            capture_output=True, text=True, timeout=5
        )
        if 'GalaxyView' in result.stdout:
            print("\n⚠ 检测到 GalaxyView 正在运行！")
            print("  Galaxy SDK 不允许两个程序同时访问相机。")
            print("  请先关闭 GalaxyView 再运行本脚本。\n")
    except Exception:
        pass

    # ── 0.5. 创建实验子文件夹 ──
    WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    now = datetime.now()
    session_tag = f"{now:%Y%m%d}_{WEEKDAYS[now.weekday()]}_{now:%H.%M.%S}"
    session_dir = cfg.output_dir / session_tag
    session_dir.mkdir(parents=True, exist_ok=True)
    print(f"\n📁 实验文件夹: {session_dir}")

    # ── 1. 枚举设备 ──
    print("\n[1] 枚举设备...")
    device_manager = gx.DeviceManager()
    dev_num, dev_info_list = device_manager.update_all_device_list()
    if dev_num == 0:
        print("❌ 未发现相机，请检查连接和驱动")
        sys.exit(1)
    print(f"✅ 发现 {dev_num} 台设备")

    # ── 2. 打开每台相机并配置 ──
    print("\n[2] 打开并配置相机...")
    recorders: list[CameraRecorder] = []
    for dev_info in dev_info_list:
        sn = dev_info.get("sn")
        display_name = dev_info.get("display_name", sn)
        pos_name = CAM_POSITIONS.get(sn, sn)
        print(f"\n  --- {pos_name}: {display_name} ---")

        try:
            cam = device_manager.open_device_by_sn(sn)
            configure_camera(cam, cfg)
            rec = CameraRecorder(cam, pos_name, sn, cfg, session_dir, session_tag)
            recorders.append(rec)
        except Exception as e:
            err_str = str(e)
            print(f"  ❌ 打开失败: {e}")
            if "-1004" in err_str or "already been open" in err_str.lower():
                print(f"     💡 请关闭 GalaxyView 或其他占用相机的程序后重试")

    if not recorders:
        print("❌ 未能打开任何相机")
        sys.exit(1)

    # ── 3. 统一开启录制 ──
    print(f"\n[3] 同步启动 {len(recorders)} 台相机录制...")
    for rec in recorders:
        rec.start()  # 每台 stream_on + 线程就绪后返回

    # 同时触发所有线程
    for rec in recorders:
        rec._start_event.set()

    t0 = time.perf_counter()
    print("▶ 录制中，按 Ctrl+C 停止...\n")

    # ── 4. 等待停止信号 ──
    try:
        if cfg.duration > 0:
            time.sleep(cfg.duration)
            print(f"\n⏱ 达到设定时长 {cfg.duration}s，停止录制...")
        else:
            while True:
                time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n⏹ 收到 Ctrl+C，停止录制...")

    # ── 5. 同步停止 ──
    print("\n[4] 同步停止所有相机...")
    for rec in recorders:
        rec._running = False      # 先全部发停止信号
    for rec in recorders:
        rec.stop()                # 再逐个 join + stream_off

    # ── 6. 关闭设备 ──
    print("\n[5] 关闭设备...")
    for rec in recorders:
        rec.cam.close_device()

    # ── 汇总 ──
    total_elapsed = time.perf_counter() - t0
    total_frames = sum(r.frame_count for r in recorders)
    print("\n" + "=" * 60)
    print("📊 录制汇总")
    print("-" * 60)
    for rec in recorders:
        status = "✅" if rec.error is None else f"❌ {rec.error}"
        print(f"  {rec.name} ({rec.sn}): {rec.frame_count} 帧  {status}")
    print(f"  总计: {total_frames} 帧, 用时 {total_elapsed:.1f}s")
    print(f"  输出: {cfg.output_dir}")
    print("=" * 60)


if __name__ == "__main__":
    main()
