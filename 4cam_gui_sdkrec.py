#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
大恒四相机控制面板——Galaxy SDK 官方录像版。

保留 4cam_gui.py 的界面、相机参数和会话目录规则，只替换录像后端：
Mono8 相机帧直接交给 GXCreateRecorder/GXAddFrame 保存为 H.264 MP4。
"""

import ctypes
import importlib.util
import json
import math
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path


BASE_SCRIPT = Path(__file__).with_name("4cam_gui.py")
spec = importlib.util.spec_from_file_location("four_cam_gui_base", BASE_SCRIPT)
if spec is None or spec.loader is None:
    raise RuntimeError(f"无法加载基础控制面板：{BASE_SCRIPT}")

base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

from gxipy import gxwrapper as gxw
from gxipy.StatusProcessor import StatusProcessor
from PyQt5.QtWidgets import (
    QButtonGroup,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QRadioButton,
    QVBoxLayout,
)


SDK_LABEL = "SDK 直录 · 丢帧 0"
BITRATE_KBPS = base.BITRATE_MBPS * 1000
from portable_config import STAGING, ROOT
STAGING_DIR = STAGING
BRIGHTNESS_PROFILE = ROOT / "camera_brightness_profile.json"
REFERENCE_VIDEO = Path("brightness_target_56.5")
REFERENCE_TARGET_MEAN = 56.5
BRIGHTNESS_TOLERANCE = 1.0
ACTIVE_BRIGHTNESS_MODE = "auto"


def load_brightness_profile():
    try:
        data = json.loads(BRIGHTNESS_PROFILE.read_text(encoding="utf-8"))
        if not isinstance(data.get("cameras"), dict):
            return {}
        return data
    except (OSError, ValueError, TypeError):
        return {}


class FullGxRecordParam(ctypes.Structure):
    """与 DxMediaProcDef.h 中 GX_RECORD_PARAM 完全一致的内存布局。"""

    _fields_ = [
        ("pixel_format", ctypes.c_int),
        ("video_format", ctypes.c_int),
        ("width", ctypes.c_uint32),
        ("height", ctypes.c_uint32),
        ("frame_rate", ctypes.c_uint32),
        ("bit_rate", ctypes.c_uint32),
        ("video_path", ctypes.c_char_p),
        ("reserved", ctypes.c_uint32 * 64),
    ]


class IndependentVideoSaver:
    """每台相机使用独立 GX_RECORDER_HANDLE，避免官方 Python 示例共享句柄。"""

    def __init__(self, record_param, path_bytes: bytes):
        self._handle = ctypes.c_void_p()
        self._record_param = record_param
        self._path_bytes = path_bytes
        self._closed = False
        # gxwrapper 的 Python 结构体遗漏了 reserved[64]；指针类型仍按它的
        # 前缀声明传入，但实际底层内存使用完整 C 结构体。
        record_param_ptr = ctypes.cast(
            ctypes.byref(self._record_param),
            ctypes.POINTER(gxw.GxRecordParam),
        )
        status = gxw.gx_create_recorder(
            record_param_ptr,
            ctypes.byref(self._handle),
        )
        StatusProcessor.process(status, "IndependentVideoSaver", "__init__")

    def add_frame(self, image_buffer):
        if self._closed:
            raise RuntimeError("录像句柄已经关闭")
        status = gxw.gx_add_frame(self._handle, image_buffer)
        StatusProcessor.process(status, "IndependentVideoSaver", "add_frame")

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._handle.value:
            status = gxw.gx_destroy_recorder(self._handle)
            StatusProcessor.process(status, "IndependentVideoSaver", "close")
            self._handle = ctypes.c_void_p()


class SDKRecorderThread(base.RecorderThread):
    """使用 Galaxy SDK 原生录像器；一台相机对应一个线程和一个录像句柄。"""

    def __init__(self, selected_cams, session_dir, session_tag, duration):
        super().__init__(selected_cams, session_dir, session_tag, duration)
        self.brightness_mode = ACTIVE_BRIGHTNESS_MODE
        self._brightness_profile = load_brightness_profile()
        self._profile_lock = threading.Lock()
        self._camera_gain: dict[str, float] = {}
        self._camera_brightness: dict[str, float] = {}

    def _configure(self, cam):
        """应用固定实验参数，并按模式设置每台相机的初始增益。"""
        super()._configure(cam)
        sn = str(cam.DeviceSerialNumber.get())
        saved = self._brightness_profile.get("cameras", {}).get(sn, {})
        requested_gain=base.CAMERA_SETTINGS.get(sn,{}).get('gain_db',base.GAIN_DB)
        initial_gain = float(requested_gain if self.brightness_mode=='manual' else saved.get('gain_db',requested_gain))

        rdf = cam.get_remote_device_feature_control()
        gain_feat = rdf.get_float_feature("Gain")
        gain_range = gain_feat.get_range()
        initial_gain = max(
            gain_range["min"], min(initial_gain, gain_range["max"])
        )
        gain_feat.set(float(initial_gain))
        self._camera_gain[sn] = float(initial_gain)

    def _measure_brightness(self, cam, sample_count=5):
        """测量稀疏采样后的全画面 Mono8 均值，降低校准 CPU 开销。"""
        stream = cam.data_stream[0]
        values = []
        discarded = 0
        deadline = time.perf_counter() + 5.0
        while len(values) < sample_count and time.perf_counter() < deadline:
            raw = stream.get_image(timeout=500)
            if raw is None:
                continue
            if raw.get_status() == base.gx.GxFrameStatusList.INCOMPLETE:
                continue
            if discarded < 3:
                discarded += 1
                continue
            image = raw.get_numpy_array()
            if image is None:
                continue
            sparse = image[::8, ::8]
            values.append(float(base.np.mean(sparse, dtype=base.np.float64)))

        if not values:
            raise RuntimeError("亮度校准未收到有效图像")
        return float(base.np.median(values))

    def _save_calibrated_gain(self, sn, name, gain_db, brightness):
        with self._profile_lock:
            cameras = self._brightness_profile.setdefault("cameras", {})
            cameras[sn] = {
                "position": name,
                "gain_db": round(float(gain_db), 3),
                "brightness_mean": round(float(brightness), 3),
            }
            self._brightness_profile.update({
                "version": 1,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "reference_video": str(REFERENCE_VIDEO),
                "target_mean": REFERENCE_TARGET_MEAN,
                "exposure_us": base.EXPOSURE_US,
                "pixel_format": "Mono8",
            })
            temp_path = BRIGHTNESS_PROFILE.with_suffix(".json.tmp")
            temp_path.write_text(
                json.dumps(
                    self._brightness_profile,
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            os.replace(temp_path, BRIGHTNESS_PROFILE)

    def _calibrate_brightness(self, cam, name, sn):
        """迭代修改单台相机增益，使空场均值接近参考视频。"""
        rdf = cam.get_remote_device_feature_control()
        gain_feat = rdf.get_float_feature("Gain")
        gain_range = gain_feat.get_range()
        gain_db = float(gain_feat.get())
        brightness = 0.0

        for attempt in range(5):
            self.status_update.emit(
                name,
                0,
                0.0,
                f"校准亮度 {attempt + 1}/5 · 目标 {REFERENCE_TARGET_MEAN:.1f}",
            )
            brightness = self._measure_brightness(cam)
            error = REFERENCE_TARGET_MEAN - brightness
            if abs(error) <= BRIGHTNESS_TOLERANCE:
                break

            # Mono8 亮度近似随模拟增益线性变化；限制单步幅度防止振荡。
            delta_db = 20.0 * math.log10(
                REFERENCE_TARGET_MEAN / max(brightness, 1.0)
            )
            delta_db = max(-6.0, min(delta_db, 6.0))
            new_gain = max(
                gain_range["min"],
                min(gain_db + delta_db, gain_range["max"]),
            )
            if abs(new_gain - gain_db) < 0.02:
                break
            gain_feat.set(float(new_gain))
            gain_db = float(new_gain)

        # 最后一次增益变化后重新测量，保存真实达到的亮度。
        brightness = self._measure_brightness(cam)
        gain_db = float(gain_feat.get())
        self._camera_gain[sn] = gain_db
        self._camera_brightness[sn] = brightness
        self._save_calibrated_gain(sn, name, gain_db, brightness)
        return gain_db, brightness

    def _record_one(self, cam, name, output_path, ready_event):
        saver = None
        staging_path = None
        frame_count = 0
        first_frame_id = None
        last_frame_id = None
        dropped_frames = 0
        t_last_status = 0.0

        try:
            width = int(cam.Width.get())
            height = int(cam.Height.get())

            # GXCreateRecorder 不接受中文路径。先在同一块 D 盘的纯英文目录
            # 录制，安全关闭 MP4 后再原子移动到最终实验目录。
            STAGING_DIR.mkdir(parents=True, exist_ok=True)
            sn = next(
                sn for sn, position in base.CAM_POSITIONS.items()
                if position == name
            )
            if self.brightness_mode == "auto":
                gain_db, brightness = self._calibrate_brightness(
                    cam, name, sn
                )
            else:
                gain_db = self._camera_gain.get(sn, base.GAIN_DB)
                brightness = self._measure_brightness(cam)
                self._camera_brightness[sn] = brightness
            brightness_info = (
                f"亮度 {brightness:.1f}/{REFERENCE_TARGET_MEAN:.1f}"
                f" · 增益 {gain_db:.1f}"
            )
            self.status_update.emit(
                name, 0, 0.0, f"已就绪 · {brightness_info}"
            )

            staging_token = f"{time.time_ns()}_{threading.get_ident()}"
            staging_path = STAGING_DIR / f"{sn}_{staging_token}.mp4"
            path_bytes = str(staging_path).encode("ascii")
            record_param = FullGxRecordParam()
            record_param.pixel_format = base.gx.GxPixelFormatEntry.MONO8
            record_param.video_format = (
                gxw.GxVideoFormatType.GX_VIDEO_FORMAT_H264_MP4
            )
            record_param.width = width
            record_param.height = height
            record_param.frame_rate = base.FPS
            record_param.bit_rate = base.BITRATE_MBPS * 1000
            record_param.video_path = path_bytes

            saver = IndependentVideoSaver(record_param, path_bytes)
            ready_event.set()
            self._start_event.wait()
            if self._stop_flag.is_set():
                return

            t_last_status = self._capture_start
            self.status_update.emit(
                name,
                0,
                0.0,
                f"录制中 · {brightness_info} · 丢帧 0",
            )

            while not self._stop_flag.is_set():
                raw = cam.data_stream[0].get_image(timeout=500)
                if raw is None:
                    continue
                if raw.get_status() == base.gx.GxFrameStatusList.INCOMPLETE:
                    continue

                frame_id = int(raw.get_frame_id())
                if first_frame_id is None:
                    first_frame_id = frame_id
                if last_frame_id is not None and frame_id > last_frame_id + 1:
                    dropped_frames += frame_id - last_frame_id - 1
                last_frame_id = frame_id

                # 直接传递 Mono8 SDK 缓冲，不创建 NumPy 数组，不做 YUV 转换。
                saver.add_frame(raw.frame_data.image_buf)
                frame_count += 1

                now = time.perf_counter()
                if now - t_last_status >= 1.0:
                    elapsed = now - self._capture_start
                    fps_actual = frame_count / elapsed if elapsed > 0 else 0.0
                    state = (
                        f"录制中 · {brightness_info}"
                        f" · 丢帧 {dropped_frames}"
                    )
                    if dropped_frames:
                        state = (
                            f"⚠ {brightness_info}"
                            f" · 丢帧 {dropped_frames}"
                        )
                    self.status_update.emit(name, frame_count, fps_actual, state)
                    t_last_status = now

        except Exception as exc:
            self._set_error(name, str(exc))
            self._stop_flag.set()
            self._start_event.set()
        finally:
            ready_event.set()
            if saver is not None:
                try:
                    saver.close()
                except Exception as exc:
                    self._set_error(name, f"关闭官方 MP4 失败：{exc}")

            if staging_path is not None and staging_path.exists():
                try:
                    try:
                        os.replace(staging_path, output_path)
                    except OSError:
                        shutil.copy2(staging_path, output_path)
                        staging_path.unlink()
                except Exception as exc:
                    self._set_error(
                        name,
                        f"移动 MP4 到实验目录失败：{exc}；临时文件：{staging_path}",
                    )

            self._dropped_frames[name] = dropped_frames
            if name not in self._errors:
                if first_frame_id is None:
                    self._set_error(name, "没有收到有效图像")
                else:
                    media_slots = last_frame_id - first_frame_id + 1
                    media_duration = media_slots / base.FPS
                    fps_written = (
                        frame_count / media_duration if media_duration > 0 else 0.0
                    )
                    state = (
                        f"✅ 完成 · {brightness_info} · 丢帧 {dropped_frames}"
                        if dropped_frames == 0
                        else (
                            f"⚠ 完成 · {brightness_info}"
                            f" · 丢帧 {dropped_frames}"
                        )
                    )
                    self.status_update.emit(
                        name, frame_count, fps_written, state
                    )


# MainWindow 在基础模块中按全局名称创建 RecorderThread。
base.RecorderThread = SDKRecorderThread
base.ENCODER_LABEL = SDK_LABEL
base.WINDOW_TITLE = "大恒 4-Camera 录制控制面板 — SDK 官方直录"


class SDKMainWindow(base.MainWindow):
    """在稳定版界面上增加录制前亮度模式选择。"""

    def __init__(self):
        super().__init__()
        self.setMinimumWidth(900)

    def _setup_ui(self):
        super()._setup_ui()

        profile = load_brightness_profile()
        cameras = profile.get("cameras", {})

        group = QGroupBox("💡 录制前亮度")
        self.brightness_group=group
        group_layout = QVBoxLayout(group)
        mode_layout = QHBoxLayout()

        self.brightness_mode_group = QButtonGroup(self)
        self.reuse_brightness_radio = QRadioButton("沿用上次四路增益")
        self.auto_brightness_radio = QRadioButton(
            '自动统一亮度'
        )
        self.manual_brightness_radio=QRadioButton('手动设置增益')
        self.brightness_mode_group.addButton(self.reuse_brightness_radio)
        self.brightness_mode_group.addButton(self.auto_brightness_radio)
        self.brightness_mode_group.addButton(self.manual_brightness_radio)
        mode_layout.addWidget(self.reuse_brightness_radio)
        mode_layout.addWidget(self.auto_brightness_radio)
        mode_layout.addWidget(self.manual_brightness_radio)
        mode_layout.addStretch(1)
        group_layout.addLayout(mode_layout)
        self.target_brightness_input=base.QDoubleSpinBox()
        self.target_brightness_input.setRange(1,254);self.target_brightness_input.setDecimals(1)
        try:self.target_brightness_input.setValue(float(self.preferences.value('brightness_target',REFERENCE_TARGET_MEAN)))
        except (ValueError,TypeError):self.target_brightness_input.setValue(REFERENCE_TARGET_MEAN)
        target_layout=QHBoxLayout();target_layout.addWidget(QLabel('自动校准目标（0—255 灰度）'));target_layout.addWidget(self.target_brightness_input);target_layout.addStretch();group_layout.addLayout(target_layout)

        if cameras:
            self.reuse_brightness_radio.setChecked(True)
            gains = []
            for sn, name in base.CAM_POSITIONS.items():
                gain = cameras.get(sn, {}).get("gain_db")
                if gain is not None:
                    gains.append(f"{name} {float(gain):.1f} dB")
            detail = "上次参数：" + "；".join(gains)
        else:
            self.reuse_brightness_radio.setEnabled(False)
            self.auto_brightness_radio.setChecked(True)
            detail = "尚无上次参数；首次使用请选择自动统一亮度。"

        self.brightness_detail_label = QLabel(
            detail
            + "\n自动校准前请保持四个视野为空场、照明稳定；"
            + f"参考：{REFERENCE_VIDEO.name}"
        )
        self.brightness_detail_label.setWordWrap(True)
        group_layout.addWidget(self.brightness_detail_label)

        main_layout = self.centralWidget().layout()
        main_layout.insertWidget(1, group)
        mode=self.preferences.value('brightness_mode','last' if cameras else 'auto')
        if mode=='manual':self.manual_brightness_radio.setChecked(True)
        elif mode=='auto':self.auto_brightness_radio.setChecked(True)
        for radio in [self.manual_brightness_radio,self.auto_brightness_radio,self.reuse_brightness_radio]:radio.toggled.connect(self._brightness_preferences)
        self.target_brightness_input.valueChanged.connect(self._brightness_preferences)
        self._brightness_preferences()

    def _brightness_preferences(self,*_):
        mode='auto' if self.auto_brightness_radio.isChecked() else ('manual' if self.manual_brightness_radio.isChecked() else 'last')
        self.preferences.setValue('brightness_mode',mode)
        self.preferences.setValue('brightness_target',self.target_brightness_input.value());self.preferences.sync()
        for widget in self.gain_inputs.values():widget.setEnabled(mode=='manual')
        self.target_brightness_input.setEnabled(mode=='auto')

    def _lock_settings(self,locked):
        super()._lock_settings(locked);self.brightness_group.setEnabled(not locked)

    def _apply_parameters(self):
        global REFERENCE_TARGET_MEAN
        super()._apply_parameters();REFERENCE_TARGET_MEAN=self.target_brightness_input.value()

    def _extra_recording_settings(self):
        return dict(brightness_mode=ACTIVE_BRIGHTNESS_MODE,brightness_target=self.target_brightness_input.value())

    def _start_recording(self):
        global ACTIVE_BRIGHTNESS_MODE
        ACTIVE_BRIGHTNESS_MODE = (
            'auto' if self.auto_brightness_radio.isChecked() else ('manual' if self.manual_brightness_radio.isChecked() else 'last')
        )
        super()._start_recording()


base.MainWindow = SDKMainWindow


def main():
    base.main()


if __name__ == "__main__":
    main()
