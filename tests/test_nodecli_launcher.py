"""The installed launcher must enter native mode and preserve argv on every OS."""

import builtins
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import venv

import install_nodecli
from node_files import LocalFiles, atomic_write


ROOT = Path(__file__).resolve().parents[1]


class LauncherInstallerTests(unittest.TestCase):
    def test_installed_launcher_uses_native_entry_point(self):
        with TemporaryDirectory(prefix='nodecli launcher ') as directory:
            fixture = Path(directory).resolve()
            tool = fixture / "tool with spaces and '报价'"
            tool.mkdir()
            for filename in ('install_nodecli.py', 'node_files.py', 'job_runtime.py'):
                shutil.copy2(ROOT / filename, tool / filename)
            venv.create(tool / '.venv', symlinks=os.name != 'nt')
            (tool / 'node_tool.py').write_text(
                'import json, sys\n'
                'def entrypoint(native=False):\n'
                '    print(json.dumps([native, sys.argv[1:]]))\n'
                '    return 7\n',
                encoding='utf-8',
            )

            destination = fixture / 'bin with spaces'
            install = subprocess.run(
                [sys.executable, str(tool / 'install_nodecli.py'), '--bin-dir', str(destination)],
                cwd=fixture, capture_output=True, encoding='utf-8', timeout=30,
            )
            self.assertEqual(install.returncode, 0, install.stderr)
            launcher = Path(json.loads(install.stdout)['launcher'])
            name = 'nodecli.exe' if os.name == 'nt' else 'nodecli'
            self.assertEqual(launcher, destination / name)

            argv = ['--node', 'linux', 'git', 'status', '中文 "quote" & | %PATH%']
            result = subprocess.run(
                [str(launcher), *argv], cwd=fixture, capture_output=True, encoding='utf-8', timeout=15,
            )
            self.assertEqual(result.returncode, 7, result.stderr)
            self.assertEqual(json.loads(result.stdout), [True, argv])

    @unittest.skipUnless(os.name == 'nt', 'exercises the Windows path-length boundary')
    def test_staging_does_not_extend_a_valid_long_path(self):
        with TemporaryDirectory() as directory:
            parent = Path(directory).resolve()
            if len(str(parent)) >= 211:
                self.skipTest('temporary directory is too deep for the test fixture')
            destination = parent / ('x' * (239 - len(str(parent))))
            atomic_write(LocalFiles(), str(destination), [b'check'])
            self.assertEqual(destination.read_bytes(), b'check')

    def test_windows_launcher_reports_actionable_error_without_script_maker(self):
        real_import = builtins.__import__

        def missing_script_maker(name, *args, **kwargs):
            if name in ('distlib.scripts', 'pip._vendor.distlib.scripts'):
                raise ModuleNotFoundError(name)
            return real_import(name, *args, **kwargs)

        with patch('builtins.__import__', side_effect=missing_script_maker):
            with self.assertRaisesRegex(RuntimeError, r'python -m venv \.venv.*distlib'):
                install_nodecli.launcher_payload(Path('python.exe'), Path('.'), windows=True)
