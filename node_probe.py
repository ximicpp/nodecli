"""Read-only portable connectivity probe. Runs with the selected node's Python."""

import datetime
import json
import os
from pathlib import Path
import platform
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
    names = dict(request.get('programs', {}))
    names.setdefault('python', sys.executable)
    programs = {}
    for name, candidate in names.items():
        path = str(candidate)
        found = path if os.path.isfile(path) else shutil.which(path)
        value = {'path': found or path, 'available': bool(found)}
        if found:
            argv = ([found, '-c', 'import platform; print(platform.python_version())']
                    if 'python' in name.lower() else [found, '--version'])
            value['version'] = execute(argv).splitlines()[:3]
        programs[name] = value
    disks = []
    for requested in request.get('paths') or [os.getcwd()]:
        actual = Path(requested)
        while not actual.exists() and actual != actual.parent:
            actual = actual.parent
        usage = shutil.disk_usage(actual)
        disks.append({'requested_path': requested, 'existing_path': str(actual),
                      'total_bytes': usage.total, 'used_bytes': usage.used, 'available_bytes': usage.free})
    return {'observed_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'platform': sys.platform,
            'architecture': platform.machine(), 'cpu_count': os.cpu_count(),
            'cwd': os.getcwd(), 'home': str(Path.home()), 'programs': programs, 'disks': disks}


if __name__ == '__main__':
    print(json.dumps(probe(json.load(sys.stdin)), ensure_ascii=True))
