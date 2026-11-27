import sys
import struct
from portable_config import setup_sdk, CAMERAS, OUTPUT, STAGING

def main():
    print('Python:', sys.version, 'bits:', struct.calcsize('P')*8)
    if struct.calcsize('P') != 8:
        raise RuntimeError('64-bit Python is required')
    print('SDK:', setup_sdk())
    import numpy, av
    from PyQt5 import QtCore
    import gxipy as gx
    print('numpy:', numpy.__version__, 'av:', av.__version__, 'Qt:', QtCore.QT_VERSION_STR)
    print('libx264:', av.codec.Codec('libx264', 'w').name)
    for folder in [OUTPUT, STAGING]:
        folder.mkdir(parents=True, exist_ok=True)
        probe=folder/'.daheng_write_check'
        with probe.open('x') as f: f.write('ok')
        probe.unlink()
        print('Writable:', folder)
    manager=gx.DeviceManager()
    count, devices=manager.update_all_device_list()
    print('Connected cameras:', count)
    online={d.get('sn') for d in devices}
    for d in devices: print(d)
    missing=[sn for sn in CAMERAS if sn not in online]
    if missing: raise RuntimeError('Configured cameras not connected: '+', '.join(missing))
    print('Environment and camera enumeration passed. No recording started.')

if __name__=='__main__':main()
