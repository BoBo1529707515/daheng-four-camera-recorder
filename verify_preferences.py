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
first.fps_input.setValue(25);first.exposure_input.setValue(10000)
first.gain_input.setValue(12);first.bitrate_input.setValue(18)
first.manual_brightness_radio.setChecked(True)
first.target_brightness_input.setValue(60)
first.close()
second=window_class()
assert second.duration_input.text()=='123'
assert second.output_input.text()==str(tmp/'我的实验')
assert second.fps_input.value()==25 and second.exposure_input.value()==10000
assert second.gain_input.value()==12 and second.bitrate_input.value()==18
assert second.manual_brightness_radio.isChecked() and second.target_brightness_input.value()==60
second._start_recording()
assert second.recorder_thread.duration==123
assert second.session_dir.parent==tmp/'我的实验'
settings=json.loads((second.session_dir/'recording_settings.json').read_text(encoding='utf8'))
assert (settings['fps'],settings['exposure_us'],settings['manual_gain_db'],settings['bitrate_mbps'])==(25,10000,12,18)
assert settings['brightness_mode']=='manual' and settings['brightness_target']==60
assert not second.output_input.isEnabled() and not second.parameter_group.isEnabled()
second._on_recording_finished(True,'complete')
assert second.output_input.isEnabled() and second.parameter_group.isEnabled()
second.close()
print('PASS restart persistence, selected output, duration, parameter propagation, session metadata and recording lock')
