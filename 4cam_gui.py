#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
大恒 4-Camera 录制控制面板 (PyQt5 GUI)
=======================================
选择相机、设定时长、一键录制/停止。

用法:
    python 4cam_gui.py           # 启动 GUI
    python 4cam_gui.py --cli     # 无 GUI，命令行模式
"""

import sys
import os
import math
import queue
import time
import threading
import json
from pathlib import Path
from datetime import datetime
from fractions import Fraction

# ── Galaxy SDK 路径 ──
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

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QGroupBox, QCheckBox, QPushButton, QLabel, QLineEdit,
    QProgressBar, QTextEdit, QGridLayout, QFrame, QSizePolicy, QMessageBox,
    QFileDialog, QSpinBox, QDoubleSpinBox
)
from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QThread, QSettings
from PyQt5.QtGui import QFont, QColor, QPalette

# ═══════════════════════════════════════════════════════════════
# 配置
# ═══════════════════════════════════════════════════════════════

OUTPUT_DIR = OUTPUT
FPS = 20
EXPOSURE_US = 20000.0
GAIN_DB = 20.0
CAMERA_SETTINGS = {}
BITRATE_MBPS = 30
PRESET = "fast"
ACQUISITION_BUFFERS = 64             # 每台约 321 MB，可吸收约 3.2 秒的短时编码阻塞
ENCODE_QUEUE_FRAMES = 256             # 每台最多约 1.28 GB；采集与编码解耦
VIDEO_CODEC = "libx264"
ENCODER_OPTIONS = {"preset": PRESET}
ENCODER_LABEL = "CPU / x264"
WINDOW_TITLE = "大恒 4-Camera 录制控制面板"

CAM_POSITIONS: dict[str, str] = dict(CAMERAS)

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


# ═══════════════════════════════════════════════════════════════
# 录制线程
# ═══════════════════════════════════════════════════════════════

class RecorderThread(QThread):
    """后台录制线程；每台相机使用独立编码线程。"""
    status_update = pyqtSignal(str, int, float, str)  # name, frames, fps, state
    recording_finished = pyqtSignal(bool, str)       # success, message

    def __init__(self, selected_cams: dict, session_dir: Path, session_tag: str, duration: float):
        super().__init__()
        self.selected_cams = selected_cams   # {sn: name}
        self.session_dir = session_dir
        self.session_tag = session_tag
        self.duration = duration
        self._stop_flag = threading.Event()
        self._start_event = threading.Event()
        self._error_lock = threading.Lock()
        self._errors: dict[str, str] = {}
        self._dropped_frames: dict[str, int] = {}
        self._capture_start = 0.0
        self.recorders = []

    def stop(self):
        self._stop_flag.set()

    def run(self):
        threads: list[threading.Thread] = []
        ready_events: list[threading.Event] = []
        success = False
        message = "录制未开始"
        try:
            device_manager = gx.DeviceManager()
            dev_num, dev_info_list = device_manager.update_all_device_list()
            if dev_num == 0:
                raise RuntimeError("未检测到相机；请检查连接，并确认 GalaxyView 已关闭")

            online = {info.get("sn"): info for info in dev_info_list}
            missing = [name for sn, name in self.selected_cams.items() if sn not in online]
            if missing:
                for name in missing:
                    self.status_update.emit(name, 0, 0.0, "❌ 离线")
                raise RuntimeError(f"选中的相机离线：{', '.join(missing)}")

            # 选中的相机必须全部成功打开，避免实验中悄悄少一路。
            for sn, name in self.selected_cams.items():
                name = self.selected_cams[sn]
                try:
                    cam = device_manager.open_device_by_sn(sn)
                    self.recorders.append((cam, name, sn))
                    self._configure(cam)
                    self.status_update.emit(
                        name, 0, 0.0,
                        f"已就绪 · 缓冲 {ACQUISITION_BUFFERS} 帧 · {ENCODER_LABEL}",
                    )
                except Exception as e:
                    self.status_update.emit(name, 0, 0.0, f"❌ 打开/配置失败：{e}")
                    raise RuntimeError(f"{name} 打开/配置失败：{e}") from e

            # 先启动所有相机流，再让编码线程准备输出文件。
            for cam, name, sn in self.recorders:
                cam.stream_on()

            for cam, name, sn in self.recorders:
                output_path = self.session_dir / f"{name}_{self.session_tag}.mp4"
                ready = threading.Event()
                t = threading.Thread(
                    target=self._record_one,
                    args=(cam, name, output_path, ready),
                    name=f"encode-{name}",
                )
                ready_events.append(ready)
                threads.append(t)
                t.start()

            # 等所有编码器都准备好，任何一路失败都不开始实验。
            for ready in ready_events:
                if not ready.wait(timeout=15):
                    raise RuntimeError("编码器初始化超时")
            if self._errors:
                raise RuntimeError("；".join(self._errors.values()))

            # 丢弃启动阶段缓存帧，然后以同一个起点释放四个采集线程。
            for cam, _, _ in self.recorders:
                cam.data_stream[0].flush_queue()
            self._capture_start = time.perf_counter()
            self._start_event.set()

            while not self._stop_flag.is_set():
                if self.duration > 0 and time.perf_counter() - self._capture_start >= self.duration:
                    break
                time.sleep(0.05)

            self._stop_flag.set()
            self._start_event.set()
            for t in threads:
                t.join()  # 编码线程完整冲洗并关闭 MP4 后才能关闭相机

            if self._errors:
                message = "；".join(self._errors.values())
            else:
                missing_files = []
                for _, name, _ in self.recorders:
                    path = self.session_dir / f"{name}_{self.session_tag}.mp4"
                    if not path.exists() or path.stat().st_size < 1024:
                        missing_files.append(name)
                if missing_files:
                    message = f"输出文件无效：{', '.join(missing_files)}"
                elif any(self._dropped_frames.values()):
                    details = "，".join(
                        f"{name} {count} 帧"
                        for name, count in self._dropped_frames.items()
                        if count
                    )
                    message = f"录制完成，但检测到丢帧：{details}"
                else:
                    success = True
                    message = "录制完成，所有 MP4 已安全关闭"

        except Exception as e:
            message = str(e)
        finally:
            self._stop_flag.set()
            self._start_event.set()
            for t in threads:
                if t.is_alive():
                    t.join()
            for cam, name, sn in self.recorders:
                try:
                    cam.stream_off()
                except Exception:
                    pass
                try:
                    cam.close_device()
                except Exception:
                    pass
            self.recording_finished.emit(success, message)

    def _configure(self, cam):
        rdf = cam.get_remote_device_feature_control()
        setting=CAMERA_SETTINGS.get(str(cam.DeviceSerialNumber.get()),{})
        rdf.get_enum_feature("TriggerMode").set("Off")
        rdf.get_enum_feature("ExposureAuto").set("Off")
        exp_feat = rdf.get_float_feature("ExposureTime")
        exp_range = exp_feat.get_range()
        exp_feat.set(float(max(exp_range["min"], min(setting.get('exposure_us',EXPOSURE_US), exp_range["max"]))))

        rdf.get_enum_feature("GainAuto").set("Off")
        gain_feat = rdf.get_float_feature("Gain")
        gain_range = gain_feat.get_range()
        gain_feat.set(float(max(gain_range["min"], min(setting.get('gain_db',GAIN_DB), gain_range["max"]))))

        rdf.get_enum_feature("PixelFormat").set("Mono8")
        rdf.get_enum_feature("AcquisitionFrameRateMode").set(gx.GxSwitchEntry.ON)
        rdf.get_float_feature("AcquisitionFrameRate").set(float(FPS))
        cam.DeviceLinkThroughputLimitMode.set(gx.GxSwitchEntry.OFF)

        # 默认缓冲较小；x264 偶发阻塞时会整批覆盖约 15 帧。
        # 64 帧在 20 fps 下提供约 3.2 秒缓冲，每台占用约 321 MB。
        data_stream = cam.data_stream[0]
        data_stream.set_acquisition_buffer_number(ACQUISITION_BUFFERS)
        data_stream.StreamBufferHandlingMode.set(
            gx.GxDSStreamBufferHandlingModeEntry.OLDEST_FIRST
        )

    def _set_error(self, name: str, error: str):
        with self._error_lock:
            self._errors[name] = f"{name}：{error}"
        self.status_update.emit(name, 0, 0.0, f"❌ {error}")

    def _record_one(self, cam, name, output_path, ready_event):
        container = None
        stream = None
        capture_thread = None
        frame_queue: queue.Queue = queue.Queue(maxsize=ENCODE_QUEUE_FRAMES)
        capture_done = threading.Event()
        capture_stats = {
            "first_frame_id": None,
            "last_frame_id": None,
            "dropped_frames": 0,
            "captured_frames": 0,
        }
        frame_count = 0
        t_last_status = 0.0

        def capture_loop():
            """只负责取帧和复制，绝不在 Galaxy SDK 取帧线程中编码。"""
            try:
                self._start_event.wait()
                if self._stop_flag.is_set():
                    return

                while not self._stop_flag.is_set():
                    raw = cam.data_stream[0].get_image(timeout=500)
                    if raw is None:
                        continue
                    if raw.get_status() == gx.GxFrameStatusList.INCOMPLETE:
                        continue

                    frame_id = int(raw.get_frame_id())
                    first_id = capture_stats["first_frame_id"]
                    last_id = capture_stats["last_frame_id"]
                    if first_id is None:
                        capture_stats["first_frame_id"] = frame_id
                    if last_id is not None and frame_id > last_id + 1:
                        capture_stats["dropped_frames"] += frame_id - last_id - 1
                    capture_stats["last_frame_id"] = frame_id

                    arr = raw.get_numpy_array()
                    if arr is None:
                        continue
                    # Galaxy SDK 会复用底层缓冲，必须复制后才能交给编码线程。
                    arr = np.array(arr, copy=True, order="C")
                    while True:
                        try:
                            frame_queue.put((frame_id, arr), timeout=0.2)
                            capture_stats["captured_frames"] += 1
                            break
                        except queue.Full:
                            if self._stop_flag.is_set():
                                return
            except Exception as e:
                self._set_error(name, f"采集失败：{e}")
                self._stop_flag.set()
                self._start_event.set()
            finally:
                capture_done.set()

        try:
            w, h = int(cam.Width.get()), int(cam.Height.get())
            container = av.open(str(output_path), "w")
            stream = container.add_stream(VIDEO_CODEC, rate=FPS)
            stream.width = w
            stream.height = h
            stream.pix_fmt = "yuv420p"
            stream.bit_rate = BITRATE_MBPS * 1_000_000
            stream.options = ENCODER_OPTIONS.copy()
            stream.codec_context.time_base = Fraction(1, FPS)

            capture_thread = threading.Thread(
                target=capture_loop,
                name=f"capture-{name}",
            )
            capture_thread.start()
            ready_event.set()
            self._start_event.wait()
            if self._stop_flag.is_set():
                return

            t_last_status = self._capture_start
            self.status_update.emit(name, 0, 0.0, "录制中")

            # 停止采集后仍要排空队列，确保尾部帧进入 MP4。
            while not capture_done.is_set() or not frame_queue.empty():
                try:
                    frame_id, arr = frame_queue.get(timeout=0.2)
                except queue.Empty:
                    continue

                frame = av.VideoFrame.from_ndarray(arr, format='gray')
                frame.pts = frame_id - capture_stats["first_frame_id"]
                frame.time_base = Fraction(1, FPS)
                for packet in stream.encode(frame):
                    container.mux(packet)

                frame_count += 1
                now = time.perf_counter()
                if now - t_last_status >= 1.0:
                    elapsed = now - self._capture_start
                    captured_frames = capture_stats["captured_frames"]
                    fps_captured = captured_frames / elapsed if elapsed > 0 else 0
                    dropped_frames = capture_stats["dropped_frames"]
                    queued = frame_queue.qsize()
                    state = f"录制中 · 待编码 {queued}"
                    if dropped_frames:
                        state = f"⚠ 丢帧 {dropped_frames} · 待编码 {queued}"
                    self.status_update.emit(name, captured_frames, fps_captured, state)
                    t_last_status = now

        except Exception as e:
            self._set_error(name, str(e))
            self._stop_flag.set()
            self._start_event.set()
        finally:
            ready_event.set()
            if capture_thread is not None:
                capture_thread.join()
            try:
                if stream is not None:
                    for packet in stream.encode():
                        container.mux(packet)
            except Exception as e:
                self._set_error(name, f"冲洗编码器失败：{e}")
            finally:
                if container is not None:
                    try:
                        container.close()
                    except Exception as e:
                        self._set_error(name, f"关闭 MP4 失败：{e}")

            dropped_frames = capture_stats["dropped_frames"]
            self._dropped_frames[name] = dropped_frames
            if name not in self._errors:
                first_id = capture_stats["first_frame_id"]
                last_id = capture_stats["last_frame_id"]
                media_slots = (last_id - first_id + 1) if first_id is not None else 0
                media_duration = media_slots / FPS if media_slots > 0 else 0.0
                fps_written = frame_count / media_duration if media_duration > 0 else 0.0
                state = "✅ 完成" if dropped_frames == 0 else f"⚠ 完成，丢帧 {dropped_frames}"
                self.status_update.emit(name, frame_count, fps_written, state)


# ═══════════════════════════════════════════════════════════════
# 主窗口
# ═══════════════════════════════════════════════════════════════

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.setMinimumSize(580, 500)

        self.recorder_thread: RecorderThread | None = None
        self.status_labels: dict[str, QLabel] = {}
        self.cam_checkboxes: dict[str, QCheckBox] = {}
        self.valid_recording_checkbox: QCheckBox | None = None
        self.session_dir: Path | None = None
        self._selected_for_run: set[str] = set()
        self.preferences = QSettings(str(Path(__file__).with_name('user_settings.ini')), QSettings.IniFormat)

        self._setup_ui()
        self._restore_preferences()
        self._detect_cameras()
        self._update_folder_preview()

        # 定时刷新文件夹名预览
        self._timer = QTimer()
        self._timer.timeout.connect(self._update_folder_preview)
        self._timer.start(30000)

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setSpacing(10)

        # ── 相机选择 ──
        cam_group = QGroupBox("📷 选择相机")
        cam_layout = QHBoxLayout()
        for pos_name in ["左上_TL", "右上_TR", "左下_BL", "右下_BR"]:
            cb = QCheckBox(pos_name)
            cb.setChecked(True)
            cb.setMinimumWidth(100)
            cam_layout.addWidget(cb)
            self.cam_checkboxes[pos_name] = cb
        cam_group.setLayout(cam_layout)
        main_layout.addWidget(cam_group)

        # ── 时长与输出 ──
        mid_layout = QHBoxLayout()

        # 时长
        dur_group = QGroupBox("⏱ 录制时长")
        self.duration_group=dur_group
        dur_layout = QVBoxLayout()
        btn_layout = QHBoxLayout()
        for secs, label in [
            (10, "10s"),
            (30, "30s"),
            (60, "60s"),
            (300, "5min"),
            (600, "10min"),
            (1800, "30min"),
            (0, "无限"),
        ]:
            btn = QPushButton(label)
            btn.setFixedWidth(55)
            btn.clicked.connect(lambda checked, s=secs: self._set_duration(s))
            btn_layout.addWidget(btn)
        dur_layout.addLayout(btn_layout)

        custom_layout = QHBoxLayout()
        custom_layout.addWidget(QLabel("自定义:"))
        self.duration_input = QLineEdit("")
        self.duration_input.setPlaceholderText("秒数（空=无限）")
        self.duration_input.setFixedWidth(100)
        custom_layout.addWidget(self.duration_input)
        custom_layout.addStretch()
        dur_layout.addLayout(custom_layout)
        dur_group.setLayout(dur_layout)
        mid_layout.addWidget(dur_group)

        # 输出预览
        out_group = QGroupBox("📁 输出")
        out_layout = QVBoxLayout()
        self.output_input = QLineEdit(str(OUTPUT_DIR))
        self.output_input.setMinimumWidth(230)
        self.output_input.textChanged.connect(self._output_changed)
        out_layout.addWidget(self.output_input)
        self.browse_button = QPushButton('选择保存目录…')
        self.browse_button.clicked.connect(self._browse_output)
        out_layout.addWidget(self.browse_button)
        self.folder_label = QLabel("")
        self.folder_label.setStyleSheet("color: #666; font-size: 11px;")
        out_layout.addWidget(self.folder_label)
        self.valid_recording_checkbox = QCheckBox("本次视频录制是否有效")
        self.valid_recording_checkbox.stateChanged.connect(lambda _state: self._update_folder_preview())
        out_layout.addWidget(self.valid_recording_checkbox)
        out_group.setLayout(out_layout)
        mid_layout.addWidget(out_group)

        main_layout.addLayout(mid_layout)

        self.parameter_group = QGroupBox('采集与录像参数（录制前调整）')
        params = QGridLayout(self.parameter_group)
        self.fps_input = QSpinBox(); self.fps_input.setRange(1,79); self.fps_input.setValue(FPS)
        self.bitrate_input = QSpinBox(); self.bitrate_input.setRange(1,100); self.bitrate_input.setValue(BITRATE_MBPS); self.bitrate_input.setSuffix(' Mbps/路')
        for i,(label,widget) in enumerate([('目标帧率',self.fps_input),('录像码率',self.bitrate_input)]):
            params.addWidget(QLabel(label),i//2,(i%2)*2);params.addWidget(widget,i//2,(i%2)*2+1)
        self.exposure_inputs={};self.gain_inputs={}
        params.addWidget(QLabel('相机'),1,0);params.addWidget(QLabel('曝光时间'),1,1);params.addWidget(QLabel('手动增益'),1,2)
        for row,(sn,name) in enumerate(CAM_POSITIONS.items(),2):
            exposure=QDoubleSpinBox();exposure.setRange(20,1000000);exposure.setDecimals(0);exposure.setValue(EXPOSURE_US);exposure.setSuffix(' μs')
            gain=QDoubleSpinBox();gain.setRange(0,24);gain.setDecimals(1);gain.setValue(GAIN_DB);gain.setSuffix(' dB')
            self.exposure_inputs[sn]=exposure;self.gain_inputs[sn]=gain
            params.addWidget(QLabel(name+' · '+sn),row,0);params.addWidget(exposure,row,1);params.addWidget(gain,row,2,1,2)
        main_layout.addWidget(self.parameter_group)

        # ── 控制按钮 ──
        btn_layout = QHBoxLayout()
        self.start_btn = QPushButton("▶ 开始录制")
        self.start_btn.setMinimumHeight(45)
        self.start_btn.setStyleSheet(
            "QPushButton { background-color: #4CAF50; color: white; font-size: 16px; font-weight: bold; border-radius: 6px; }"
            "QPushButton:hover { background-color: #45a049; }"
            "QPushButton:disabled { background-color: #ccc; }"
        )
        self.start_btn.clicked.connect(self._start_recording)
        btn_layout.addWidget(self.start_btn)

        self.stop_btn = QPushButton("⏹ 停止录制")
        self.stop_btn.setMinimumHeight(45)
        self.stop_btn.setEnabled(False)
        self.stop_btn.setStyleSheet(
            "QPushButton { background-color: #f44336; color: white; font-size: 16px; font-weight: bold; border-radius: 6px; }"
            "QPushButton:hover { background-color: #d32f2f; }"
            "QPushButton:disabled { background-color: #ccc; }"
        )
        self.stop_btn.clicked.connect(self._stop_recording)
        btn_layout.addWidget(self.stop_btn)
        main_layout.addLayout(btn_layout)

        # ── 状态面板 ──
        status_group = QGroupBox("📊 录制状态")
        status_layout = QGridLayout()
        headers = ["相机", "帧数", "FPS", "状态"]
        for col, h in enumerate(headers):
            lbl = QLabel(h)
            lbl.setStyleSheet("font-weight: bold; color: #555;")
            status_layout.addWidget(lbl, 0, col)

        positions = ["左上_TL", "右上_TR", "左下_BL", "右下_BR"]
        for row, pos in enumerate(positions, 1):
            cb = self.cam_checkboxes.get(pos)
            status_layout.addWidget(QLabel(pos), row, 0)
            frames_lbl = QLabel("-")
            fps_lbl = QLabel("-")
            stat_lbl = QLabel("待机")
            status_layout.addWidget(frames_lbl, row, 1)
            status_layout.addWidget(fps_lbl, row, 2)
            status_layout.addWidget(stat_lbl, row, 3)
            self.status_labels[pos] = {"frames": frames_lbl, "fps": fps_lbl, "status": stat_lbl}

        status_group.setLayout(status_layout)
        main_layout.addWidget(status_group)

        # ── 进度条 ──
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        main_layout.addWidget(self.progress_bar)

    def _detect_cameras(self):
        """检测在线相机"""
        try:
            dm = gx.DeviceManager()
            n, info = dm.update_all_device_list()
            if n == 0:
                for cb in self.cam_checkboxes.values():
                    cb.setEnabled(False)
                    cb.setChecked(False)
                self.start_btn.setEnabled(False)
                self.start_btn.setText("⚠ 未检测到相机")
                return

            online_sns = {d.get("sn") for d in info}
            for pos_name, cb in self.cam_checkboxes.items():
                # 查找该位置对应的 SN 是否在线
                found = False
                for sn, name in CAM_POSITIONS.items():
                    if name == pos_name and sn in online_sns:
                        found = True
                        break
                cb.setEnabled(found)
                if found:
                    if pos_name in self.status_labels:
                        current = self.status_labels[pos_name]["status"].text()
                        if current in ("离线", "检测失败"):
                            self.status_labels[pos_name]["status"].setText("待机")
                else:
                    cb.setEnabled(False)
                    cb.setChecked(False)
                    if pos_name in self.status_labels:
                        self.status_labels[pos_name]["status"].setText("离线")

            self.start_btn.setText("▶ 开始录制")
            self.start_btn.setEnabled(any(cb.isEnabled() for cb in self.cam_checkboxes.values()))
        except Exception as e:
            self.start_btn.setEnabled(False)
            self.start_btn.setText("⚠ 相机检测失败")
            for pos_name, lbls in self.status_labels.items():
                lbls["status"].setText("检测失败")
            self.folder_label.setText(f"相机检测失败：{e}")

    def _update_folder_preview(self):
        now = datetime.now()
        tag = f"{now:%Y%m%d}_{WEEKDAYS[now.weekday()]}_{now:%H.%M.%S}"
        if self.valid_recording_checkbox and self.valid_recording_checkbox.isChecked():
            tag = f"{tag}_有效"
        preview = Path(self.output_input.text().strip()).expanduser() / tag
        self.folder_label.setText(f"→ {preview}")

    def _set_duration(self, secs: int):
        self.duration_input.setText(str(secs) if secs > 0 else "")

    def _output_changed(self):
        if hasattr(self,'folder_label'):self._update_folder_preview()

    def _browse_output(self):
        folder=QFileDialog.getExistingDirectory(self,'选择录像保存目录',self.output_input.text())
        if folder:self.output_input.setText(folder)

    def _restore_preferences(self):
        self.duration_input.setText(self.preferences.value('duration',''))
        self.output_input.setText(self.preferences.value('output_dir',str(OUTPUT_DIR)))
        controls=[('fps',self.fps_input),('bitrate_mbps',self.bitrate_input)]
        for sn in CAM_POSITIONS:
            controls.extend([(f'cameras/{sn}/exposure_us',self.exposure_inputs[sn]),(f'cameras/{sn}/gain_db',self.gain_inputs[sn])])
        for key,widget in controls:
            fallback=self.preferences.value(key.rsplit('/',1)[-1],widget.value())
            try:widget.setValue(float(self.preferences.value(key,fallback)) if isinstance(widget,QDoubleSpinBox) else int(self.preferences.value(key,fallback)))
            except (ValueError,TypeError):pass
        for _,widget in controls:
            widget.valueChanged.connect(self._save_preferences)
        self.duration_input.textChanged.connect(self._save_preferences)
        self.output_input.textChanged.connect(self._save_preferences)

    def _save_preferences(self,*_):
        self.preferences.setValue('duration',self.duration_input.text())
        self.preferences.setValue('output_dir',self.output_input.text())
        for key,widget in [('fps',self.fps_input),('bitrate_mbps',self.bitrate_input)]:self.preferences.setValue(key,widget.value())
        for sn in CAM_POSITIONS:
            self.preferences.setValue(f'cameras/{sn}/exposure_us',self.exposure_inputs[sn].value())
            self.preferences.setValue(f'cameras/{sn}/gain_db',self.gain_inputs[sn].value())
        self.preferences.sync()

    def _apply_parameters(self):
        global FPS,BITRATE_MBPS,CAMERA_SETTINGS
        FPS=self.fps_input.value();BITRATE_MBPS=self.bitrate_input.value()
        CAMERA_SETTINGS={sn:dict(exposure_us=self.exposure_inputs[sn].value(),gain_db=self.gain_inputs[sn].value()) for sn in CAM_POSITIONS}
        self._save_preferences()

    def _lock_settings(self,locked):
        for widget in [self.duration_group,self.output_input,self.browse_button,self.parameter_group]:widget.setEnabled(not locked)

    def _selected_positions(self) -> dict:
        """返回 {sn: name} 选中的相机"""
        result = {}
        for sn, name in CAM_POSITIONS.items():
            cb = self.cam_checkboxes.get(name)
            if cb and cb.isChecked() and cb.isEnabled():
                result[sn] = name
        return result

    def _start_recording(self):
        selected = self._selected_positions()
        if not selected:
            QMessageBox.warning(self, "提示", "请至少选择一台相机")
            return

        # 解析时长
        dur_text = self.duration_input.text().strip()
        try:
            duration = float(dur_text) if dur_text else 0.0
        except ValueError:
            QMessageBox.warning(self, "时长无效", "请输入有效秒数；留空表示持续录制")
            self.duration_input.setFocus()
            return
        if not math.isfinite(duration) or duration < 0:
            QMessageBox.warning(self, "时长无效", "时长必须是有限的非负数；0 或留空表示持续录制")
            self.duration_input.setFocus()
            return
        if duration > 7 * 24 * 3600:
            QMessageBox.warning(self, "时长过长", "单次录制最长支持 7 天")
            self.duration_input.setFocus()
            return

        # 创建实验子文件夹
        invalid=[CAM_POSITIONS[sn] for sn in selected if self.exposure_inputs[sn].value()>1000000/self.fps_input.value()]
        if invalid:
            QMessageBox.warning(self,'曝光与帧率不匹配','、'.join(invalid)+'：曝光时间不能超过一帧时长；请降低曝光或帧率。')
            return
        if not self.output_input.text().strip():
            QMessageBox.warning(self,'请选择保存目录','保存目录不能为空。')
            return
        self._apply_parameters()
        output_dir=Path(self.output_input.text().strip()).expanduser()
        now = datetime.now()
        session_tag = f"{now:%Y%m%d}_{WEEKDAYS[now.weekday()]}_{now:%H.%M.%S}"
        if self.valid_recording_checkbox and self.valid_recording_checkbox.isChecked():
            session_tag = f"{session_tag}_有效"
        self.session_dir = output_dir / session_tag
        suffix = 1
        while self.session_dir.exists():
            base_tag = f"{now:%Y%m%d}_{WEEKDAYS[now.weekday()]}_{now:%H.%M.%S}"
            if self.valid_recording_checkbox and self.valid_recording_checkbox.isChecked():
                base_tag = f"{base_tag}_有效"
            session_tag = f"{base_tag}_{suffix}"
            self.session_dir = output_dir / session_tag
            suffix += 1
        try:
            self.session_dir.mkdir(parents=True)
            (self.session_dir/'recording_settings.json').write_text(json.dumps(dict(fps=FPS,camera_settings={sn:CAMERA_SETTINGS[sn] for sn in selected},bitrate_mbps=BITRATE_MBPS,duration_s=duration,cameras=selected,encoder=ENCODER_LABEL,**self._extra_recording_settings()),ensure_ascii=False,indent=2),encoding='utf8')
        except Exception as e:
            QMessageBox.critical(self, "无法创建输出目录", str(e))
            return
        self.folder_label.setText(f"📂 录制中 → {self.session_dir}")
        self._selected_for_run = set(selected.values())

        # 重置状态
        for pos_name, lbls in self.status_labels.items():
            lbls["frames"].setText("0")
            lbls["fps"].setText("0.0")
            lbls["status"].setText("录制中" if pos_name in selected.values() else "待机")

        # 进度条
        if duration > 0:
            self.progress_bar.setVisible(True)
            self.progress_bar.setMaximum(int(duration * 10))
            self.progress_bar.setValue(0)
            self._progress_timer = QTimer()
            self._progress_timer.timeout.connect(lambda: self.progress_bar.setValue(
                min(self.progress_bar.value() + 1, self.progress_bar.maximum())
            ))
            self._progress_timer.start(100)
        else:
            self.progress_bar.setVisible(False)

        # 启动录制线程
        self.recorder_thread = RecorderThread(selected, self.session_dir, session_tag, duration)
        self._lock_settings(True)
        self.recorder_thread.status_update.connect(self._on_status_update)
        self.recorder_thread.recording_finished.connect(self._on_recording_finished)
        self.recorder_thread.start()

        # 更新 UI 状态
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        for cb in self.cam_checkboxes.values():
            cb.setEnabled(False)
        if self.valid_recording_checkbox:
            self.valid_recording_checkbox.setEnabled(False)

    def _stop_recording(self):
        if self.recorder_thread and self.recorder_thread.isRunning():
            self.recorder_thread.stop()
        self.stop_btn.setEnabled(False)

    def _on_status_update(self, name: str, frames: int, fps: float, state: str):
        if name in self.status_labels:
            lbls = self.status_labels[name]
            if frames >= 0:
                lbls["frames"].setText(str(frames))
                lbls["fps"].setText(f"{fps:.1f}")
            if state:
                lbls["status"].setText(state)

    def _on_recording_finished(self, success: bool, message: str):
        # 恢复 UI
        self._lock_settings(False)
        self.stop_btn.setEnabled(False)
        self.progress_bar.setVisible(False)
        if hasattr(self, '_progress_timer'):
            self._progress_timer.stop()

        if success:
            self.folder_label.setText(f"📂 已保存 → {self.session_dir}")
        else:
            self.folder_label.setText(f"❌ 录制失败 → {self.session_dir}")
            for pos_name in self._selected_for_run:
                lbls = self.status_labels[pos_name]
                if not lbls["status"].text().startswith(("❌", "⚠")):
                    lbls["status"].setText("❌ 未完成")

        # 重新检测相机（恢复可选状态）
        if self.valid_recording_checkbox:
            self.valid_recording_checkbox.setEnabled(True)
        self._detect_cameras()
        if not success:
            title = "录制警告" if "丢帧" in message else "录制失败"
            QMessageBox.critical(self, title, message)

    def closeEvent(self, event):
        self._save_preferences()
        if self.recorder_thread and self.recorder_thread.isRunning():
            reply = QMessageBox.question(self, "确认", "录制正在进行中，确定退出？",
                                         QMessageBox.Yes | QMessageBox.No)
            if reply == QMessageBox.Yes:
                self.recorder_thread.stop()
                if self.recorder_thread.wait(15000):
                    event.accept()
                else:
                    QMessageBox.warning(self, "正在安全停止", "编码器仍在关闭 MP4，请稍后再次关闭窗口")
                    event.ignore()
            else:
                event.ignore()
        else:
            event.accept()

    def _extra_recording_settings(self):
        return {}


# ═══════════════════════════════════════════════════════════════

def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    # 暗色主题
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(53, 53, 53))
    palette.setColor(QPalette.WindowText, Qt.white)
    palette.setColor(QPalette.Base, QColor(42, 42, 42))
    palette.setColor(QPalette.Text, Qt.white)
    palette.setColor(QPalette.Button, QColor(53, 53, 53))
    palette.setColor(QPalette.ButtonText, Qt.white)
    palette.setColor(QPalette.Highlight, QColor(42, 130, 218))
    app.setPalette(palette)

    window = MainWindow()
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
