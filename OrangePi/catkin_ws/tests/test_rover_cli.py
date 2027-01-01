"""Exercise the desktop shortcut without starting ROS, systemd or a serial device."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


WS = Path(__file__).resolve().parents[1]
BASH = 'D:/Git/bin/bash.exe' if os.name == 'nt' else shutil.which('bash')


class RoverCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'tools').mkdir()
        (self.root / 'Desktop').mkdir()
        self.profile = self.root / 'Desktop/my.rviz'
        self.profile.write_text('test')
        shutil.copy(WS / 'tools/rover.sh', self.root / 'tools')

    def cli(self, *args, display=':0', state='loaded'):
        stub = r'''
export HOME="$PWD" MAP_FILE=wrong.yaml EDGE_MODE=manual START_RVIZ=0
systemctl() { echo "$STATE"; }
exec() {
    echo "$*"
    if [[ $1 == systemd-run ]]; then
        [[ "$PWD" == "$HOME" && "$RVIZ_CONFIG" == "$HOME/Desktop/my.rviz" ]] || exit 99
        echo "$MAP_FILE $EDGE_MODE $START_RVIZ"
    fi
    exit 0
}
source ./tools/rover.sh
'''
        return subprocess.run([BASH, '--noprofile', '--norc', '-c', stub, 'test', *args],
                              cwd=self.root, env=dict(os.environ, STATE=state, DISPLAY=display,
                                                      BASH_ENV='', ENV=''),
                              capture_output=True, timeout=5)

    def test_defaults(self):
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b'--unit=cleanscout-rover.scope', result.stdout)
        self.assertIn(b'bash ./run_rover.sh nav --drive', result.stdout)
        self.assertIn(b'407-5.22-2120.yaml lan_auto 1', result.stdout)
        self.assertIn(b'407-5.22-2120.yaml off 1', self.cli('--no-edge').stdout)
        self.assertEqual(self.cli('--no-edge', '--readonly').returncode, 2)

    def test_refuses_bad_inputs(self):
        for args in [('other',), ('stop', 'extra')]:
            self.assertEqual(self.cli(*args).returncode, 2)
        self.assertNotEqual(self.cli(display='').returncode, 0)
        self.profile.unlink()
        self.assertNotEqual(self.cli().returncode, 0)

    def test_roundtrip_uses_existing_session(self):
        (self.root / 'use_cleanscout_local.sh').touch()
        result = self.cli('roundtrip', display='')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), b'python3 -u src/csrpi_base_bridge/scripts/roundtrip.py')
        self.assertEqual(self.cli('roundtrip', 'repeat').returncode, 2)

    def test_lan_is_explicit(self):
        result = self.cli('lan')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b'407-5.22-2120.yaml lan_readonly 1', result.stdout)
        self.assertEqual(self.cli('--readonly').stdout, result.stdout)
        self.assertEqual(self.cli('lan', 'manual').returncode, 2)

    def test_stop_uses_only_named_scope(self):
        self.profile.unlink()
        self.assertEqual(self.cli('stop', display='').stdout.strip(),
                         b'systemctl --user stop cleanscout-rover.scope')
        result = self.cli('stop', state='not-found')
        self.assertEqual(result.returncode, 0)
        self.assertNotIn(b'systemctl', result.stdout)
