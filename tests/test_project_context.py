"""Project routing and CLI failure contracts, independent of real SSH credentials."""

from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from execution_nodes import ExecutionNodes, ROOT
from node_tool import invoke, result_exit_code
from project_context import ProjectContext


class ProjectRoutingTests(unittest.TestCase):
    def setUp(self):
        self.fixture_root = ROOT / '.node-state' / 'test-fixtures'
        self.fixture_root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=self.fixture_root)
        self.root = Path(self.temp.name).resolve()
        config = self.root / 'registry.toml'
        config.write_text('''[nodes.local]
transport="local"
platform="windows"
shell="powershell"
cwd="."
[nodes.linux]
transport="ssh"
platform="linux"
shell="posix"
cwd="/home/test"
home="/home/test"
[nodes.mac]
transport="ssh"
platform="macos"
shell="posix"
cwd="/Users/test"
home="/Users/test"
''', encoding='utf-8')
        self.api = ExecutionNodes(config)
        self.profile = self.root / '.nodes.toml'
        self.profile.write_text('''node="linux"
[roots]
linux="/srv/project"
mac="/Users/test/project"
local="."
''', encoding='utf-8')
        self.sub = self.root / 'src'
        self.sub.mkdir()

    def tearDown(self):
        self.assertTrue(self.root.is_relative_to(self.fixture_root.resolve()))
        self.temp.cleanup()

    def context(self, caller=None):
        return ProjectContext(self.api, caller=caller or self.root)

    def test_bound_default_selects_linux_for_commands_and_files(self):
        context = self.context()
        self.assertEqual(context.node()['name'], 'linux')
        self.assertEqual(context.cwd(), '/srv/project')
        self.assertEqual(context.path_for(None, 'a.py'), '/srv/project/a.py')

    def test_contextual_remote_label_cannot_silently_select_linux(self):
        with self.assertRaises(ValueError):
            self.api._node('远端')
        with self.api.config.open('a',encoding='utf-8')as f:
            f.write('aliases=["远端"]\n')
        self.api._registry_cache=None
        with self.assertRaisesRegex(ValueError,'not a node ID'):
            self.api.list_nodes()

    def test_nested_caller_preserves_virtual_subdirectory(self):
        context = self.context(self.sub)
        self.assertEqual(context.cwd(), '/srv/project/src')
        self.assertEqual(context.cwd('mac'), '/Users/test/project/src')
        self.assertEqual(context.cwd('local'), str(self.sub))
        self.assertEqual(context.path_for(None, '../README.md'), '/srv/project/README.md')

    def test_explicit_node_is_per_call_and_does_not_change_project(self):
        context = self.context()
        self.assertEqual(context.cwd('mac'), '/Users/test/project')
        self.assertEqual(context.cwd(), '/srv/project')

    def test_explicit_context_displays_overridden_project_default(self):
        context=self.context()
        value=context.describe('mac')
        self.assertEqual(value['node'],'mac')
        self.assertEqual(value['project_default_node'],'linux')
        self.assertTrue(value['overrides_project_default'])
        default=context.describe()
        self.assertEqual(default['node'],'linux')
        self.assertFalse(default['overrides_project_default'])

    def test_mac_binding_is_visible_even_when_linux_is_selected(self):
        self.profile.write_text('node="mac"\n[roots]\nmac="/Users/test/project"\nlinux="/srv/project"',encoding='utf-8')
        value=self.context().describe('linux')
        self.assertEqual(value['project_default_node'],'mac')
        self.assertTrue(value['overrides_project_default'])

    def test_explicit_absolute_cwd_overrides_mapping(self):
        self.assertEqual(self.context().cwd('mac', '/tmp/owned'), '/tmp/owned')

    def test_relative_cwd_and_file_paths_use_same_virtual_base(self):
        context = self.context(self.sub)
        self.assertEqual(context.cwd(None, '../build'), '/srv/project/build')
        self.assertEqual(context.path_for(None, 'result.txt', '../build'), '/srv/project/build/result.txt')

    def test_missing_root_fails_but_explicit_absolute_paths_work(self):
        self.profile.write_text('node="linux"\n[roots]\nlinux="/srv/project"\n', encoding='utf-8')
        context = self.context()
        with self.assertRaisesRegex(ValueError, 'no root'):
            context.cwd('mac')
        self.assertEqual(context.path_for('mac', '/tmp/owned'), '/tmp/owned')
        self.assertEqual(context.cwd('mac', '/tmp'), '/tmp')

    def test_project_may_be_selected_from_outside(self):
        context = ProjectContext(self.api, self.root, caller=self.root.parent)
        self.assertEqual(context.cwd(), '/srv/project')

    def test_nearest_project_wins(self):
        (self.sub / '.nodes.toml').write_text('node="mac"\n[roots]\nmac="/other"\n', encoding='utf-8')
        self.assertEqual(self.context(self.sub).cwd(), '/other')

    def test_invalid_nearest_project_cannot_fall_back(self):
        (self.sub / '.nodes.toml').write_text('node="typo"', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Unknown'):
            self.context(self.sub)

    def test_utf8_bom_project_from_windows_powershell_is_supported(self):
        self.profile.write_bytes(b'\xef\xbb\xbf'+self.profile.read_bytes())
        self.assertEqual(self.context().cwd(),'/srv/project')

    def test_utf8_bom_registry_from_windows_powershell_is_supported(self):
        self.api.config.write_bytes(b'\xef\xbb\xbf'+self.api.config.read_bytes())
        self.api._registry_cache = None
        self.assertEqual(self.api._node('local')['name'], 'local')

    def test_empty_explicit_project_cannot_fall_back_to_nearest(self):
        with self.assertRaisesRegex(ValueError,'nonempty'):
            ProjectContext(self.api,'',caller=self.root)

    def test_default_root_is_required(self):
        self.profile.write_text('node="linux"\n[roots]\nmac="/other"', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'no root'):
            self.context()

    def test_relative_remote_root_is_rejected(self):
        self.profile.write_text('node="linux"\n[roots]\nlinux="relative"', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'absolute'):
            self.context()

    def test_unknown_project_keys_are_not_ignored(self):
        with self.profile.open('a', encoding='utf-8') as f:
            f.write('\n[nonsense]\na=1')
        with self.assertRaisesRegex(ValueError, 'Unknown project'):
            self.context()

    def test_unsupported_home_and_foreign_paths_are_rejected(self):
        context = self.context()
        for value in ['C:/wrong', '~another/file', '\\\\host\\share']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                context.path_for(None, value)

    def test_project_program_is_relative_to_root_not_callers_subdirectory(self):
        with self.profile.open('a', encoding='utf-8') as f:
            f.write('\n[programs.linux]\npython=".venv/bin/python"')
        context = self.context(self.sub)
        self.assertEqual(context.programs['linux']['python'], '/srv/project/.venv/bin/python')
        self.assertEqual(context.describe()['programs']['python'], '/srv/project/.venv/bin/python')
        with patch.object(self.api,'run_program',return_value={})as run:
            invoke(self.api,'run_program',{'argv':['python','-V']},str(self.profile))
        self.assertEqual(run.call_args.kwargs['argv'][0],'/srv/project/.venv/bin/python')
        self.assertEqual(self.api._python(self.api._node('linux')),'python3')

    def test_context_is_read_only_and_explains_selection(self):
        with patch.object(self.api, '_ssh', side_effect=AssertionError('network access')):
            value = self.context().describe()
        self.assertEqual(value['selection'], 'project')
        self.assertEqual(value['instruction_file'], '/srv/project/AGENTS.md')
        self.assertEqual(self.context().describe('mac')['selection'], 'explicit')

    def test_remote_context_marks_local_file_tools_inapplicable(self):
        value=self.context().describe()
        self.assertEqual(value['file_access'],'nodecli')
        self.assertEqual(value['transport'],'ssh')
        self.assertEqual(self.context().describe('local')['file_access'],'local_or_nodecli')

    def test_instruction_candidates_include_each_scope_in_order(self):
        value=self.context(self.sub).describe()
        self.assertEqual([s['directory']for s in value['instruction_candidates']],['/srv/project','/srv/project/src'])
        self.assertEqual(value['instruction_candidates'][-1]['files'],['/srv/project/src/AGENTS.override.md','/srv/project/src/AGENTS.md'])

    def test_absolute_cwd_outside_project_uses_its_own_instructions(self):
        value=self.context().describe('mac',cwd='/tmp/outside')
        self.assertEqual(value['instruction_file'],'/tmp/outside/AGENTS.md')
        self.assertEqual(len(value['instruction_candidates']),1)
        self.assertEqual(value['instruction_root'],'/tmp/outside')

    def test_instruction_override_and_nested_scope_are_loaded(self):
        (self.root/'AGENTS.md').write_text('base',encoding='utf-8')
        (self.root/'AGENTS.override.md').write_text('override',encoding='utf-8')
        (self.sub/'AGENTS.md').write_text('nested',encoding='utf-8')
        value=invoke(self.api,'context',{'node':'local','cwd':str(self.sub),'instructions':True},str(self.profile))
        self.assertTrue(value['instructions_loaded'])
        self.assertEqual([v['content']for v in value['instructions']],['override','nested'])
        self.assertEqual([Path(v['path']).name for v in value['instructions']],['AGENTS.override.md','AGENTS.md'])

    def test_empty_override_falls_back_and_missing_files_are_not_errors(self):
        (self.root/'AGENTS.override.md').write_text(' \n',encoding='utf-8')
        (self.root/'AGENTS.md').write_text('base',encoding='utf-8-sig')
        value=invoke(self.api,'context',{'node':'local','cwd':str(self.sub),'instructions':True},str(self.profile))
        self.assertEqual([v['content']for v in value['instructions']],['base'])

    def test_instruction_budget_never_silently_truncates_rules(self):
        (self.root/'AGENTS.md').write_text('x'*32769,encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'32 KiB'):
            invoke(self.api,'context',{'node':'local','instructions':True},str(self.profile))

    def test_instruction_permission_error_does_not_fall_back(self):
        from node_files import LocalFiles
        with patch.object(LocalFiles,'open',side_effect=PermissionError(13,'denied')):
            with self.assertRaises(PermissionError):
                invoke(self.api,'context',{'node':'local','instructions':True},str(self.profile))

    def test_instruction_preflight_verifies_directory_exists(self):
        with self.assertRaises(FileNotFoundError):
            invoke(self.api,'context',{'node':'local','cwd':str(self.root/'absent'),'instructions':True},str(self.profile))

    def test_context_without_instructions_makes_no_filesystem_request(self):
        with patch.object(self.api,'_filesystem',side_effect=AssertionError('unexpected IO')):
            value=invoke(self.api,'context',{'node':'linux'},str(self.profile))
        self.assertFalse(value['instructions_loaded'])
        self.assertNotIn('instructions',value)

    def test_unbound_context_can_show_default_without_authorizing_execution(self):
        self.profile.unlink()
        context=self.context()
        self.assertEqual(context.describe()['selection'],'registry')
        self.assertEqual(context.describe()['node'],'local')
        with self.assertRaisesRegex(ValueError,'node is required'):
            context.cwd()

    def run_cli(self, args, *, input=None):
        bootstrap = (
            "import sys\n"
            "from functools import partial\n"
            "sys.path.insert(0, sys.argv.pop(1))\n"
            "import node_tool\n"
            "from execution_nodes import ExecutionNodes\n"
            "node_tool.ExecutionNodes = partial(ExecutionNodes, sys.argv.pop(1))\n"
            "raise SystemExit(node_tool.entrypoint())"
        )
        return subprocess.run(
            [sys.executable, "-c", bootstrap, str(ROOT), str(self.api.config), *args],
            cwd=self.root, input=input, capture_output=True, text=True,
            encoding="utf-8", timeout=15,
        )

    def test_native_argv_after_separator(self):
        p = self.run_cli(["--json", "program", "--node", "local", "--", sys.executable,
                          "-c", 'print("native argv")'])
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)['stdout'].strip(),'native argv')
        raw = self.run_cli(["--node", "local", "--", sys.executable, "-c", 'print("native argv")'])
        self.assertEqual(raw.returncode, 0, raw.stderr)
        self.assertEqual(raw.stdout.strip(), 'native argv')

    def test_cli_invocation_uses_same_mapping_for_program_and_file(self):
        project = str(self.profile)
        with patch.object(self.api, 'run_program', return_value={}) as run:
            invoke(self.api, 'run_program', {'argv':['python','-V']}, project)
            self.assertEqual(run.call_args.kwargs['node'], 'linux')
            self.assertEqual(run.call_args.kwargs['cwd'], '/srv/project')
        with patch.object(self.api, 'read_file', return_value={}) as read:
            invoke(self.api, 'read_file', {'path':'src/code.py'}, project)
            self.assertEqual(read.call_args.kwargs['path'], '/srv/project/src/code.py')

    def test_no_project_requires_node_and_preserves_local_caller(self):
        # Explicit project selection must fail rather than pretend a missing file is unbound.
        with self.assertRaisesRegex(ValueError, 'does not exist'):
            ProjectContext(self.api, self.root / 'absent.toml')
        self.profile.unlink()
        context = self.context(self.sub)
        with self.assertRaisesRegex(ValueError, 'node is required'):
            context.node()
        self.assertEqual(context.cwd('local'), str(self.sub))

    def test_bad_cwd_is_a_pre_dispatch_failure(self):
        absent = str(self.root / 'absent')
        result = self.api.start_job('local', argv=[sys.executable, '-c', 'print("must not execute")'], cwd=absent)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['phase'], 'preparation')
        run_result = self.api.run_program('local', argv=[sys.executable, '-c', 'print("must not execute")'], cwd=absent)
        self.assertEqual(run_result['status'], 'failed')
        self.assertEqual(run_result['phase'], 'preparation')
        self.assertEqual(run_result['error_type'], 'FileNotFoundError')
        self.assertIn('absent', run_result['message'])

    def test_doctor_reports_missing_config_without_crashing(self):
        missing = ExecutionNodes(self.root / 'missing.toml')
        for probe in (False, True):
            report = missing.doctor(probe=probe)
            self.assertFalse(report['config_exists'])
            self.assertFalse(report['cli_ready'])
            self.assertEqual(report['nodes']['nodes'], [])
            self.assertIn('nodes.example.toml', report['nodes']['availability'])
            self.assertEqual(result_exit_code(report), 1)

    def test_job_owner_overrides_project_default(self):
        job_id='b'*32
        self.api._save_index({'node':'mac','job_id':job_id,'status':'running','spec_sha256':'0'*64})
        with patch.object(self.api,'get_job',return_value={})as get:
            invoke(self.api,'get_job',{'job_id':job_id},str(self.profile))
        self.assertEqual(get.call_args.kwargs['node'],'mac')

    def test_cancel_known_job_survives_malformed_project_config(self):
        job_id='c'*32
        self.api._save_index({'node':'mac','job_id':job_id,'status':'running','spec_sha256':'0'*64})
        self.profile.write_text('node=broken toml',encoding='utf-8')
        with patch.object(self.api,'cancel_job',return_value={})as cancel:
            invoke(self.api,'cancel_job',{'job_id':job_id},str(self.profile))
        self.assertEqual(cancel.call_args.kwargs['node'],'mac')

    def test_wrong_explicit_job_node_is_rejected_before_dispatch(self):
        job_id='d'*32
        self.api._save_index({'node':'mac','job_id':job_id,'status':'running','spec_sha256':'0'*64})
        with patch.object(self.api,'cancel_job')as cancel, self.assertRaisesRegex(ValueError,'belongs to mac'):
            invoke(self.api,'cancel_job',{'node':'linux','job_id':job_id},str(self.profile))
        cancel.assert_not_called()

    def test_failed_lookup_does_not_claim_job_ownership(self):
        job_id='f'*32
        self.api._save_index({'node':'linux','job_id':job_id,'status':'unknown'})
        self.assertIsNone(self.api._job_owner(job_id))
        with patch.object(self.api,'get_job',return_value={})as get:
            invoke(self.api,'get_job',{'node':'mac','job_id':job_id},str(self.profile))
        self.assertEqual(get.call_args.kwargs['node'],'mac')

    def test_json_program_preserves_nonzero_exit_status(self):
        p = self.run_cli(["--json", "--node", "local", "--", sys.executable, "-c", "raise SystemExit(7)"])
        self.assertEqual(p.returncode, 7, p.stderr)
        self.assertEqual(json.loads(p.stdout)['exit_code'], 7)

    def test_unreachable_probe_and_failed_json_call_are_cli_failures(self):
        self.assertEqual(result_exit_code({'nodes':[{'reachable':False}]}), 1)
        self.assertEqual(result_exit_code({'live':{'nodes':[{'reachable':False}]}}), 1)
        self.assertEqual(result_exit_code({'status':'completed','exit_code':7}), 1)
        self.assertEqual(result_exit_code({'status':'cancelled','exit_code':1,'cancelled_verified':True}), 0)
        self.assertEqual(result_exit_code({'cli_ready':False}),1)

    def test_wait_fetches_logs_only_at_completion(self):
        target=self.api._node('local')
        job={'node':'local','job_id':'e'*32,'status':'running'}
        statuses=iter(['running','running','completed'])
        modes=[]
        def read(files,node,directory,include_output=True):
            modes.append(include_output)
            return dict(job,status='completed',stdout='final output')if include_output else dict(job,status=next(statuses))
        @contextmanager
        def files(node):yield object()
        with patch.object(self.api,'_filesystem',files),patch.object(self.api,'_read_job',read),patch('execution_nodes.time.sleep'):
            result=self.api._wait_job(target,job,5)
        self.assertEqual(result['stdout'],'final output')
        self.assertEqual(modes,[False,False,False,True])

    def test_ssh_connection_reused_and_closed_at_scope_exit(self):
        events=[]
        @contextmanager
        def connect(node, trail=()):
            events.append('open');client=object()
            try:yield client
            finally:events.append('close')
        node=dict(name='linux',host='example')
        with patch.object(self.api, '_ssh_connect', connect):
            with self.api.session():
                with self.api._ssh(node) as first:pass
                with self.api.session(), self.api._ssh(node) as second:pass
                self.assertIs(first,second)
                self.assertEqual(events,['open'])
            self.assertEqual(events,['open','close'])

    def test_probe_threads_do_not_share_channels(self):
        barrier=threading.Barrier(2)
        @contextmanager
        def connect(node, trail=()):yield object()
        def read(_):
            with self.api.session(), self.api._ssh({'name':'linux','host':'example'}) as client:
                barrier.wait(timeout=3)
                return client
        with patch.object(self.api,'_ssh_connect',connect), ThreadPoolExecutor(max_workers=2)as pool:
            clients=list(pool.map(read,range(2)))
        self.assertIsNot(clients[0],clients[1])

    def test_probe_local_returns_core_environment_and_configured_programs(self):
        report = self.api.probe_nodes(['local'])
        node = report['nodes'][0]
        self.assertTrue(node['reachable'])
        self.assertEqual(node['node'], 'local')
        self.assertEqual(set(node['programs']), {'python'})
        self.assertTrue(node['programs']['python']['available'])
        self.assertTrue(node['disks'])
        self.assertNotIn('memory', node)

    def test_probe_local_with_missing_python_reports_unreachable(self):
        config = self.root / 'broken_local.toml'
        config.write_text('''[nodes.local]
transport="local"
platform="windows"
shell="powershell"
cwd="."
programs={python="nonexistent_python_binary_xyz"}
''', encoding='utf-8')
        api = ExecutionNodes(config)
        report = api.probe_nodes(['local'])
        node = report['nodes'][0]
        self.assertEqual(node['node'], 'local')
        self.assertFalse(node['reachable'])
        self.assertEqual(node['error']['status'], 'failed')
        self.assertEqual(node['error']['phase'], 'not_started')
        self.assertEqual(node['error']['error_type'], 'FileNotFoundError')
        self.assertEqual(result_exit_code(report), 1)

    def test_transfer_file_treats_omitted_and_default_ssh_port_as_same_endpoint(self):
        config = self.root / 'same_host.toml'
        config.write_text('''[nodes.a]
transport="ssh"
platform="linux"
shell="posix"
host="example.invalid"
port=22
username="dev"
cwd="/srv"
[nodes.b]
transport="ssh"
platform="linux"
shell="posix"
host="example.invalid"
username="dev"
cwd="/srv"
''', encoding='utf-8')
        api = ExecutionNodes(config)
        same_check = {'status': 'completed', 'exit_code': 0, 'stdout': 'true\n'}
        with patch.object(api, '_execute_argv', return_value=same_check) as check:
            with self.assertRaisesRegex(ValueError, 'same file'):
                api.transfer_file('a', '/srv/file.txt', 'b', '/srv/file.txt', overwrite=True)
        check.assert_called_once()


if __name__ == '__main__':
    unittest.main()
