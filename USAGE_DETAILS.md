# 大恒四相机录制系统

Windows 64 位四路相机录制程序，提供 Galaxy SDK 直录、CPU x264 和 NVIDIA NVENC 三种后端。默认启动 Galaxy SDK 直录界面，支持选择相机、定时录制、持续录制、停止保存和四路亮度校准。

## 换电脑使用

### 一键安装版

从 GitHub Releases 下载最新版本的 `DahengRecorderSetup.exe`，双击运行。安装包内置 Python 3.13.5、全部 Python 依赖以及本机使用的大恒 Galaxy SDK 2.6.2606.9121 原厂安装程序，软件安装过程无需联网或自行找驱动。软件安装在当前用户的 `%LOCALAPPDATA%/DahengFourCameraRecorder`，重复安装保留 `config.json`、录制偏好与亮度校准。

已安装 Galaxy SDK 的电脑自动复用；未安装时自动打开包内的大恒安装向导，按提示允许管理员权限、确认厂家许可，并保留 USB3 驱动和 Python 开发组件。厂商向导关闭后，本安装程序继续完成配置和快捷方式，无需重新运行。安装日志在软件目录 `install.log`。系统如提示重启，按厂商要求重启后再使用。

安装完成后，双击桌面“大恒四相机录制”。同一套相机无需修改序列号；使用其他相机时编辑安装目录中的 `config.json`。安装程序为本项目自行构建，未购买商业代码签名证书。

### 源码包安装

1. 将整个文件夹解压到本地，例如 `C:\DahengRecorder`。
2. 源码方式安装 **64 位 Python 3.13**（保留 Python Launcher），另行安装大恒 Galaxy SDK，包含 USB3 相机驱动及 Python 开发示例。完整 EXE 安装版已经内置这些安装资源。
3. 打开 GalaxyView，确认四台相机能正常出图，然后关闭 GalaxyView，释放设备。
4. 双击 `install.cmd`，联网安装固定版本依赖。
5. 编辑 `config.json`：`sdk_root` 填 SDK 的根目录（里面应有 `Development`、`APIDll`），JSON 路径使用 `/`，例如 `C:/Program Files/Daheng Imaging/GalaxySDK`；`output_dir` 设置录像目录；`staging_dir` 必须是可写的纯英文路径，例如 `C:/DahengRecordTemp`。
6. 双击 `check.cmd` 检查依赖、目录和四台相机序列号。
7. 双击 `start.cmd`，选择相机、时长和亮度模式，先录制 10 秒，正常点击停止并等待保存完成，播放四路 MP4 后开始实验。

同一套相机搬电脑时，保留 `cameras` 序列号映射；换了相机时，将序列号改成 GalaxyView 或检查脚本显示的新值。中文位置名可以保留。

## 参数与保存

### 界面设置与记忆

录制时长可选预设、自定义秒数或无限；保存目录可直接填写或点击“选择保存目录”。软件自动记住这两项以及帧率、曝光、增益、码率和亮度模式，下次打开恢复上次选择。设置保存为安装目录的 `user_settings.ini`，升级时保留。每次录像同时保存 `recording_settings.json`，记录该次请求参数与相机映射。

| 可调项目 | 用途 | 默认值 |
|---|---|---|
| 目标帧率 | 时间分辨率与采集负载 | 20 FPS |
| 曝光时间 | 亮度与运动模糊 | 20,000 μs |
| 手动增益 | 手动亮度补偿，仅手动模式启用 | 20 dB |
| 录像码率 | 压缩画质与文件大小 | 30 Mbps/路 |
| 亮度模式 | 自动统一、沿用各路校准增益、手动增益 | 首次自动 |
| 自动亮度目标 | 自动增益校准的灰度目标 | 56.5 |

曝光和手动增益按序列号独立设置和记忆，帧率和码率统一作用于所选相机。“手动设置增益”使用各路填写值；“沿用上次四路增益”使用各路校准值；“自动统一亮度”重新计算各路增益。切换亮度模式会保留手动值。旧版统一曝光和增益迁移为四路初始值。参数在录制前调整，录制期间锁定。曝光不能超过一帧时间；帧率输入范围1—79，实际采集帧率看状态栏。

分辨率、ROI、像素格式、触发方式和采集缓冲暂维持录制链路的固定设置，避免改变既有视野、灰度数据和启动方式。

- 相机：原配置 MER2-501-79U3M，2448 × 2048、Mono8。
- 默认：20 FPS、曝光 20,000 μs、增益 20 dB、每路码率 30 Mbps。
- 四路按序列号命名为左上、右上、左下、右下；会话目录和 MP4 文件带时间戳。
- SDK 直录先写入纯英文临时目录，完成关闭后移到录像目录；跨盘也支持复制完成后移除临时文件。为减少收尾时间，建议临时目录与录像目录放在同一磁盘。
- 自动亮度目标为 56.5；在空场、稳定照明下校准。每路增益保存在程序目录 `camera_brightness_profile.json`。新电脑首次使用建议自动校准。
- 四路为软件协调启动，非硬件触发同步；逐帧严格同步实验需另配触发信号。
- 每路 30 Mbps 时四路约 15 MB/s，约 54 GB/小时；留足磁盘空间。四台 5MP 相机建议使用分散的 USB3 控制器和足够内存（建议 16 GB 以上）。

## 其他启动方式

在文件夹内打开终端：

```powershell
.\.venv\Scripts\python.exe 4cam_gui.py          # CPU 编码
.\.venv\Scripts\python.exe 4cam_gui_nvenc.py    # NVIDIA GPU 编码
.\.venv\Scripts\python.exe 4cam_record.py --duration 10
```

NVENC 需要支持 H.264 编码的 NVIDIA 显卡和驱动；SDK 直录与 CPU 版无需 CUDA、SLEAP 或社交控制模型。SDK 直录界面继承基础界面，安装时仍统一包含 PyAV。

## 常见问题

| 现象 | 处理 |
|---|---|
| 找不到 gxipy 或 DLL | 检查 SDK 根目录、Python 开发组件、64 位驱动；运行 check.cmd |
| 相机离线 | 检查序列号映射、USB3 连接，并关闭其他占用相机的软件 |
| 相机丢帧或帧率偏低 | 分散 USB 控制器、降低帧率，检查 CPU、内存和磁盘写入速度 |
| SDK 保存失败 | 临时目录使用纯英文路径，检查目录写入权限与空间 |
| 新电脑亮度不同 | 空场重新自动校准；校准前保持光源稳定 |
| NVENC 不可用 | 切换默认 SDK 直录或 CPU 编码 |

## 文件说明

`4cam_gui.py` 为基础界面；`4cam_gui_sdkrec.py` 为 SDK 独立句柄直录；`4cam_gui_nvenc.py` 为 GPU 编码入口；`4cam_record.py` 为命令行录制；`portable_config.py` 负责配置和 SDK 路径；`check_environment.py` 为环境检查。

移植版沿用现用录制代码，只对路径、相机映射和跨盘收尾作移植调整。原机器程序保持原样。来源和验证结果见 `PACKAGE_STATUS.json`。

## GitHub

仓库名称为 `daheng-four-camera-recorder`。安装 Git 与 GitHub CLI 后，先运行 `gh auth login`，再双击 `publish_github.cmd`，将创建公有仓库并推送本包。若同名仓库已存在，请先确认其内容再选择更新，不要重复创建。
