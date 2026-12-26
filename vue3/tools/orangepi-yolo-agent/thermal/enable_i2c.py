"""Enable only I2C2_M0 on the verified Orange Pi 5 Max vendor image.
Run with sudo; backup stays under the Agent folder. Does not reboot.
"""
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

if os.geteuid() != 0:
    raise SystemExit('Run with sudo')
if '5 Max' not in Path('/proc/device-tree/model').read_text():
    raise SystemExit('Expected Orange Pi 5 Max')
boot = Path('/boot/orangepiEnv.txt')
text = boot.read_text()
if 'fdtfile=rockchip/rk3588-orangepi-5-max.dtb' not in text:
    raise SystemExit('Unsupported boot configuration')
if not Path('/boot/dtb/rockchip/overlay/rk3588-i2c2-m0.dtbo').is_file():
    raise SystemExit('I2C2_M0 overlay missing')
lines = text.splitlines()
indices = [i for i, line in enumerate(lines) if line.startswith('overlays=')]
if len(indices) > 1:
    raise SystemExit('Ambiguous overlay definitions')
overlays = lines[indices[0]].split('=', 1)[1].split() if indices else []
if 'i2c2-m4' in overlays:
    raise SystemExit('I2C2_M4 already enabled; resolve conflicting pin assignment first')
if 'i2c2-m0' not in overlays:
    backup = Path(__file__).resolve().parent / 'backups'
    backup.mkdir(exist_ok=True)
    destination = backup / ('orangepiEnv-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.txt')
    shutil.copy2(str(boot), str(destination))
    overlays.append('i2c2-m0')
    if indices:
        lines[indices[0]] = 'overlays=' + ' '.join(overlays)
    else:
        lines.append('overlays=' + ' '.join(overlays))
    staging = boot.with_name('orangepiEnv.txt.thermal.tmp')
    shutil.copy2(str(boot), str(staging))
    staging.write_text('\n'.join(lines) + '\n')
    staging.replace(boot)
    print('Boot configuration backup:', destination)
subprocess.run(['usermod', '-aG', 'i2c', 'orangepi'], check=True)
print('Enabled i2c2-m0 and granted orangepi the i2c group. Reboot required.')
