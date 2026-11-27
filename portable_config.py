"""Machine-local settings and Galaxy SDK DLL discovery."""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / 'config.json').read_text(encoding='utf-8-sig'))
CAMERAS = CONFIG['cameras']
OUTPUT = Path(os.path.expandvars(CONFIG['output_dir'])).expanduser()
STAGING = Path(os.path.expandvars(CONFIG['staging_dir'])).expanduser()
_dll_handles = []

def setup_sdk():
    configured = os.environ.get('GALAXY_SDK_ROOT') or CONFIG.get('sdk_root')
    candidates = [Path(configured)] if configured else []
    candidates += [Path('E:/GalaxySDK/GalaxySDK')]
    for parent in [Path('C:/Program Files/Daheng Imaging'), Path('C:/Program Files (x86)/Daheng Imaging')]:
        if parent.exists():
            candidates += [parent] + list(parent.glob('*/GalaxySDK')) + list(parent.glob('*'))
    sdk = next((p for p in candidates if (p/'Development/Samples/Python/gxipy').is_dir()), None)
    if sdk is None:
        raise RuntimeError('Galaxy SDK not found. Set sdk_root in config.json to the folder containing Development and APIDll.')
    sys.path.insert(0, str(sdk/'Development/Samples/Python'))
    dirs = [sdk/'APIDll/Win64', sdk/'GenICam/bin/Win64_x64', sdk]
    for folder in dirs:
        if folder.is_dir() and hasattr(os, 'add_dll_directory'):
            _dll_handles.append(os.add_dll_directory(str(folder)))
    os.environ['PATH'] = os.pathsep.join(map(str, dirs)) + os.pathsep + os.environ.get('PATH', '')
    return sdk
