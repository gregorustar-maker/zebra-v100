"""No network, sudo, drivers or privileged filesystem writes."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import runpy
import tarfile
import tempfile
import unittest
from unittest.mock import patch

CLI = Path(__file__).resolve().parents[1]/'bin/zebra-v100'
Z = runpy.run_path(str(CLI))['main'].__globals__


class Update(unittest.TestCase):
    def test_versions(self):
        parse = Z['semver']
        self.assertGreater(parse('v1.10.0'), parse('1.9.9'))
        for bad in ('1.02.3', 'v1.0', '1.0.0-rc', 'v1.0.0/..', 'v1.2.3\n', None):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_checksums(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'z.tar.gz'
            path.write_bytes(b'abc')
            digest = hashlib.sha256(b'abc').hexdigest().encode()
            row = digest + b'  z.tar.gz\n'
            Z['verify_archive'](path, row)
            for bad in (row+row, row.upper(), row[:-4], b'', b'0'*64 + row[64:]):
                with self.assertRaises(ValueError):
                    Z['verify_archive'](path, bad)

    def invoke(self, *args, version='1.3.0', corrupt=False, extra=None, uid=0):
        raw = io.BytesIO()
        base = 'zebra-v100-' + version
        with tarfile.open(fileobj=raw, mode='w:gz') as tar:
            body = b'#!/bin/bash\nexit 0\n'
            info = tarfile.TarInfo(base+'/packaging/install.sh')
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
            alias = tarfile.TarInfo(base+'/install.sh')
            alias.type, alias.linkname = tarfile.SYMTYPE, 'packaging/install.sh'
            tar.addfile(alias)
            if extra:
                tar.addfile(extra)
        ball = raw.getvalue()
        digest = hashlib.sha256(ball).hexdigest()
        name = base+'-linux-x86_64.tar.gz'
        self.requests, self.calls = [], []

        def urlopen(url, timeout):
            self.requests.append((url, timeout))
            if url.endswith('/releases/latest'):
                data = json.dumps({'tag_name':'v'+version}).encode()
            elif url.endswith('/SHA256SUMS'):
                data = f'{digest}  {name}\n'.encode()
            else:
                self.assertTrue(url.endswith('/download/v'+version+'/'+name))
                data = ball + (b'!' if corrupt else b'')
            class Response(io.BytesIO):
                def geturl(self):
                    return url
            return Response(data)

        def install(command, cwd, check, env):
            self.assertTrue(check)
            self.assertEqual((cwd/'install.sh').read_bytes(), body)
            self.assertEqual(cwd.parent.stat().st_mode & 0o777, 0o700)
            self.calls.append((command, cwd))

        out = io.StringIO()
        with patch('urllib.request.urlopen', urlopen), patch('os.geteuid', return_value=uid), \
                patch('subprocess.run', install), contextlib.redirect_stdout(out):
            Z['main'](['update', *args])
        return out.getvalue()

    def test_check(self):
        self.assertIn('update available: v1.3.0 https://github.com/', self.invoke('--check', uid=123))
        self.assertEqual(self.requests, [('https://api.github.com/repos/gregorustar-maker/zebra-v100/releases/latest', 5)])
        self.assertIn('up to date', self.invoke('--check', '--force', version='1.2.0', uid=123))
        self.assertFalse(self.calls)
        with self.assertRaises(ValueError):
            self.invoke(uid=123)
        with self.assertRaises(ValueError):
            self.invoke('--repo', 'evil/../name')

    def test_upgrade(self):
        self.invoke('--yes', '--repo', 'test/project')
        self.assertTrue(all('/test/project/' in url for url, _ in self.requests))
        (args, cwd), = self.calls
        self.assertEqual(args[1:], ['./install.sh', '--upgrade', '--yes'])
        self.assertFalse(cwd.parent.exists())
        self.invoke(version='1.2.0')
        self.assertFalse(self.calls)
        self.invoke('--force', version='1.2.0')
        self.assertEqual(self.calls[0][0][1:], ['./install.sh', '--upgrade'])

    def test_corruption_and_traversal(self):
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.invoke(corrupt=True)
        self.assertFalse(self.calls)
        for name in ('/absolute', 'other/file', 'zebra-v100-1.3.0/../out', 'zebra-v100-1.3.0/install.sh'):
            with self.assertRaises(ValueError):
                self.invoke(extra=tarfile.TarInfo(name))
            self.assertFalse(self.calls)
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE):
            link = tarfile.TarInfo('zebra-v100-1.3.0/link')
            link.type, link.linkname = kind, '/etc'
            with self.assertRaises(ValueError):
                self.invoke(extra=link)
            self.assertFalse(self.calls)

    def test_managed_busy_and_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = root/'nvidia_rs'
            (mod/'parameters').mkdir(parents=True)
            (mod/'holders').mkdir()
            (mod/'parameters/v100_zebra_auto_fastcheck').touch()
            (mod/'parameters/pci_target').write_text('gpu')
            (root/'nvidia-rs-uvm').touch()
            state = root/'state.json'
            with patch.dict(Z, MODULES=root, DEV=root, STATE=state, discover=lambda: ([root/'gpu'], 'hybrid'),
                            minors=lambda _: None, check_links=lambda _: None), patch.object(Path, 'is_char_device', return_value=True):
                with self.assertRaises(ValueError):
                    Z['upgrade_state']()
                state.write_text(json.dumps(dict(drivers={'gpu':''}, loading=True, ready=True, mode='hybrid')))
                with patch('shutil.which', return_value='/bin/fuser'), patch('time.sleep'), patch('subprocess.run') as run:
                    run.return_value.stderr = b''
                    run.return_value.returncode = 0
                    self.assertEqual(Z['upgrade_state'](), 'defer')
                    self.assertEqual(run.call_args.args[0][:2], ['fuser', '-s'])
                    run.return_value.returncode = 1
                    self.assertEqual(Z['upgrade_state'](), 'idle')
                    run.return_value.stderr = b'error'
                    self.assertEqual(Z['upgrade_state'](), 'defer')
