# 大恒四相机录制

同时录制四台大恒 USB3 相机，分别保存 MP4。支持定时录制、独立曝光与增益，并自动记住上次设置。

## 1 下载并安装

**[下载安装包 DahengRecorderSetup.exe](https://github.com/BoBo1529707515/daheng-four-camera-recorder/releases/latest/download/DahengRecorderSetup.exe)**

双击安装包。已包含大恒驱动、Python 和全部依赖，无需另外下载。首次安装驱动时，按厂家向导确认管理员权限和许可。

适用 Windows 10/11 64 位；本项目使用 MER2-501-79U3M 黑白 USB3 相机。

## 2 设置录像

双击桌面 **大恒四相机录制**，勾选需要的相机：

- 选择录制时长和保存目录。
- 在每台相机对应的一行，分别设置曝光和增益。要使用填写的增益，选择 **手动设置增益**。
- 需要自动校准各路增益时，选择 **自动统一亮度**；保持空场和照明稳定。

时长、目录、四路曝光与手动增益、帧率、码率和亮度模式都会自动保存，下次打开直接恢复。

## 3 开始与保存

点击 **开始录制**；达到指定时长自动结束，也可以点击 **停止录制**。等待显示保存完成后关闭软件。

每次录制生成一个时间戳文件夹，内含各路 MP4 和本次参数记录 `recording_settings.json`。

同一套相机换电脑直接使用。更换相机时，按[详细说明](USAGE_DETAILS.md)更新序列号；相机被其他软件占用时先关闭 GalaxyView。

[详细安装与参数说明](USAGE_DETAILS.md) · [全部版本](https://github.com/BoBo1529707515/daheng-four-camera-recorder/releases)
