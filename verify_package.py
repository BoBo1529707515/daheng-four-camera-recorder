"""Non-recording smoke: import every entry, construct SDK window, validate encoder."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import sys
import runpy
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from PyQt5.QtWidgets import QApplication
app=QApplication([])
for name in ['4cam_gui.py','4cam_gui_sdkrec.py','4cam_gui_nvenc.py','4cam_record.py']:
    scope=runpy.run_path(str(ROOT/name),run_name='package_import_check')
    print('PASS import',name)
    if name=='4cam_gui_sdkrec.py':
        window=scope['SDKMainWindow']()
        print('PASS SDK window constructed:',window.windowTitle())
        window.close()
        assert all(hasattr(scope['gxw'],x) for x in ['gx_create_recorder','gx_add_frame','gx_destroy_recorder'])
import av
assert av.codec.Codec('libx264','w').name=='libx264'
print('PASS libx264 and SDK recorder symbols; no camera opened')
