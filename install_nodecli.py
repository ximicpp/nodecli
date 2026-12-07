"""Install the nodecli launcher into a per-user bin directory."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import uuid

from node_files import LocalFiles, atomic_write

ROOT = Path(__file__).resolve().parent


def launcher_payload(interpreter, state, windows):
    source = (
        'import sys\n'
        'sys.argv[0] = "nodecli"\n'
        f'sys.path.insert(0, {str(ROOT)!a})\n'
        'from node_tool import entrypoint\n'
        'raise SystemExit(entrypoint(native=True))\n'
    )
    if not windows:
        command = f'exec {shlex.quote(str(interpreter))} -c {shlex.quote(source)} "$@"\n'
        return ('#!/bin/sh\n' + command).encode('utf-8')

    try:
        from distlib.scripts import ScriptMaker
    except ModuleNotFoundError:
        try:
            from pip._vendor.distlib.scripts import ScriptMaker
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                'Building the Windows launcher requires pip (for example from python -m venv .venv) '
                'or the distlib package in the active Python environment'
            ) from exc

    # A console executable preserves native Windows arguments without cmd.exe.
    stage = state/('launcher-'+uuid.uuid4().hex)
    stage.mkdir()
    source_path = stage/'nodecli'
    launcher_path = stage/'nodecli.exe'
    try:
        source_path.write_text('#!python\n' + source, encoding='utf-8')
        maker = ScriptMaker(str(stage), str(stage))
        maker.executable = str(interpreter)
        maker.force = True
        maker.make('nodecli')
        return launcher_path.read_bytes()
    finally:
        launcher_path.unlink(missing_ok=True)
        source_path.unlink(missing_ok=True)
        stage.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bin-dir', type=Path, default=Path.home()/'.local/bin')
    args = parser.parse_args()
    windows = os.name == 'nt'
    destination = args.bin_dir.expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)
    target = destination/('nodecli.exe' if windows else 'nodecli')
    interpreter = ROOT/('.venv/Scripts/python.exe' if windows else '.venv/bin/python')
    if not interpreter.is_file():
        raise FileNotFoundError(interpreter)
    state = ROOT/'.node-state'
    state.mkdir(exist_ok=True)
    manifest = state/'nodecli-install.json'
    previous = json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    replace_existing = target.exists()
    if replace_existing and (previous.get('launcher') != str(target) or
                             previous.get('sha256') != hashlib.sha256(target.read_bytes()).hexdigest()):
        raise FileExistsError('Refusing to overwrite an unrecognized launcher: ' + str(target))

    payload = launcher_payload(interpreter, state, windows)
    atomic_write(LocalFiles(), str(target), [payload], overwrite=replace_existing,
                 mode=None if windows else 0o755)
    registered = any(os.path.normcase(os.path.normpath(p)) == os.path.normcase(str(destination))
                     for p in os.environ.get('PATH', '').split(os.pathsep) if p)
    result = {'launcher':str(target), 'interpreter':str(interpreter), 'toolkit':str(ROOT),
              'sha256':hashlib.sha256(payload).hexdigest(), 'directory_in_current_path':registered,
              'profile_modified':False, 'path_modified':False}
    atomic_write(LocalFiles(), str(manifest), [json.dumps(result, indent=2).encode('utf-8')], overwrite=True)
    print(json.dumps(result, ensure_ascii=True))


if __name__=='__main__':
    main()
