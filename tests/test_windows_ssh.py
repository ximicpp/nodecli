"""Regression coverage for Windows SSH routing without a remote login."""

import base64
import json
import os
from pathlib import Path, PureWindowsPath
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

from execution_nodes import ExecutionNodes, _powershell_argv, _WINDOWS_SSH_CONTROL
from node_files import SFTPFiles
from project_context import ProjectContext


class WindowsSSHTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        registry = self.root / "nodes.toml"
        registry.write_text("""
[nodes.local]
transport = "local"
platform = "windows"
shell = "powershell"
cwd = "."

[nodes.windows-node]
transport = "ssh"
platform = "windows"
shell = "powershell"
host = "192.0.2.117"
aliases = ["192.0.2.117"]
cwd = "C:/Users/example"
home = "C:/Users/example"
pending_setup = true
""", encoding="utf-8")
        self.api = ExecutionNodes(registry)

    def test_pending_node_is_addressable_without_claiming_connectivity(self):
        self.assertEqual(self.api._node("192.0.2.117")["name"], "windows-node")
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.api._node("windows")
        result = self.api.probe_nodes(["windows-node"])["nodes"][0]
        self.assertFalse(result["reachable"])
        self.assertIn("SSH setup pending", result["error"]["message"])

    def test_project_maps_windows_paths_and_instruction_ancestors(self):
        (self.root / ".nodes.toml").write_text(
            'node = "windows-node"\n[roots]\nwindows-node = "D:/Work Space"\n'
            '[programs.windows-node]\npython = ".venv/Scripts/python.exe"\n',
            encoding="utf-8",
        )
        context = ProjectContext(self.api, caller=self.root / "src")
        self.assertEqual(context.cwd(), "D:/Work Space/src")
        self.assertEqual(context.path_for("windows-node", r"..\a.txt"), "D:/Work Space/a.txt")
        self.assertEqual(context.cwd(cwd=r"~\Downloads"), "C:/Users/example/Downloads")
        info = context.describe()
        self.assertEqual(info["programs"]["python"], "D:/Work Space/.venv/Scripts/python.exe")
        self.assertEqual([PureWindowsPath(entry["directory"]).as_posix() for entry in info["instruction_candidates"]],
                         ["D:/Work Space", "D:/Work Space/src"])
        for path in ("/home/example", "C:relative", r"\root-relative"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "drive-qualified"):
                context.cwd(cwd=path)

    def test_sftp_uses_slash_prefixed_drive_paths(self):
        sftp = Mock()
        files = SFTPFiles(sftp, windows=True)
        files.open("D:/Work Space/input.txt", "rb")
        files.publish("D:/Work Space/temp.txt", "D:/Work Space/input.txt", overwrite=True)
        sftp.open.assert_called_once_with("/D:/Work Space/input.txt", "rb")
        sftp.posix_rename.assert_called_once_with("/D:/Work Space/temp.txt", "/D:/Work Space/input.txt")

    def test_sftp_staging_uses_short_temp_name_in_target_directory(self):
        long_name = "runner-" + ("a" * 64) + ".py"
        win_temp = SFTPFiles(Mock(), windows=True).temporary("D:\\Work Space\\jobs\\" + long_name)
        self.assertTrue(win_temp.startswith("D:/Work Space/jobs/.execution-"), win_temp)
        self.assertTrue(win_temp.endswith(".tmp"), win_temp)
        self.assertNotIn(long_name, win_temp)

        posix_temp = SFTPFiles(Mock(), windows=False).temporary("/srv/project/jobs/" + long_name)
        self.assertTrue(posix_temp.startswith("/srv/project/jobs/.execution-"), posix_temp)
        self.assertTrue(posix_temp.endswith(".tmp"), posix_temp)
        self.assertNotIn(long_name, posix_temp)

    @unittest.skipUnless(os.name == "nt", "requires Windows PowerShell")
    def test_control_command_preserves_native_argv_streams_and_exit_status(self):
        data = "你好".encode("utf-8")
        arguments = ["", "with space", 'quote"', "ends in \\", "中文"]
        script = (
            'import json,os,sys; print(json.dumps([sys.argv[1:],os.getcwd(),os.environ["NODE_TEST"],'
            'sys.stdin.buffer.read().hex()])); print("stderr", file=sys.stderr); sys.exit(7)'
        )
        request = {
            "executable": sys.executable,
            "arguments": subprocess.list2cmdline(["-c", script, *arguments]),
            "cwd": str(self.root),
            "env": {"NODE_TEST": "环境"},
            "stdin_b64": base64.b64encode(data).decode("ascii"),
        }
        result = subprocess.run(
            subprocess.list2cmdline(_powershell_argv(_WINDOWS_SSH_CONTROL)),
            shell=True, input=json.dumps(request).encode("ascii"), capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(result.stderr.strip(), b"stderr")
        self.assertEqual(json.loads(result.stdout), [arguments, str(self.root), "环境", data.hex()])

    @unittest.skipUnless(os.name == "nt", "requires Windows PowerShell")
    def test_powershell_shell_command_reads_utf8_stdin(self):
        payload = "你好PowerShell\r\n第二行"
        result = self.api.run_command("local", "[Console]::In.ReadToEnd()", cwd=str(self.root), stdin=payload)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["exit_code"], 0, result)
        self.assertEqual(result["stdout"].strip(), payload)
