"""Resolve a controller project onto a node; no credentials or network access."""

import os
import ntpath
from pathlib import Path, PurePosixPath, PureWindowsPath
import posixpath
import re
import tomllib

from execution_nodes import windows_absolute


class ProjectContext:
    filename = '.nodes.toml'

    def __init__(self, api, project=None, caller=None):
        self.api = api
        self.caller = Path(caller or Path.cwd()).resolve()
        if project is not None:
            if not isinstance(project, (str, os.PathLike)) or not str(project).strip():
                raise ValueError('Project must be a nonempty directory or configuration path')
            path = Path(project).expanduser().resolve()
            self.path = path / self.filename if path.is_dir() else path
            if not self.path.is_file():
                raise ValueError('Project configuration does not exist: ' + str(self.path))
        else:
            self.path = next((p / self.filename for p in (self.caller, *self.caller.parents)
                              if (p / self.filename).is_file()), None)
        self.default = None
        self.roots, self.programs = {}, {}
        if self.path:
            # Windows PowerShell 5.1 Set-Content -Encoding UTF8 writes a BOM.
            config = tomllib.loads(self.path.read_text(encoding='utf-8-sig'))
            if set(config) - {'node', 'roots', 'programs'}:
                raise ValueError('Unknown project configuration keys; use node, roots, programs')
            if not isinstance(config.get('node'), str) or not config['node']:
                raise ValueError('Project configuration requires node')
            self.default = api._node(config['node'])['name']
            roots = config.get('roots', {})
            if not isinstance(roots, dict):
                raise ValueError('Project roots must map node IDs to directories')
            for alias, root in roots.items():
                node = api._node(alias)
                name = node['name']
                if name in self.roots:
                    raise ValueError('Duplicate project root for node: ' + name)
                if not isinstance(root, str) or not root or '\0' in root:
                    raise ValueError('Project roots must be nonempty paths')
                if node['transport'] == 'local':
                    self._absolute(node, root)
                    value = Path(root).expanduser()
                    self.roots[name] = str((self.path.parent / value).resolve())
                else:
                    if not self._absolute(node, root):
                        raise ValueError('Remote project roots must be absolute or ~/ paths')
                    self.roots[name] = self._join(node, '', root)
            if self.default not in self.roots:
                raise ValueError('Default project node has no root mapping: ' + self.default)
            programs = config.get('programs', {})
            if not isinstance(programs, dict):
                raise ValueError('Project programs must map nodes to executable aliases')
            for alias, values in programs.items():
                node = api._node(alias)
                name = node['name']
                if name not in self.roots or name in self.programs or not isinstance(values, dict):
                    raise ValueError('Project programs require a unique mapped node: ' + name)
                if any(not k or not isinstance(v, str) or not v or '\0' in v for k, v in values.items()):
                    raise ValueError('Project programs must map names to nonempty paths')
                self.programs[name] = {k: self._join(node, self.roots[name], v) for k, v in values.items()}

    def node(self, value=None):
        if value is None:
            value = self.default
        if not value:
            raise ValueError('node is required without a bound .nodes.toml project')
        return self.api._node(value)

    def _absolute(self, node, value):
        if not isinstance(value, str) or not value or '\0' in value:
            raise ValueError('Paths must be nonempty strings without NUL')
        if node['transport'] == 'local':
            if os.name == 'nt' and value.startswith('/') and not value.startswith('//'):
                raise ValueError('POSIX absolute path on Windows: choose the correct node')
            if os.name == 'nt' and ntpath.splitdrive(value)[0] and not ntpath.isabs(value):
                raise ValueError('Drive-relative paths are ambiguous; use an absolute path')
            return os.path.isabs(os.path.expanduser(value))
        if node['platform'] == 'windows':
            if value.startswith('~'):
                if value == '~' or value.startswith(('~/', '~\\')):
                    return True
                raise ValueError('Only ~ and ~/ home paths are supported')
            return windows_absolute(value)
        # Let the backend reject Windows paths instead of treating them as relative.
        if re.match(r'^[A-Za-z]:', value) or value.startswith('\\'):
            raise ValueError('Windows path on a POSIX node; choose the correct node')
        if value.startswith('~') and value != '~' and not value.startswith('~/'):
            raise ValueError('Only ~ and ~/ home paths are supported')
        return value.startswith('/') or value == '~' or value.startswith('~/')

    def _join(self, node, base, value):
        absolute = self._absolute(node, value)
        if node['transport'] == 'local':
            return os.path.abspath(os.path.expanduser(value) if absolute else os.path.join(base, value))
        windows = node['platform'] == 'windows'
        if value == '~' or value.startswith('~/') or windows and value.startswith('~\\'):
            if not node.get('home'):
                raise ValueError('Configure the node home to resolve ~/ without connecting')
            value = node['home'] + value[1:]
        if windows:
            return self.api._path(node, value if absolute else ntpath.join(base, value))
        return self.api._path(node, value) if absolute else posixpath.normpath(posixpath.join(base, value))

    def cwd(self, value=None, cwd=None):
        node = self.node(value)
        if cwd is not None and self._absolute(node, cwd):
            return self._join(node, '', cwd)
        if self.path:
            if node['name'] not in self.roots:
                raise ValueError('Project has no root for ' + node['name'] + '; map it or supply an absolute cwd/path')
            try:
                suffix = self.caller.relative_to(self.path.parent).as_posix()
            except ValueError:
                suffix = '.'  # An explicitly selected project outside the caller.
            base = self._join(node, self.roots[node['name']], suffix)
        else:
            if node['transport'] == 'local':
                base = str(self.caller)
            elif node['platform'] == 'windows':
                base = self._join(node, '', node['cwd'])
            else:
                base = self.api._path(node, '.')
        return self._join(node, base, cwd or '.')

    def path_for(self, value, path, cwd=None):
        node = self.node(value)
        if self._absolute(node, path):
            return self._join(node, '', path)
        return self._join(node, self.cwd(node['name'], cwd), path)

    def describe(self, value=None, cwd=None):
        node = self.api._node(value if value is not None else self.default)
        directory = self.cwd(node['name'], cwd)
        root = self.roots.get(node['name'])
        windows = node['platform'] == 'windows' if node['transport'] == 'ssh' else os.name == 'nt'
        path_type = PureWindowsPath if windows else PurePosixPath
        actual = path_type(directory)
        anchor = path_type(root) if root else actual
        if actual != anchor and anchor not in actual.parents:
            anchor = actual  # Explicit cwd outside the bound project has different rules.
        chain = [actual]
        while chain[-1] != anchor:
            if len(chain) >= 64:
                raise ValueError('Instruction scope exceeds 64 directories; choose a closer project root')
            chain.append(chain[-1].parent)
        candidates = [{'directory':str(p), 'files':[str(p/'AGENTS.override.md'),str(p/'AGENTS.md')]}
                      for p in reversed(chain)]
        return {'node': node['name'], 'platform': node['platform'], 'shell': node['shell'],
                'transport': node['transport'],
                'file_access': 'nodecli' if node['transport'] == 'ssh' else 'local_or_nodecli',
                'cwd': directory, 'root': root, 'project_file': str(self.path) if self.path else None,
                'project_default_node':self.default,
                'overrides_project_default':bool(self.default and node['name'] != self.default),
                'selection': 'explicit' if value is not None else 'project' if self.default else 'registry',
                'programs': dict(node.get('programs', {}), **self.programs.get(node['name'], {})),
                'instruction_file': str(anchor/'AGENTS.md'),
                'instruction_root':str(anchor),
                'instruction_candidates': candidates,
                'mapped_nodes': list(self.roots)}
