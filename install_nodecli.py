"""Install a native console launcher into the existing per-user PATH directory."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid

from pip._vendor.distlib.scripts import ScriptMaker
from node_files import LocalFiles, atomic_write

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bin-dir', type=Path, default=Path.home()/'.local/bin')
    args = parser.parse_args()
    if os.name != 'nt':
        raise RuntimeError('This installer creates the Windows launcher')
    destination = args.bin_dir.expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)
    target = destination/'nodecli.exe'
    interpreter = ROOT/'.venv/Scripts/python.exe'
    if not interpreter.is_file():
        raise FileNotFoundError(interpreter)
    state = ROOT/'.node-state'
    state.mkdir(exist_ok=True)
    manifest = state/'nodecli-install.json'
    previous = json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    if target.exists() and (previous.get('launcher') != str(target) or
                            previous.get('sha256') != hashlib.sha256(target.read_bytes()).hexdigest()):
        raise FileExistsError('Refusing to overwrite an unrecognized launcher: ' + str(target))
    stage = state/('launcher-'+uuid.uuid4().hex)
    stage.mkdir()
    try:
        # A real console .exe avoids cmd.exe re-parsing %, &, | and Unicode paths.
        source = '#!python\nimport sys\nsys.path.insert(0, '+ascii(str(ROOT))+')\nfrom node_tool import entrypoint\nraise SystemExit(entrypoint(native=True))\n'
        (stage/'nodecli').write_text(source, encoding='utf-8')
        maker = ScriptMaker(str(stage), str(stage))
        maker.executable = str(interpreter)
        maker.force = True
        maker.make('nodecli')
        payload = (stage/'nodecli.exe').read_bytes()
        atomic_write(LocalFiles(), str(target), [payload], overwrite=target.exists())
        registered = any(os.path.normcase(os.path.normpath(p)) == os.path.normcase(str(destination))
                         for p in os.environ.get('PATH', '').split(os.pathsep) if p)
        result = {'launcher':str(target), 'interpreter':str(interpreter), 'toolkit':str(ROOT),
                  'sha256':hashlib.sha256(payload).hexdigest(), 'directory_in_current_path':registered,
                  'profile_modified':False, 'path_modified':False}
        atomic_write(LocalFiles(), str(manifest), [json.dumps(result, indent=2).encode('utf-8')], overwrite=True)
        print(json.dumps(result, ensure_ascii=True))
    finally:
        # Only these two owned flat staging files are removed; no recursive delete.
        assert stage.resolve().parent == state.resolve() and stage.name.startswith('launcher-')
        (stage/'nodecli.exe').unlink(missing_ok=True)
        (stage/'nodecli').unlink(missing_ok=True)
        stage.rmdir()


if __name__=='__main__':
    main()
