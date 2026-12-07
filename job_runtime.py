"""Portable per-job supervisor, invoked over SSH; no persistent remote agent.

Only the supervisor signals the process group it created. RPC cancellation merely
writes a request, avoiding kills based on stale PIDs from a controller.
"""

import base64
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import traceback
import uuid

OUTPUT_LIMIT = 65536
LOG_LIMIT = 8 * 1024 * 1024


def open_shared_read(path):
    """Windows readers must allow atomic replacement by the state publisher."""
    if os.name != 'nt': return open(path, 'rb')
    import ctypes
    import msvcrt
    create = ctypes.windll.kernel32.CreateFileW
    create.argtypes = [ctypes.c_wchar_p,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_void_p,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_void_p]
    create.restype = ctypes.c_void_p
    handle = create(str(path), 0x80000000, 0x1 | 0x2 | 0x4, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value: raise ctypes.WinError()
    try: descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
        raise
    return os.fdopen(descriptor, 'rb')


def replace_atomic(source, destination):
    if os.name != 'nt':
        os.replace(source, destination)
        return
    # MoveFileEx/os.replace cannot replace some open Windows files. Use the
    # single rename operation with documented POSIX replacement semantics.
    import ctypes
    kernel = ctypes.windll.kernel32
    create = kernel.CreateFileW
    create.argtypes = [ctypes.c_wchar_p,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_void_p,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_void_p]
    create.restype = ctypes.c_void_p
    handle = create(os.path.abspath(source), 0x10000, 0x7, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value: raise ctypes.WinError()
    class Rename(ctypes.Structure):
        _fields_ = [('flags',ctypes.c_ulong),('root',ctypes.c_void_p),('length',ctypes.c_ulong),('name',ctypes.c_wchar*1)]
    name = os.path.abspath(destination).encode('utf-16-le')
    # Win32 FILE_RENAME_INFO requires a NUL-terminated WCHAR name even though
    # FileNameLength excludes that terminator (unlike the lower-level NT form).
    buffer = ctypes.create_string_buffer(max(ctypes.sizeof(Rename),Rename.name.offset+len(name)+2))
    info = Rename.from_buffer(buffer)
    info.flags = 0x1 | 0x2  # REPLACE_IF_EXISTS | POSIX_SEMANTICS
    info.root = None
    info.length = len(name)
    ctypes.memmove(ctypes.addressof(buffer)+Rename.name.offset,name,len(name))
    rename = kernel.SetFileInformationByHandle
    rename.argtypes = [ctypes.c_void_p,ctypes.c_int,ctypes.c_void_p,ctypes.c_ulong]
    rename.restype = ctypes.c_int
    try:
        if not rename(handle,22,buffer,len(buffer)): raise ctypes.WinError()
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def save(path, value):
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with open(temporary, 'x', encoding='utf-8') as output:
            if os.name != 'nt': os.chmod(temporary, 0o600)
            json.dump(value, output, ensure_ascii=False)
        deadline = time.monotonic() + 1
        while True:
            try:
                replace_atomic(temporary, path)
                break
            except PermissionError as exc:
                # Bounded handling of known transient Windows sharing/scanner locks.
                if os.name != 'nt' or getattr(exc,'winerror',None) not in (5,32,33) or time.monotonic() >= deadline: raise
                time.sleep(.01)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def state(directory):
    with open_shared_read(directory / 'state.json') as incoming:
        return json.load(incoming)


def group_has_live_processes(group):
    if sys.platform.startswith('linux'):
        for path in Path('/proc').iterdir():
            if not path.name.isdigit(): continue
            try: fields = (path/'stat').read_text().rsplit(')',1)[1].split()
            except (OSError,IndexError): continue
            if int(fields[2]) == group and fields[0] not in ('Z','X'): return True
        return False
    output = subprocess.check_output(['/bin/ps','-axo','pgid=,stat='],timeout=3).decode()
    return any(int(parts[0])==group and not parts[1].startswith(('Z','X'))
               for parts in (line.split()for line in output.splitlines()) if len(parts)>=2)


def _read_utf8_page(stream, offset, max_bytes):
    stream.seek(offset)
    data = stream.read(max_bytes + 4)
    end = min(max_bytes, len(data))
    while end < min(max_bytes + 3, len(data)) and (data[end] & 0xC0) == 0x80:
        end += 1
    chunk = data[:end]
    return chunk.decode('utf-8', errors='replace'), offset + len(chunk), len(data) > end


def status(directory, stdout_offset=0, stderr_offset=0, max_bytes=OUTPUT_LIMIT):
    result = state(directory)
    for name, offset in (('stdout', stdout_offset), ('stderr', stderr_offset)):
        path = directory / (name + '.log')
        try:
            with open(path, 'rb') as source:
                text, next_offset, has_more = _read_utf8_page(source, offset, max_bytes)
        except FileNotFoundError:
            text, next_offset, has_more = '', offset, False
        result[name] = text
        result[name + '_next_offset'] = next_offset
        result[name + '_has_more'] = has_more
    result['logs_capped'] = any(result.get(n + '_bytes', 0) > LOG_LIMIT for n in ('stdout', 'stderr'))
    result['truncated'] = result['logs_capped'] or any(
        result.get(n + '_has_more', False) or off > 0
        for n, off in (('stdout', stdout_offset), ('stderr', stderr_offset)))
    return result


def start(directory, windows_ssh=False):
    specification = directory / 'spec.json'
    spec_bytes = specification.read_bytes()
    fingerprint = hashlib.sha256(spec_bytes).hexdigest()
    try:
        fd = os.open(str(directory / 'start.lock'), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        current = state(directory)
        if current.get('spec_sha256') != fingerprint:
            raise ValueError('Job ID already belongs to a different specification')
        return current
    else:
        os.close(fd)
    spec = json.loads(spec_bytes)
    initial = {'job_id': directory.name, 'status': 'starting', 'exit_code': None,
               'spec_sha256': fingerprint, 'created_at': time.time(), 'cwd': spec['cwd'],
               'stdout_bytes': 0, 'stderr_bytes': 0, 'cancel_requested': False}
    save(directory / 'state.json', initial)
    kwargs = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL}
    if os.name == 'nt':
        kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        if windows_ssh:
            # Windows OpenSSH terminates its job when the launch channel exits.
            # The supervisor then creates its own Job Object for the user process.
            kwargs['creationflags'] |= subprocess.CREATE_BREAKAWAY_FROM_JOB
    else:
        kwargs['start_new_session'] = True
    try:
        with open(directory/'supervisor.log','ab') as diagnostics:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'supervise', str(directory)], stderr=diagnostics, **kwargs)
    except Exception as exc:
        initial.update(status='failed', error_type=type(exc).__name__, message=str(exc), phase='not_started')
        save(directory / 'state.json', initial)
        raise
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and state(directory)['status'] == 'starting':
        time.sleep(.02)
    return state(directory)


def supervise(directory):
    current = state(directory)
    process, windows_job = None, None
    try:
        if (directory / 'cancel.request').exists():
            current.update(status='cancelled', phase='not_started', cancel_requested=True,
                           cancelled_verified=True, finished_at=time.time())
            return
        spec = json.loads((directory / 'spec.json').read_text(encoding='utf-8'))
        environment = dict(os.environ)
        environment.setdefault('PYTHONUTF8', '1')
        environment.setdefault('PYTHONIOENCODING', 'utf-8')
        environment.update(spec.get('env', {}))
        argv = spec['argv']
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise ValueError('argv must be a nonempty string array')
        kwargs = {'cwd': spec['cwd'], 'env': environment, 'stdin': subprocess.PIPE,
                  'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE}
        if os.name == 'nt':
            import win32job
            windows_job = win32job.CreateJobObject(None, '')
            limits = win32job.QueryInformationJobObject(windows_job, win32job.JobObjectExtendedLimitInformation)
            limits['BasicLimitInformation']['LimitFlags'] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(windows_job, win32job.JobObjectExtendedLimitInformation, limits)
            kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs['start_new_session'] = True
        process = subprocess.Popen(argv, **kwargs)
        current['phase'] = 'dispatched'
        if windows_job is not None:
            win32job.AssignProcessToJobObject(windows_job, int(process._handle))
        current.update(status='running', phase='dispatched', pid=process.pid,
                       supervisor_pid=os.getpid(), started_at=time.time(), heartbeat_at=time.time())
        save(directory / 'state.json', current)

        def drain(name, stream):
            written = 0
            with open(directory / (name + '.log'), 'wb') as output:
                while True:
                    chunk = stream.read1(65536)
                    if not chunk: break
                    current[name + '_bytes'] += len(chunk)
                    room = max(0, LOG_LIMIT - written)
                    if room:
                        output.write(chunk[:room])
                        output.flush()
                        written += min(room, len(chunk))
            stream.close()

        def send_input():
            try:
                process.stdin.write(base64.b64decode(spec.get('stdin_b64', '')))
                process.stdin.close()
            except (BrokenPipeError, OSError):
                pass

        readers = [threading.Thread(target=drain, args=(name, stream)) for name, stream in
                   (('stdout', process.stdout), ('stderr', process.stderr))]
        for thread in readers: thread.start()
        sender = threading.Thread(target=send_input, daemon=True)
        sender.start()
        last_save = 0
        cancelled = False
        while process.poll() is None:
            if (directory / 'cancel.request').exists():
                current['cancel_requested'] = True
                if windows_job is not None:
                    win32job.TerminateJobObject(windows_job, 1)
                else:
                    os.killpg(process.pid, signal.SIGTERM)
                    try: process.wait(timeout=.5)
                    except subprocess.TimeoutExpired: pass
                    # Terminate remaining descendants even if the shell already exited.
                    try: os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError: pass
                process.wait(timeout=5)
                cancelled = True
                break
            if time.monotonic() - last_save >= .5:
                current['heartbeat_at'] = time.time()
                save(directory / 'state.json', current)
                last_save = time.monotonic()
            time.sleep(.04)
        # The owned group must not leak detached children or open output pipes.
        if windows_job is not None:
            win32job.TerminateJobObject(windows_job, process.returncode or 0)
        else:
            try: os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            deadline = time.monotonic() + 5
            while group_has_live_processes(process.pid):
                if time.monotonic() >= deadline: raise RuntimeError('Could not verify owned process group exited')
                time.sleep(.04)
        for thread in readers: thread.join(timeout=5)
        if any(thread.is_alive() for thread in readers):
            raise RuntimeError('Could not verify output pipes closed after process-group termination')
        if windows_job is not None:
            deadline = time.monotonic() + 5
            accounting = win32job.QueryInformationJobObject(windows_job, win32job.JobObjectBasicAccountingInformation)
            while accounting['ActiveProcesses'] and time.monotonic() < deadline:
                time.sleep(.03)
                accounting = win32job.QueryInformationJobObject(windows_job, win32job.JobObjectBasicAccountingInformation)
            if accounting['ActiveProcesses']:
                raise RuntimeError('Could not verify all job processes exited')
        current.update(status='cancelled' if cancelled else 'completed', exit_code=process.returncode,
                       finished_at=time.time(), heartbeat_at=time.time(), cancelled_verified=cancelled)
    except BaseException as exc:
        if process is not None and process.poll() is None:
            try:
                if windows_job is not None: win32job.TerminateJobObject(windows_job, 1)
                elif os.name != 'nt': os.killpg(process.pid, signal.SIGKILL)
                if os.name == 'nt' and process.poll() is None:
                    subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                process.wait(timeout=5)
            except Exception: pass
        current.update(status='unknown' if current.get('phase') == 'dispatched' else 'failed',
                       error_type=type(exc).__name__, message=str(exc), finished_at=time.time(), retryable=False)
    finally:
        if windows_job is not None: windows_job.Close()
        save(directory / 'state.json', current)
        # Specifications may include environment values or stdin; not retained after completion.
        (directory / 'spec.json').unlink(missing_ok=True)


def cancel(directory):
    current = state(directory)
    if current['status'] not in ('starting', 'running'):
        return status(directory)
    (directory / 'cancel.request').touch(mode=0o600, exist_ok=True)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        current = state(directory)
        if current['status'] not in ('starting', 'running'):
            return status(directory)
        time.sleep(.05)
    current = status(directory)
    current.update(status='unknown', cancel_requested=True, cancelled_verified=False,
                   message='Cancellation requested; actual process exit not yet verified', retryable=False)
    return current


if __name__ == '__main__':
    try:
        action, folder = sys.argv[1:3]
        directory = Path(folder).resolve()
        if action == 'supervise':
            supervise(directory)
        else:
            if action in ('start', 'start-windows-ssh'):
                result = start(directory, windows_ssh=action == 'start-windows-ssh')
            else:
                result = cancel(directory) if action == 'cancel' else status(directory)
            print(json.dumps(result, ensure_ascii=True))
    except Exception as exc:
        print(json.dumps({'error': type(exc).__name__, 'message': str(exc)}))
        raise SystemExit(1)
