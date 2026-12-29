"""Exercise the installer up to consent; never run the privileged half."""
from pathlib import Path
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class Installer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.script = self.root / 'install.sh'
        self.src = (ROOT / 'packaging/install.sh').read_text().split('[[ $(uname -sm)')[0]
        self.src = self.src.replace('/etc/os-release', 'os-release').replace('/sys/', 'sys/')
        self.src = self.src.replace('if has python3; then', 'if false; then')
        self.src = self.src.replace('shopt -s nullglob', '''shopt -s nullglob
systemctl() { return 1; }
modinfo() { return 1; }
modprobe() { return 1; }
dpkg-query() { printf 'ii nvidia-driver-535 535.54.01-1\\n'; }
curl() { touch NETWORK; exit 99; }
apt-get() { touch MUTATION; exit 99; }
''')
        self.file('os-release', 'ID=ubuntu')
        self.gpu('0', '0x1db4')

    def file(self, name, value):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(value + '\n')

    def gpu(self, addr, device):
        for name, value in [('class','0x030200'), ('vendor','0x10de'), ('device',device)]:
            self.file('sys/bus/pci/devices/' + addr + '/' + name, value)

    def check(self, code, *args):
        self.script.write_text(self.src + '\nexit 88\n')
        before = set(self.root.rglob('*'))
        p = sp.run(['bash', str(self.script), *args], stdin=sp.DEVNULL, text=True,
                   stdout=sp.PIPE, stderr=sp.STDOUT)
        self.assertEqual(p.returncode, code, p.stdout)
        self.assertEqual(before, set(self.root.rglob('*')))
        return p.stdout

    def test_bad_option(self):
        self.assertIn('usage:', self.check(2, '--dry-run', '--bad'))

    def test_no_tty(self):
        self.assertIn('--yes', self.check(1))

    def test_dedicated(self):
        plan = self.check(0, '-y', '--dry-run')
        for token in ('DRY RUN', 'mode=dedicated', 'nvidia-driver-535', '--no-kernel-modules'):
            self.assertIn(token, plan)

    def test_offline(self):
        plan = self.check(0, '--allow-gui-restart', '--dry-run', '--offline', '--yes')
        self.assertIn('OFFLINE BLOCKED', plan)
        self.assertNotIn('https://', plan)
        self.assertIn('OFFLINE BLOCKED', self.check(1, '--offline', '-y'))

    def test_hybrid_gui(self):
        self.gpu('1', '0x2684')
        self.file('sys/class/drm/card1-HDMI-A-1/status', 'connected')
        plan = self.check(0, '--dry-run')
        for token in ('mode=hybrid', 'WARNING', '--dkms'):
            self.assertIn(token, plan)
        self.assertIn('--allow-gui-restart', self.check(1, '-y'))
        self.check(88, '--allow-gui-restart', '--yes')

    def test_display_manager(self):
        self.gpu('1', '0x2684')
        self.src = self.src.replace('systemctl() { return 1;', 'systemctl() { return 0;')
        self.assertIn('--allow-gui-restart', self.check(1, '--yes'))

    def test_distributions(self):
        for distro, pm in [('debian','apt-get'), ('proxmox','apt-get'), ('fedora','dnf'),
                           ('rhel','dnf'), ('rocky','dnf'), ('almalinux','dnf'), ('arch','pacman')]:
            self.file('os-release', 'ID=' + distro)
            self.assertIn('(' + pm + ')', self.check(0, '--dry-run'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
