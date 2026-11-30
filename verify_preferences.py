"""Exercise persisted UI choices and recording request without acquiring cameras."""
import os,runpy,tempfile,json
os.environ['QT_QPA_PLATFORM']='offscreen'
from pathlib import Path
from PyQt5.QtWidgets import QApplication
from PyQt5.QtCore import QSettings,QObject,pyqtSignal
root=Path(__file__).resolve().parent
scope=runpy.run_path(str(root/'4cam_gui_sdkrec.py'),run_name='preferences_check')
base=scope['base'];window_class=scope['SDKMainWindow']
tmp=Path(tempfile.mkdtemp(prefix='DahengPreferences_'))
class TestSettings:
    IniFormat=QSettings.IniFormat
    def __new__(cls,*_):return QSettings(str(tmp/'user_settings.ini'),QSettings.IniFormat)
base.QSettings=TestSettings
window_class._detect_cameras=lambda self:None
class RecorderStub(QObject):
    status_update=pyqtSignal(str,int,float,str)
    recording_finished=pyqtSignal(bool,str)
    def __init__(self,selected,directory,tag,duration):super().__init__();self.duration=duration
    def start(self):pass
    def isRunning(self):return False
base.RecorderThread=RecorderStub
app=QApplication([])
first=window_class()
first.duration_input.setText('123')
first.output_input.setText(str(tmp/'我的实验'))
first.fps_input.setValue(25);first.bitrate_input.setValue(18)
expected={}
for i,sn in enumerate(base.CAM_POSITIONS):
    first.exposure_inputs[sn].setValue(10000+i*1000)
    first.gain_inputs[sn].setValue(10+i)
    expected[sn]=dict(exposure_us=10000+i*1000,gain_db=10+i)
first.manual_brightness_radio.setChecked(True)
first.target_brightness_input.setValue(60)
first.close()
second=window_class()
assert second.duration_input.text()=='123'
assert second.output_input.text()==str(tmp/'我的实验')
assert second.fps_input.value()==25 and second.bitrate_input.value()==18
for sn,values in expected.items():
    assert second.exposure_inputs[sn].value()==values['exposure_us']
    assert second.gain_inputs[sn].value()==values['gain_db']
assert second.manual_brightness_radio.isChecked() and second.target_brightness_input.value()==60
second._start_recording()
assert second.recorder_thread.duration==123
assert second.session_dir.parent==tmp/'我的实验'
settings=json.loads((second.session_dir/'recording_settings.json').read_text(encoding='utf8'))
assert settings['fps']==25 and settings['bitrate_mbps']==18
assert settings['camera_settings']==expected and base.CAMERA_SETTINGS==expected
assert settings['brightness_mode']=='manual' and settings['brightness_target']==60
assert not second.output_input.isEnabled() and not second.parameter_group.isEnabled()
second._on_recording_finished(True,'complete')
assert second.output_input.isEnabled() and second.parameter_group.isEnabled()
second.close()
from types import SimpleNamespace
class Feature:
    def __init__(self,value=None):self.value=value
    def set(self,value):self.value=value
    def get(self):return self.value
    def get_range(self):return dict(min=0,max=1000000)
class Remote:
    def __init__(self):self.features={}
    def get_float_feature(self,name):return self.features.setdefault(name,Feature())
    get_enum_feature=get_float_feature
worker=scope['SDKRecorderThread'](dict(base.CAM_POSITIONS),tmp,'check',1)
worker.brightness_mode='manual'
for sn,values in expected.items():
    remote=Remote()
    cam=SimpleNamespace(DeviceSerialNumber=Feature(sn),get_remote_device_feature_control=lambda:remote,
        DeviceLinkThroughputLimitMode=Feature(),data_stream=[SimpleNamespace(set_acquisition_buffer_number=lambda n:None,StreamBufferHandlingMode=Feature())])
    worker._configure(cam)
    assert remote.features['ExposureTime'].get()==values['exposure_us']
    assert remote.features['Gain'].get()==values['gain_db']
print('PASS SDK configuration routes each camera exposure and manual gain by serial number')
print('PASS restart persistence, selected output, duration, parameter propagation, session metadata and recording lock')
