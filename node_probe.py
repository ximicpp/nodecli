"""Read-only portable capability probe. Runs with the selected node's Python."""

import ctypes
import datetime
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys


def execute(argv):
    try:
        result = subprocess.run(argv, capture_output=True, timeout=4)
        return (result.stdout + result.stderr).decode('utf-8', errors='replace').strip()[:800]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return type(exc).__name__


def probe(request):
    architecture = platform.machine()
    memory = {}
    if sys.platform == 'win32':
        info = ctypes.create_string_buffer(64)
        ctypes.windll.kernel32.GetNativeSystemInfo(info)
        architecture = {0: 'x86', 9: 'x86_64', 12: 'arm64'}.get(ctypes.c_ushort.from_buffer(info).value, architecture)
        class Memory(ctypes.Structure):
            _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in
                ('total', 'available', 'page_total', 'page_available', 'virtual_total', 'virtual_available', 'extended')]
        value = Memory()
        value.length = ctypes.sizeof(value)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(value)):
            memory = {'total_bytes': value.total, 'available_bytes': value.available}
    elif sys.platform.startswith('linux'):
        values = {}
        for line in Path('/proc/meminfo').read_text().splitlines():
            key, value = line.split(':', 1)
            values[key] = int(value.split()[0]) * 1024
        memory = {'total_bytes': values['MemTotal'], 'available_bytes': values.get('MemAvailable', values['MemFree'])}
    elif sys.platform == 'darwin':
        total = int(execute(['/usr/sbin/sysctl', '-n', 'hw.memsize']))
        memory = {'total_bytes': total, 'available_bytes': None,
                  'note': 'macOS memory availability depends on pressure/compression; no free-memory estimate advertised'}
    configured = request.get('programs', {})
    programs = {}
    names = dict(configured)
    for name in ('python3', 'python3.11', 'c++', 'clang++', 'g++', 'git', 'docker', 'xcrun', 'systemctl'):
        if name not in names:
            found = shutil.which(name)
            if found: names[name] = found
    names.setdefault('python', sys.executable)
    for name, candidate in names.items():
        path = str(candidate)
        found = path if os.path.isfile(path) else shutil.which(path)
        value = {'path': found or path, 'available': bool(found)}
        if found:
            argv = [found, '--version']
            if 'python' in name.lower(): argv = [found, '-c', 'import platform; print(platform.python_version())']
            elif Path(found).name.lower() == 'cl.exe': argv = [found]
            elif Path(found).name.lower() in ('svn.exe', 'svnadmin.exe'): argv.append('--quiet')
            value['version'] = execute(argv).splitlines()[:3]
        programs[name] = value
    paths = request.get('paths') or [os.getcwd()]
    disks = []
    apfs = None
    if sys.platform == 'darwin':
        try:
            apfs = plistlib.loads(subprocess.check_output(['/usr/sbin/diskutil', 'apfs', 'list', '-plist'], timeout=5))
        except (OSError, ValueError, subprocess.SubprocessError): pass
    for requested in paths:
        actual = Path(requested)
        while not actual.exists() and actual != actual.parent:
            actual = actual.parent
        usage = shutil.disk_usage(actual)
        record = {'requested_path': requested, 'existing_path': str(actual), 'total_bytes': usage.total,
                  'used_bytes': usage.used, 'available_bytes': usage.free}
        if apfs:
            try:
                info = plistlib.loads(subprocess.check_output(['/usr/sbin/diskutil', 'info', '-plist', str(actual)], timeout=5))
                container = next(c for c in apfs.get('Containers', []) if c['ContainerReference'] == info.get('APFSContainerReference'))
                record.update(total_bytes=container['CapacityCeiling'], available_bytes=container['CapacityFree'],
                              used_bytes=container['CapacityCeiling']-container['CapacityFree'], shared_container=container['ContainerReference'])
            except (OSError, ValueError, StopIteration, KeyError, subprocess.SubprocessError): pass
        disks.append(record)
    return {'observed_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'platform': sys.platform,
            'architecture': architecture, 'cpu_count': os.cpu_count(), 'memory': memory,
            'cwd': os.getcwd(), 'home': str(Path.home()), 'path': os.environ.get('PATH', ''),
            'programs': programs, 'disks': disks}


if __name__ == '__main__':
    print(json.dumps(probe(json.load(sys.stdin)), ensure_ascii=True))
