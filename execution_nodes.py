"""Shared local-process / SSH execution and file operations for CLI and MCP."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
import base64
from concurrent.futures import ThreadPoolExecutor
import datetime
import hashlib
import json
import ntpath
import os
from pathlib import Path
import posixpath
import re
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import uuid

import paramiko
from node_files import LocalFiles, SFTPFiles, atomic_write, file_digest, optional_stat

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "nodes.local.toml"
OUTPUT_LIMIT = 65536


def _secret_path(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("Invalid credential name")
    return ROOT / ".node-state" / (name + ".dpapi")


def save_secret(name, value):
    """Save only Windows DPAPI ciphertext, scoped to the current OS user."""
    if os.name != "nt":
        raise RuntimeError("On non-Windows hosts use the configured secret_env instead")
    if not value:
        raise ValueError("The secret environment variable is empty")
    import win32crypt

    encrypted = win32crypt.CryptProtectData(value.encode("utf-8"), "ExecutionNodes", None, None, None, 1)
    path = _secret_path(name)
    path.parent.mkdir(exist_ok=True)
    temporary = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_bytes(encrypted)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _load_secret(node):
    env_name = node.get("secret_env")
    if env_name and env_name in os.environ:
        return os.environ[env_name]
    name = node.get("secret_name")
    if name and os.name == "nt" and _secret_path(name).is_file():
        import win32crypt

        return win32crypt.CryptUnprotectData(_secret_path(name).read_bytes(), None, None, None, 1)[1].decode("utf-8")
    return None


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _powershell_argv(script, executable="powershell.exe"):
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return [executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]


# Keep the SSH shell command short and independent of the Windows OpenSSH
# DefaultShell. The native command line and stdin travel over the channel.
_WINDOWS_SSH_CONTROL = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
$info = New-Object System.Diagnostics.ProcessStartInfo
$info.UseShellExecute = $false
$info.FileName = $request.executable
$info.Arguments = $request.arguments
$info.WorkingDirectory = $request.cwd
$info.RedirectStandardInput = $true
foreach ($item in $request.env.PSObject.Properties) {
    $info.EnvironmentVariables[$item.Name] = [string]$item.Value
}
$process = [System.Diagnostics.Process]::Start($info)
try {
    $payload = [Convert]::FromBase64String($request.stdin_b64)
    try {
        $process.StandardInput.BaseStream.Write($payload, 0, $payload.Length)
    } catch [System.IO.IOException] {
        # A program may exit without reading stdin.
    } finally {
        $process.StandardInput.BaseStream.Close()
    }
    $process.WaitForExit()
    exit $process.ExitCode
} finally {
    $process.Dispose()
}
"""


def windows_absolute(path):
    drive, rest = ntpath.splitdrive(path)
    if drive and re.fullmatch(r'[A-Za-z]:', drive) and rest.startswith(('/', '\\')):
        return True
    if drive or path.startswith(('/', '\\')):
        raise ValueError('Use a drive-qualified Windows path on the Windows SSH node')
    return False


def _read_utf8_page(stream, offset, max_bytes):
    stream.seek(offset)
    # UTF-8 uses at most four bytes per character. Finish the last
    # character and keep one lookahead byte for has_more, even for
    # max_bytes=1. Offsets always count the bytes actually returned.
    data = stream.read(max_bytes + 4)
    end = min(max_bytes, len(data))
    while end < min(max_bytes + 3, len(data)) and (data[end] & 0xC0) == 0x80:
        end += 1
    chunk = data[:end]
    return chunk.decode("utf-8", errors="replace"), len(chunk), offset + len(chunk), len(data) > end


def _shell_command(node, command, cwd, env):
    for name in env:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError("Invalid environment variable name")
    shell = node["shell"]
    if shell == "powershell":
        lines = [
            "$ErrorActionPreference = 'Stop'",
            "$ProgressPreference = 'SilentlyContinue'",
            "[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)",
            "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)",
            "$OutputEncoding = [Console]::OutputEncoding",
            "Set-Location -LiteralPath " + _ps_quote(cwd),
        ]
        lines.extend("$env:" + name + " = " + _ps_quote(value) for name, value in env.items())
        lines.extend([command, "if ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE }"])
        return _powershell_argv("\n".join(lines), node.get("shell_executable", "powershell.exe"))
    if shell == "posix":
        lines = ["cd " + shlex.quote(cwd) + " || exit $?"]
        lines.extend("export " + name + "=" + shlex.quote(value) for name, value in env.items())
        lines.append(command)
        return [node.get("shell_executable", "/bin/sh"), "-c", "\n".join(lines)]
    raise ValueError("Unsupported shell: " + shell)


class ExecutionNodes:
    def __init__(self, config=CONFIG):
        self.config = Path(config).resolve()
        self._homes = {}
        self._registry_cache = None
        self._connections = threading.local()

    def _alias_index(self, registry):
        index, aliases = {}, {}
        def add(value, name):
            if value == '远端':
                raise ValueError('The contextual label 远端 is not a node ID; use linux/mac or a canonical node name')
            key = value.casefold()
            if key in index and index[key] != name:
                raise ValueError('Conflicting node alias: ' + value)
            index[key] = name
            aliases.setdefault(name, []).append(value)
        nodes = registry['nodes']
        for name in nodes:
            add(name, name)
        for name, node in nodes.items():
            for alias in node.get('aliases', []): add(alias, name)
        platform_aliases = {'windows': ['windows', 'win'], 'linux': ['linux'],
                            'macos': ['macos', 'mac', 'mac mini']}
        for name, node in nodes.items():
            platform = node.get('platform')
            if sum(n.get('platform') == platform for n in nodes.values()) == 1:
                for alias in platform_aliases.get(platform, []): add(alias, name)
        return index, aliases

    def _registry(self):
        if self._registry_cache is None:
            # Windows PowerShell 5.1 Set-Content -Encoding UTF8 writes a BOM.
            self._registry_cache = tomllib.loads(self.config.read_text(encoding="utf-8-sig"))
        return self._registry_cache

    def _node(self, name):
        registry = self._registry()
        name = registry.get('default_node', 'local') if name is None else name
        nodes = registry["nodes"]
        index, _ = self._alias_index(registry)
        if not isinstance(name, str) or name.casefold() not in index:
            raise ValueError('Unknown or ambiguous execution node: ' + str(name))
        name = index[name.casefold()]
        node = dict(nodes[name], name=name)
        if node["transport"] not in ("local", "ssh"):
            raise ValueError("Unsupported transport")
        return node

    def list_nodes(self):
        registry = self._registry()
        _, aliases = self._alias_index(registry)
        result = []
        for name in registry["nodes"]:
            node = self._node(name)
            result.append({
                key: node[key] for key in (
                    "name", "transport", "platform", "shell", "cwd", "description",
                    "aliases", "tags", "host", "port", "username", "jump_node",
                    "architecture", "cpu_count", "memory_bytes", "home", "programs",
                    "pending_setup",
                ) if key in node
            })
            result[-1]['aliases'] = sorted(set(aliases[name]) - {name})
        return {"default_node": registry.get("default_node", "local"), "nodes": result, "availability": "configured; run a command to check connectivity"}

    def _local_path(self, node, path):
        if os.name == 'nt' and str(path).startswith('/') and not str(path).startswith('//'):
            raise ValueError('POSIX absolute path on Windows: choose the correct node or use a drive-qualified path')
        base = Path(node["cwd"]).expanduser()
        if not base.is_absolute():
            base = self.config.parent / base
        value = Path(path).expanduser()
        return os.path.abspath(value if value.is_absolute() else base / value)

    def _home(self, node):
        if node.get('home'): return node['home']
        if node['transport'] == 'local': return str(Path.home())
        if node['name'] not in self._homes:
            with self._ssh(node) as client, client.open_sftp() as sftp:
                home = sftp.normalize('.')
                if node['platform'] == 'windows' and re.match(r'^/[A-Za-z]:/', home):
                    home = home[1:]
                self._homes[node['name']] = home
        return self._homes[node['name']]

    def _path(self, node, path):
        if node["transport"] == "local":
            return self._local_path(node, path)
        if node["platform"] == "windows":
            if path == '~' or path.startswith(('~/', '~\\')):
                path = self._home(node) + path[1:]
            elif path.startswith('~'):
                raise ValueError('Only ~ and ~/ home paths are supported')
            if not windows_absolute(path):
                base = node.get('cwd', '~')
                if base == '~' or base.startswith(('~/', '~\\')):
                    base = self._home(node) + base[1:]
                if not windows_absolute(base):
                    raise ValueError('Windows SSH cwd must be an absolute drive path or ~/ path')
                path = ntpath.join(base, path)
            return ntpath.normpath(path).replace('\\', '/')
        if node["platform"] not in ("linux", "macos"):
            raise ValueError("SSH file operations currently support Linux and macOS POSIX paths")
        if re.match(r'^[A-Za-z]:', path) or path.startswith('\\'):
            raise ValueError('Windows path on a POSIX node; select the correct execution node')
        if path == '~' or path.startswith('~/'):
            path = self._home(node) + path[1:]
        elif path.startswith('~'):
            raise ValueError('Only ~ and ~/ home paths are supported')
        return posixpath.normpath(posixpath.join(node["cwd"], path))

    @contextmanager
    def session(self):
        """Reuse authenticated connections only within this invocation/thread."""
        if getattr(self._connections, 'cache', None) is not None:
            yield
            return
        with ExitStack() as stack:
            self._connections.cache = {}
            self._connections.stack = stack
            try:
                yield
            finally:
                self._connections.cache = None
                self._connections.stack = None

    @contextmanager
    def _ssh(self, node, trail=()):
        node_id = node.get('name') or node['host']
        if node_id in trail:
            raise ValueError("SSH jump-node cycle: " + " -> ".join((*trail, node_id)))
        cache = getattr(self._connections, 'cache', None)
        if cache is None:
            with self._ssh_connect(node, trail) as client:
                yield client
        else:
            if node_id not in cache:
                cache[node_id] = self._connections.stack.enter_context(self._ssh_connect(node, trail))
            yield cache[node_id]

    @contextmanager
    def _ssh_connect(self, node, trail=()):
        node_id = node.get('name') or node['host']
        if node.get('pending_setup'):
            raise OSError(f"{node_id}: SSH setup pending for {node['host']}:{node.get('port', 22)}")
        secret = _load_secret(node)
        identity = Path(node["identity_file"]).expanduser()
        if not identity.is_absolute():
            identity = self.config.parent / identity
        # This Paramiko version accepts password bytes in PKey.from_path.
        key = paramiko.PKey.from_path(identity, password=secret.encode("utf-8") if secret else None)
        client = paramiko.SSHClient()
        user_hosts = Path.home() / ".ssh" / "known_hosts"
        if user_hosts.is_file():
            client.load_system_host_keys(str(user_hosts))
        hosts = Path(node["known_hosts"]).expanduser()
        if not hosts.is_absolute():
            hosts = self.config.parent / hosts
        client.load_host_keys(str(hosts))
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        with ExitStack() as stack:
            sock = None
            if node.get("jump_node"):
                gateway = stack.enter_context(self._ssh(self._node(node["jump_node"]), (*trail, node_id)))
                proxy_command = node.get("proxy_command")
                if not isinstance(proxy_command, list) or not proxy_command or not all(isinstance(part, str) for part in proxy_command):
                    raise ValueError("A jump-node connection requires a proxy_command argument list")
                sock = gateway.get_transport().open_session(timeout=10)
                stack.callback(sock.close)
                sock.settimeout(15)
                sock.exec_command(shlex.join(proxy_command))
            try:
                client.connect(node["host"], port=node.get("port", 22), username=node["username"], pkey=key,
                               allow_agent=False, look_for_keys=False, timeout=10, banner_timeout=10,
                               auth_timeout=10, channel_timeout=10, sock=sock)
                client.get_transport().set_keepalive(15)
                yield client
            finally:
                client.close()

    def _execute_argv(self, target, argv, cwd, env=None, stdin='', timeout_s=60):
        """Short control RPC. Never infer a new node or resubmit after dispatch."""
        if not 0 < timeout_s <= 120:
            raise ValueError("timeout_s must be greater than zero and at most 120")
        input_bytes = stdin.encode("utf-8")
        if len(input_bytes) > OUTPUT_LIMIT:
            raise ValueError("stdin is limited to 64 KiB; transfer larger data as a file")
        directory = cwd
        started = time.monotonic()
        result = {"node": target["name"], "transport": target["transport"], "shell": target["shell"], "cwd": directory,
                  "status": "completed", "exit_code": None, "timed_out": False, "truncated": False,
                  "phase": "not_started", "retryable": False}
        if target["transport"] == "local":
            # Spool output to disk so a verbose command cannot exhaust server memory.
            streams = [b"", b""]
            try:
                with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
                    process = subprocess.Popen(argv, cwd=directory, stdin=subprocess.PIPE, stdout=out, stderr=err,
                        env=dict(os.environ, **(env or {})), start_new_session=os.name != "nt",
                        creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) if os.name == "nt" else 0)
                    result['phase'] = 'dispatched'
                    try:
                        process.communicate(input=input_bytes, timeout=timeout_s)
                    except subprocess.TimeoutExpired:
                        result.update(status="timed_out", timed_out=True)
                        if os.name == "nt":
                            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
                        else:
                            os.killpg(process.pid, signal.SIGKILL)
                        process.communicate(timeout=5)
                    result["exit_code"] = process.returncode
                    streams = []
                    for source in (out, err):
                        source.seek(0)
                        data = source.read(OUTPUT_LIMIT + 1)
                        result["truncated"] |= len(data) > OUTPUT_LIMIT
                        streams.append(data[:OUTPUT_LIMIT])
            except OSError as exc:
                result.update(status="unknown" if result["phase"] == "dispatched" else "failed",
                              error_type=type(exc).__name__, message=str(exc), retryable=False)
        else:
            streams = [bytearray(), bytearray()]
            channel = None
            result['phase'] = 'connecting'
            try:
                with self._ssh(target) as client:
                    channel = client.get_transport().open_session(timeout=10)
                    channel.settimeout(timeout_s)
                    # An exec acknowledgement can itself be lost after the command starts.
                    result['phase'] = 'dispatching'
                    if target['platform'] == 'windows':
                        request = {'executable': argv[0], 'arguments': subprocess.list2cmdline(argv[1:]),
                                   'cwd': directory, 'env': dict(env or {}),
                                   'stdin_b64': base64.b64encode(input_bytes).decode('ascii')}
                        input_bytes = json.dumps(request, ensure_ascii=True).encode('ascii')
                        channel.exec_command(subprocess.list2cmdline(_powershell_argv(_WINDOWS_SSH_CONTROL)))
                    else:
                        wrapped = _shell_command(target, shlex.join(argv), directory, env or {})
                        channel.exec_command(shlex.join(wrapped))
                    result['phase'] = 'dispatched'
                    if input_bytes:
                        channel.sendall(input_bytes)
                    channel.shutdown_write()
                    deadline = time.monotonic() + timeout_s
                    while True:
                        progressed = False
                        for index, ready, receive in ((0, channel.recv_ready, channel.recv), (1, channel.recv_stderr_ready, channel.recv_stderr)):
                            if ready():
                                chunk = receive(65536)
                                room = OUTPUT_LIMIT - len(streams[index])
                                streams[index].extend(chunk[:room])
                                result["truncated"] |= len(chunk) > room
                                progressed = True
                        if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                            code = channel.recv_exit_status()
                            if code < 0:
                                result.update(status="unknown", message="SSH closed without an exit status; do not blindly resubmit")
                            else:
                                result["exit_code"] = code
                            break
                        if time.monotonic() >= deadline:
                            result.update(status="unknown", timed_out=True, message="SSH response deadline exceeded; remote process may still be running")
                            break
                        if not progressed:
                            time.sleep(0.01)
            except (OSError, EOFError, paramiko.SSHException) as exc:
                dispatched = result['phase'] in ('dispatching', 'dispatched')
                result.update(status='unknown' if dispatched else 'failed', error_type=type(exc).__name__,
                              message=str(exc), retryable=False)
            finally:
                if channel is not None: channel.close()
        result.update(stdout=streams[0].decode("utf-8", errors="replace"), stderr=streams[1].decode("utf-8", errors="replace"),
                      elapsed_s=round(time.monotonic() - started, 3))
        return result

    @contextmanager
    def _filesystem(self, node):
        if node["transport"] == "local":
            yield LocalFiles()
        else:
            with self._ssh(node) as client, client.open_sftp() as sftp:
                sftp.get_channel().settimeout(15)
                windows = node['platform'] == 'windows'
                version = re.search(r'OpenSSH_for_Windows_(\d+)\.(\d+)',
                                    client.get_transport().remote_version) if windows else None
                # Win32-OpenSSH fixed its non-atomic replacement in 8.6.
                atomic_overwrite = version is None or tuple(map(int, version.groups())) >= (8, 6)
                yield SFTPFiles(sftp, windows=windows, atomic_overwrite=atomic_overwrite)

    @contextmanager
    def _file(self, node, path, mode):
        with self._filesystem(node) as files, files.open(path, mode) as handle:
            yield handle

    def read_file(self, node, path, offset=0, max_bytes=16384):
        if offset < 0 or not 0 < max_bytes <= OUTPUT_LIMIT:
            raise ValueError("offset must be nonnegative; max_bytes must be 1..65536")
        target = self._node(node)
        actual = self._path(target, path)
        with self._file(target, actual, "rb") as source:
            content, bytes_read, next_offset, has_more = _read_utf8_page(source, offset, max_bytes)
        return {"node": target["name"], "path": actual, "content": content,
                "bytes_read": bytes_read, "next_offset": next_offset, "has_more": has_more}

    def _read_instructions(self, node, candidates):
        """Read explicit project scopes in order, preferring a nonempty override."""
        target = self._node(node)
        remaining, sources = 32768, []
        with self._filesystem(target) as files:
            if candidates and not stat.S_ISDIR(files.stat(candidates[-1]['directory']).st_mode):
                raise NotADirectoryError(candidates[-1]['directory'])
            for scope in candidates:
                for path in scope['files']:
                    try:
                        with files.open(path, 'rb') as incoming:
                            payload = incoming.read(remaining + 1)
                    except OSError as exc:
                        if exc.errno == 2:
                            continue
                        raise
                    if len(payload) > remaining:
                        raise ValueError('Project instructions exceed 32 KiB; read the files explicitly before changing the project')
                    content = payload.decode('utf-8-sig')
                    if not content.strip():
                        continue
                    sources.append({'node':target['name'], 'path':path, 'content':content})
                    remaining -= len(payload)
                    break
        return sources

    def write_file(self, node, path, content, overwrite=False):
        payload = content.encode("utf-8")
        if len(payload) > 1024 * 1024:
            raise ValueError("Text writes are limited to 1 MiB; transfer larger files")
        target = self._node(node)
        actual = self._path(target, path)
        with self._filesystem(target) as files:
            result = atomic_write(files, actual, [payload], overwrite)
        return {'node': target['name'], 'path': actual, **result}

    def transfer_file(self, source_node, source_path, destination_node, destination_path, overwrite=False, expected_sha256=None):
        source, destination = self._node(source_node), self._node(destination_node)
        src, dst = self._path(source, source_path), self._path(destination, destination_path)
        same_endpoint = source['transport'] == destination['transport'] == 'local' or (
            source['transport'] == destination['transport'] == 'ssh' and
            source.get('port', 22) == destination.get('port', 22) and
            all(source.get(k) == destination.get(k) for k in ('host', 'username', 'jump_node', 'proxy_command')))
        if same_endpoint:
            if source['transport'] == 'local':
                same = os.path.exists(dst) and os.path.samefile(src, dst)
            else:
                python = self._python(source)
                test = self._execute_argv(source, [python, '-c',
                    'import os,sys,json;print(json.dumps(os.path.exists(sys.argv[2]) and os.path.samefile(sys.argv[1],sys.argv[2])))',
                    src, dst], self._path(source, '.'), timeout_s=10)
                if test['status'] != 'completed' or test['exit_code'] != 0:
                    raise IOError('Could not verify remote file identity; transfer was not started')
                same = json.loads(test['stdout'])
            if same: raise ValueError('Source and destination refer to the same file')
        with self._filesystem(source) as incoming_fs, self._filesystem(destination) as outgoing_fs:
            with incoming_fs.open(src, 'rb') as incoming:
                def chunks():
                    while True:
                        chunk = incoming.read(65536)
                        if not chunk: break
                        yield chunk
                result = atomic_write(outgoing_fs, dst, chunks(), overwrite, expected_sha256)
        return {"source_node": source["name"], "source_path": src, "destination_node": destination["name"],
                "destination_path": dst, 'bytes_transferred': result.pop('bytes_written'), **result}

    def file_hash(self, node, path):
        target = self._node(node)
        actual = self._path(target, path)
        with self._filesystem(target) as files:
            count, digest = file_digest(files, actual)
        return {'node': target['name'], 'path': actual, 'bytes': count, 'sha256': digest}

    def _python(self, node):
        default = 'python' if node['platform'] == 'windows' else 'python3'
        return node.get('programs', {}).get('python', sys.executable if node['transport'] == 'local' else default)

    def bootstrap_windows_python(self, node, installer, installer_sha256, install_dir, wheel, wheel_sha256):
        """Provision the Windows job supervisor prerequisites before it can start."""
        target = self._node(node)
        if target['transport'] != 'ssh' or target['platform'] != 'windows':
            raise ValueError('Python bootstrap requires a Windows SSH node')
        directory = self._path(target, '.')
        installer = self._path(target, installer)
        wheel = self._path(target, wheel)
        install_dir = self._path(target, install_dir)
        for path, expected in ((installer, installer_sha256), (wheel, wheel_sha256)):
            if self.file_hash(node, path)['sha256'] != expected.lower():
                raise ValueError('SHA-256 verification failed for ' + path)
        python = posixpath.join(install_dir, 'python.exe')
        with self._filesystem(target) as files:
            existing_python = optional_stat(files, python) is not None
        if not existing_python:
            result = self._execute_argv(target, [
                installer, '/quiet', 'InstallAllUsers=0', 'Include_launcher=0', 'Include_test=0',
                'PrependPath=1', 'TargetDir=' + install_dir.replace('/', '\\'),
            ], directory, timeout_s=120)
            if result['status'] != 'completed' or result['exit_code'] != 0:
                return result
        result = self._execute_argv(target, [
            python, '-m', 'pip', 'install', '--no-index', '--no-deps', wheel,
        ], directory, timeout_s=120)
        if result['status'] == 'completed' and result['exit_code'] == 0:
            check = self._execute_argv(target, [python, '-c', 'import win32job,sys; print(sys.version.split()[0])'],
                                       directory, timeout_s=20)
            check['python'] = python
            return check
        return result

    def _job_paths(self, node, job_id):
        if not re.fullmatch(r'[a-f0-9]{32}', job_id):
            raise ValueError('job_id must be 32 lowercase hexadecimal characters')
        if node['transport'] == 'local':
            root = str(self.config.parent / '.node-state' / 'jobs' / 'local')
            directory = os.path.join(root, job_id)
        else:
            root = self._path(node, node.get('job_root', '~/.cache/execution-nodes/jobs'))
            directory = posixpath.join(root, job_id)
        runner = (ROOT / 'job_runtime.py').read_bytes()
        runner_path = (os.path.join if node['transport'] == 'local' else posixpath.join)(
            root, 'runner-' + hashlib.sha256(runner).hexdigest() + '.py')
        return root, directory, runner_path, runner

    def _mkdirs(self, files, path):
        if isinstance(files, LocalFiles):
            Path(path).mkdir(parents=True, exist_ok=True, mode=0o700)
            return
        missing, current = [], path
        while True:
            try:
                files.stat(current)
                break
            except OSError as exc:
                if exc.errno != 2: raise
                missing.append(current)
                parent = (ntpath if files.windows else posixpath).dirname(current)
                if parent == current: raise ValueError('Invalid job directory')
                current = parent
        for folder in reversed(missing):
            try: files.mkdir(folder, mode=0o700)
            except OSError:
                # Another concurrent job may have just created this parent.
                files.stat(folder)

    def _index_path(self, job_id):
        root = self.config.parent / '.node-state' / 'jobs' / 'index'
        root.mkdir(parents=True, exist_ok=True)
        return root / (job_id + '.json')

    def _job_owner(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch(r'[a-f0-9]{32}', job_id):
            raise ValueError('job_id must be 32 lowercase hexadecimal characters')
        try:
            with LocalFiles().open(self._index_path(job_id),'rb') as source:
                record = json.load(source)
            # An unsuccessful lookup alone does not prove that a job lives here.
            if re.fullmatch(r'[a-f0-9]{64}', record.get('spec_sha256', '')):
                return record['node']
            return None
        except FileNotFoundError:
            return None

    def _save_index(self, result):
        path = self._index_path(result['job_id'])
        try:
            with LocalFiles().open(path,'rb') as incoming: previous = json.load(incoming)
        except FileNotFoundError: previous = {}
        public = {k: result[k] for k in ('node','job_id','status','created_at','spec_sha256','cwd','exit_code','cancelled_verified') if k in result}
        atomic_write(LocalFiles(), str(path), [json.dumps(dict(previous, **public)).encode()], overwrite=True)

    def start_job(self, node, command=None, argv=None, cwd=None, env=None, stdin='', request_id=None):
        """Start one owned process group and return a durable job identifier."""
        if bool(command) == bool(argv):
            raise ValueError('Provide exactly one of command or argv')
        target = self._node(node)
        directory = self._path(target, cwd or '.')
        if not isinstance(stdin, str) or len(stdin.encode()) > OUTPUT_LIMIT:
            raise ValueError('stdin is limited to 64 KiB')
        environment = env or {}
        if not isinstance(environment, dict) or any(not isinstance(k,str) or not isinstance(v, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', k) for k,v in environment.items()):
            raise ValueError('env must map valid variable names to strings')
        if command:
            if not isinstance(command, str): raise ValueError('command must be a string')
            arguments = _shell_command(target, command, directory, {})
        else:
            if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and '\0' not in a for a in argv):
                raise ValueError('argv must be a nonempty string array without NUL')
            arguments = list(argv)
            arguments[0] = target.get('programs', {}).get(arguments[0], arguments[0])
        job_id = request_id or uuid.uuid4().hex
        root, job_dir, runner_path, runner = self._job_paths(target, job_id)
        spec = {'argv': arguments, 'cwd': directory, 'env': environment,
                'stdin_b64': base64.b64encode(stdin.encode()).decode()}
        payload = json.dumps(spec, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode()
        fingerprint = hashlib.sha256(payload).hexdigest()
        index = self._index_path(job_id)
        if index.exists():
            with LocalFiles().open(index,'rb') as incoming: prior = json.load(incoming)
            if prior['node'] != target['name'] or prior.get('spec_sha256') != fingerprint:
                raise ValueError('request_id already belongs to a different job')
            result = self.get_job(target['name'], job_id)
            # An unknown acknowledgement must be inspected, never resubmitted.
            return result
        initial = {'node': target['name'], 'job_id': job_id, 'status': 'starting', 'cwd': directory,
                   'created_at': time.time(), 'spec_sha256': fingerprint, 'exit_code': None}
        self._save_index(initial)
        phase = 'preparation'
        try:
            with self._filesystem(target) as files:
                if not stat.S_ISDIR(files.stat(directory).st_mode):
                    raise NotADirectoryError(directory)
                self._mkdirs(files, root)
                self._mkdirs(files, job_dir)
                if optional_stat(files, runner_path) is None:
                    try: atomic_write(files, runner_path, [runner])
                    except FileExistsError: pass
                _, deployed = file_digest(files, runner_path)
                if deployed != hashlib.sha256(runner).hexdigest():
                    raise IOError('Content-addressed job runner integrity check failed')
                spec_path = (os.path.join if target['transport'] == 'local' else posixpath.join)(job_dir, 'spec.json')
                atomic_write(files, spec_path, [payload])
            phase = 'start_acknowledgement'
            action = 'start-windows-ssh' if target['transport'] == 'ssh' and target['platform'] == 'windows' else 'start'
            response = self._execute_argv(target, [self._python(target), runner_path, action, job_dir], directory, timeout_s=15)
            if response['status'] == 'completed' and response['exit_code'] == 0 and not response['truncated']:
                result = json.loads(response['stdout'])
                result['node'] = target['name']
            else:
                result = dict(initial, status='failed' if response.get('phase') in ('connecting', 'not_started') else 'unknown',
                              phase=phase, retryable=False,
                              message='Job start acknowledgement unavailable; inspect job_id before retrying', control=response)
        except (OSError, EOFError, paramiko.SSHException, ValueError) as exc:
            result = dict(initial, status='failed' if phase == 'preparation' else 'unknown', phase=phase,
                          retryable=False, error_type=type(exc).__name__, message=str(exc))
        self._save_index(result)
        return result

    def _read_job(self, files, node, directory, stdout_offset=0, stderr_offset=0, max_bytes=OUTPUT_LIMIT, include_output=True):
        join = os.path.join if node['transport'] == 'local' else posixpath.join
        with files.open(join(directory, 'state.json'), 'rb') as incoming:
            result = json.loads(incoming.read().decode())
        for name, offset in (('stdout', stdout_offset), ('stderr', stderr_offset)) if include_output else ():
            try:
                with files.open(join(directory, name + '.log'), 'rb') as incoming:
                    text, _, next_offset, has_more = _read_utf8_page(incoming, offset, max_bytes)
            except OSError as exc:
                if exc.errno != 2: raise
                text, next_offset, has_more = '', offset, False
            result[name] = text
            result[name + '_next_offset'] = next_offset
            result[name + '_has_more'] = has_more
        logs_capped = any(result.get(n + '_bytes', 0) > 8*1024*1024 for n in ('stdout','stderr'))
        truncated = logs_capped or any(
            result.get(n + '_has_more', result.get(n + '_bytes', 0) > max_bytes) or off > 0
            for n, off in (('stdout', stdout_offset), ('stderr', stderr_offset)))
        result.update(node=node['name'], job_directory=directory,
                      truncated=truncated, logs_capped=logs_capped)
        return result

    def get_job(self, node, job_id, stdout_offset=0, stderr_offset=0, max_bytes=OUTPUT_LIMIT):
        if min(stdout_offset, stderr_offset) < 0 or not 0 < max_bytes <= OUTPUT_LIMIT:
            raise ValueError('Offsets must be nonnegative and max_bytes must be 1..65536')
        target = self._node(node)
        _, directory, _, _ = self._job_paths(target, job_id)
        try:
            with self._filesystem(target) as files:
                result = self._read_job(files, target, directory, stdout_offset, stderr_offset, max_bytes)
        except (OSError, EOFError, paramiko.SSHException) as exc:
            result = {'node': target['name'], 'job_id': job_id, 'status': 'unknown', 'exit_code': None,
                      'retryable': False, 'error_type': type(exc).__name__, 'message': str(exc)}
        self._save_index(result)
        return result

    def _cancel_with_files(self, files, target, directory):
        join = os.path.join if target['transport'] == 'local' else posixpath.join
        current = self._read_job(files, target, directory)
        if current['status'] not in ('starting','running'):
            return current
        atomic_write(files, join(directory, 'cancel.request'), [b''], overwrite=True)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            current = self._read_job(files, target, directory)
            if current['status'] not in ('starting','running'):
                return current
            time.sleep(.08)
        return dict(current, status='unknown', cancel_requested=True, cancelled_verified=False, retryable=False,
                    message='Cancellation requested; actual process exit not yet verified')

    def cancel_job(self, node, job_id):
        target = self._node(node)
        _, directory, _, _ = self._job_paths(target, job_id)
        try:
            with self._filesystem(target) as files:
                result = self._cancel_with_files(files, target, directory)
        except (OSError, EOFError, paramiko.SSHException) as exc:
            result = {'node': target['name'], 'job_id': job_id, 'status': 'unknown', 'exit_code': None,
                      'cancel_requested': True, 'cancelled_verified': False, 'retryable': False,
                      'error_type': type(exc).__name__, 'message': str(exc)}
        self._save_index(result)
        return result

    def list_jobs(self, node, limit=20):
        if not 0 < limit <= 100: raise ValueError('limit must be 1..100')
        target = self._node(node)
        root = self.config.parent / '.node-state/jobs/index'
        records = []
        if root.exists():
            for path in root.glob('*.json'):
                with LocalFiles().open(path,'rb') as incoming: item = json.load(incoming)
                if item['node'] == target['name']: records.append(item)
        return {'node': target['name'], 'jobs': sorted(records, key=lambda x:x.get('created_at',0), reverse=True)[:limit],
                'availability': 'cached controller index; get_job checks current remote state'}

    def _wait_job(self, target, job, timeout_s, cancel_event=None):
        if job['status'] not in ('starting','running'):
            return job if job['status'] in ('unknown', 'failed') else self.get_job(target['name'],job['job_id'])
        _, directory, _, _ = self._job_paths(target, job['job_id'])
        deadline = time.monotonic() + timeout_s
        try:
            with self._filesystem(target) as files:
                while True:
                    result = self._read_job(files, target, directory, include_output=False)
                    if result['status'] not in ('starting','running'):
                        result = self._read_job(files, target, directory)
                        break
                    if cancel_event is not None and cancel_event.is_set():
                        result = self._cancel_with_files(files, target, directory)
                        break
                    if time.monotonic() >= deadline:
                        if target['transport'] == 'local':
                            result = self._cancel_with_files(files, target, directory)
                            if result.get('cancelled_verified'):
                                result = dict(result, job_status='cancelled', status='timed_out')
                        else:
                            result = self._read_job(files, target, directory)
                            result = dict(result, status='unknown', message='Response deadline exceeded; inspect or cancel job_id', retryable=False)
                        result['timed_out'] = True
                        break
                    # Long, quiet builds should not repeatedly download their logs.
                    time.sleep(.1 if deadline-time.monotonic() > timeout_s-1 else .5)
        except (OSError, EOFError, paramiko.SSHException) as exc:
            result = dict(job, status='unknown', retryable=False, error_type=type(exc).__name__, message=str(exc))
        self._save_index(result)
        return result

    def _run_job(self, node, command=None, argv=None, cwd=None, env=None, stdin='', timeout_s=60, cancel_event=None):
        if not 0 < timeout_s <= 120: raise ValueError('timeout_s must be greater than zero and at most 120')
        target = self._node(node)
        started = time.monotonic()
        if cancel_event is not None and cancel_event.is_set():
            return {'node': target['name'], 'status': 'cancelled', 'phase': 'not_started', 'cancelled_verified': True,
                    'exit_code': None, 'stdout': '', 'stderr': '', 'timed_out': False, 'truncated': False}
        job = self.start_job(target['name'], command, argv, cwd, env, stdin)
        result = self._wait_job(target, job, timeout_s, cancel_event)
        if cancel_event is not None and cancel_event.is_set() and result['status'] == 'unknown':
            result = self.cancel_job(target['name'], job['job_id'])
        result.update(transport=target['transport'], shell=target['shell'], elapsed_s=round(time.monotonic()-started,3))
        result.setdefault('stdout','')
        result.setdefault('stderr','')
        result.setdefault('timed_out',False)
        result.setdefault('truncated',False)
        result.setdefault('exit_code',None)
        return result

    def run_command(self, node, command, cwd=None, env=None, stdin='', timeout_s=60, cancel_event=None):
        if not command: raise ValueError('command cannot be empty')
        return self._run_job(node, command=command, cwd=cwd, env=env, stdin=stdin, timeout_s=timeout_s, cancel_event=cancel_event)

    def run_program(self, node, argv, cwd=None, env=None, stdin='', timeout_s=60, cancel_event=None):
        return self._run_job(node, argv=argv, cwd=cwd, env=env, stdin=stdin, timeout_s=timeout_s, cancel_event=cancel_event)

    def probe_nodes(self, nodes=None, paths=None):
        names = nodes if nodes is not None else list(self._registry()['nodes'])
        if not names or len(names) > 32: raise ValueError('nodes must contain 1..32 nodes')
        def probe(name):
            with self.session():
                return inspect_node(name)
        def inspect_node(name):
            target = self._node(name)
            if target.get('pending_setup'):
                return {'node': target['name'], 'reachable': False,
                        'error': {'status': 'failed', 'phase': 'connecting',
                                  'message': f"SSH setup pending for {target['host']}:{target.get('port', 22)}"}}
            requested = (paths or {}).get(target['name'], [target['cwd']])
            if not isinstance(requested, list) or not 0 < len(requested) <= 16:
                raise ValueError('Each node requires 1..16 disk paths')
            request = {'programs': target.get('programs', {}), 'paths': [self._path(target,p) for p in requested]}
            source = (ROOT/'node_probe.py').read_text(encoding='utf-8')
            # The probe is a short read-only RPC, not another retained job.
            command = 'import json;exec(' + repr(source) + ')'
            response = self._execute_argv(target, [self._python(target), '-c', command], self._path(target,'.'),
                                          stdin=json.dumps(request), timeout_s=60)
            if response['status']=='completed' and response['exit_code']==0 and not response['truncated']:
                return {'node': target['name'], 'reachable': True, **json.loads(response['stdout'])}
            return {'node': target['name'], 'reachable': False, 'error': response}
        with ThreadPoolExecutor(max_workers=min(4,len(names))) as pool:
            return {'nodes': list(pool.map(probe,names))}

    def doctor(self, probe=False):
        entry = ROOT/'node_tool.py'
        config_exists = self.config.is_file()
        nodes = (self.list_nodes() if config_exists else
                 {'default_node': None, 'nodes': [], 'availability': 'missing config; copy nodes.example.toml to nodes.local.toml'})
        result = {'config_exists': config_exists, 'config_path': str(self.config),
                  'mode': 'cli', 'cli_ready': config_exists and entry.is_file(),
                  'entry_point_exists': entry.is_file(), 'nodes': nodes,
                  'interpreter': sys.executable, 'invocation_cwd': str(Path.cwd()), 'cli_path': str(entry)}
        if probe and config_exists:
            paths={n['name']:[str(Path.cwd())]for n in result['nodes']['nodes']if n['transport']=='local'}
            result['live'] = self.probe_nodes(paths=paths)
        return result
