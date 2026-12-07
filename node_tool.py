"""Command-line frontend for configured local and SSH execution nodes."""

import argparse
import json
import os
from pathlib import Path
import sys

from execution_nodes import ExecutionNodes, save_secret
from project_context import ProjectContext


def invoke(api, name, arguments, project=None):
    """All transports share project selection, virtual cwd and file semantics."""
    arguments = dict(arguments)
    project = arguments.pop('project', project)
    # A job retains its own node even if the caller switches or breaks a project binding.
    if name in ('get_job','cancel_job'):
        owner = api._job_owner(arguments['job_id'])
        selected = arguments.get('node')
        if selected is not None:
            selected = api._node(selected)['name']
            if owner and owner != selected:
                raise ValueError('Job belongs to ' + owner + ', not ' + selected)
        else:
            selected = owner or ProjectContext(api, project).node()['name']
        arguments['node'] = selected
        with api.session():
            return getattr(api,name)(**arguments)
    context = ProjectContext(api, project)
    targeted = {'run_command','run_program','read_file','write_file','file_hash',
                'start_job','get_job','cancel_job','list_jobs','context'}
    if name == 'context':
        instructions = arguments.pop('instructions', False)
        if not isinstance(instructions, bool):
            raise ValueError('instructions must be a boolean')
        result = context.describe(arguments.pop('node', None), **arguments)
        result['instructions_loaded'] = instructions
        if instructions:
            with api.session():
                result['instructions'] = api._read_instructions(result['node'], result['instruction_candidates'])
            result['cwd_verified'] = True
        return result
    if name in targeted:
        arguments['node'] = context.node(arguments.get('node'))['name']
    if name in ('run_command','run_program','start_job'):
        node = arguments['node']
        arguments['cwd'] = context.cwd(node, arguments.get('cwd'))
        if isinstance(arguments.get('argv'), list) and arguments['argv'] and isinstance(arguments['argv'][0], str):
            argv = list(arguments['argv'])
            argv[0] = context.programs.get(node, {}).get(argv[0], argv[0])
            arguments['argv'] = argv
    if name in ('read_file','write_file','file_hash'):
        arguments['path'] = context.path_for(arguments['node'], arguments['path'], arguments.pop('cwd', None))
    if name == 'transfer_file':
        for side in ('source','destination'):
            node = context.node(arguments[side+'_node'])['name']
            arguments[side+'_node'] = node
            arguments[side+'_path'] = context.path_for(node, arguments[side+'_path'])
    if name == 'probe_nodes':
        paths = {api._node(k)['name']: v for k,v in (arguments.get('paths') or {}).items()}
        for node in api.list_nodes()['nodes']:
            if node['name'] in context.roots or node['transport'] == 'local' and not context.path:
                paths.setdefault(node['name'],[context.cwd(node['name'])])
        arguments['paths'] = {k:[context.path_for(k,p)for p in v]for k,v in paths.items()}
    with api.session():
        return getattr(api,name)(**arguments)


def result_exit_code(result):
    if result.get('cli_ready') is False:
        return 1
    if result.get('status') in ('unknown','failed','timed_out'):
        return 1
    if result.get('status') == 'completed' and result.get('exit_code', 0) != 0:
        return 1
    live = result.get('live', result)
    nodes = live.get('nodes', [])
    if isinstance(nodes, list) and any(n.get('reachable') is False for n in nodes):
        return 1
    return 0


def compact_result(result, action):
    """Compact only unambiguous successful executions; retain all other results."""
    routine = {'node', 'cwd', 'status', 'exit_code', 'stdout', 'stderr', 'job_id',
               'spec_sha256', 'created_at', 'started_at', 'heartbeat_at', 'finished_at',
               'stdout_bytes', 'stderr_bytes', 'cancel_requested', 'phase', 'pid',
               'supervisor_pid', 'cancelled_verified', 'stdout_next_offset', 'stderr_next_offset',
               'stdout_has_more', 'stderr_has_more', 'job_directory', 'truncated', 'logs_capped',
               'transport', 'shell', 'elapsed_s', 'timed_out'}
    if (action not in ('program', 'run', 'run_program', 'run_command')
            or not {'node', 'cwd', 'status', 'exit_code', 'stdout'} <= result.keys()
            or result.keys() - routine or result.get('cancel_requested')
            or result.get('status') != 'completed' or result.get('exit_code') != 0
            or result.get('timed_out') or result.get('truncated') or result.get('logs_capped')
            or result.get('stdout_has_more') or result.get('stderr_has_more')):
        return result
    keep = ('node', 'cwd', 'status', 'exit_code', 'stdout', 'stderr')
    return {key: result[key] for key in keep if key in result and (key != 'stderr' or result[key])}


def render_result(result, action, json_output, compact=False):
    """Human command output stays usable in pipelines; metadata remains available."""
    if not json_output and action in ('program', 'run'):
        sys.stdout.write(result.get('stdout', ''))
        sys.stderr.write(result.get('stderr', ''))
        if result.get('status') != 'completed' or result.get('truncated'):
            metadata = {k:v for k,v in result.items() if k not in ('stdout','stderr')}
            print(json.dumps(metadata, ensure_ascii=False), file=sys.stderr)
    elif not json_output and action == 'read':
        sys.stdout.write(result['content'])
        if result.get('has_more'):
            print(json.dumps({k:v for k,v in result.items() if k != 'content'}, ensure_ascii=False), file=sys.stderr)
    else:
        value = compact_result(result, action) if compact else result
        print(json.dumps(value, ensure_ascii=False, separators=(',', ':') if compact else None))


def native_arguments(tokens, commands):
    """Allow routing options before an administrative verb without invoking it."""
    if not tokens:
        return ['--help']
    if tokens[0] in commands or tokens[0] in ('-h','--help'):
        return tokens
    value_options={'--node','--cwd','--project','--timeout','--env','--env-file',
                   '--argv-json','--argv-file','--request-id','--stdin-file'}
    flags={'--json','--compact','--stdin'}
    position=0
    while position<len(tokens):
        token=tokens[position]
        # -- explicitly selects native argv, including programs named context/read.
        if token=='--':
            break
        option, equals, _ = token.partition('=')
        if option in value_options:
            position+=1 if equals else 2
        elif token in flags:
            position+=1
        else:
            break
    if position<len(tokens) and tokens[position] in commands:
        return [tokens[position],*tokens[:position],*tokens[position+1:]]
    return ['program',*tokens]


def main(argv=None, native=False):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        'nodecli --node mac -- python demo.py; nodecli --json --node linux -- ls -lah. '
        'Commands run on the target OS; use run --command for shell syntax.'))
    parser.add_argument('--json', action='store_true', help='Structured result (default for node_tool.py)')
    parser.add_argument('--compact', action='store_true', help='Compact JSON for successful program and run results')
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("nodes")
    selection = argparse.ArgumentParser(add_help=False)
    selection.add_argument('--node', help='Node alias; optional in a bound project')
    project = argparse.ArgumentParser(add_help=False)
    project.add_argument('--project', help='Project directory or .nodes.toml (default: nearest ancestor)')
    context = commands.add_parser('context', parents=[selection, project], help='Show routing and paths without executing')
    context.add_argument('--cwd')
    context.add_argument('--instructions', action='store_true', help='Read applicable AGENTS.override.md/AGENTS.md from the selected node (32 KiB total)')
    doctor = commands.add_parser('doctor')
    doctor.add_argument('--probe', action='store_true')
    probe = commands.add_parser('probe', parents=[project])
    probe.add_argument('--nodes', nargs='+')
    probe.add_argument('--paths-file', help='UTF-8 JSON map of node IDs to disk paths')
    bootstrap = commands.add_parser('bootstrap-python', help='Install the control Python on a Windows SSH node')
    bootstrap.add_argument('--node', required=True)
    bootstrap.add_argument('--installer', required=True, help='Remote path to a verified CPython Windows installer')
    bootstrap.add_argument('--expected-sha256', required=True, help='Expected installer SHA-256')
    bootstrap.add_argument('--install-dir', required=True, help='Remote path for the per-user Python installation')
    bootstrap.add_argument('--wheel', required=True, help='Remote path to the pywin32 wheel for the selected Python')
    bootstrap.add_argument('--wheel-sha256', required=True, help='Expected pywin32 wheel SHA-256')
    call = commands.add_parser('call', parents=[project], help='Invoke the same API with a UTF-8 JSON {tool,arguments} request')
    request = call.add_mutually_exclusive_group(required=True)
    request.add_argument('--input', help='JSON request file; avoids native shell quoting')
    request.add_argument('--stdin', action='store_true', help='Read a JSON request from stdin; provide piped input')
    run = commands.add_parser("run", parents=[selection, project])
    run.add_argument("--command", required=True)
    run.add_argument("--cwd")
    run.add_argument("--env", default="{}", help="JSON object of command environment variables")
    run.add_argument("--timeout", type=float, default=60)
    run_input = run.add_mutually_exclusive_group()
    run_input.add_argument("--stdin", action="store_true", help="Read command stdin from this process's stdin")
    run_input.add_argument('--stdin-file', help='Read UTF-8 command stdin from a local file')
    for name in ('program','start'):
        command = commands.add_parser(name, parents=[selection, project])
        command.add_argument('--cwd')
        command.add_argument('--env', default='{}')
        command.add_argument('--env-file')
        program_input = command.add_mutually_exclusive_group()
        program_input.add_argument('--stdin', action='store_true')
        program_input.add_argument('--stdin-file', help='Read UTF-8 program stdin from a local file')
        if name == 'start':
            command.add_argument('--command')
            command.add_argument('--request-id')
        else: command.add_argument('--timeout', type=float, default=60)
        argv_source = command.add_mutually_exclusive_group()
        argv_source.add_argument('--argv-json')
        argv_source.add_argument('--argv-file')
        command.add_argument('argv', nargs=argparse.REMAINDER, help='Native argv after --; JSON remains available for complex quoting')
    read = commands.add_parser('read', parents=[selection, project])
    read.add_argument('--cwd')
    read.add_argument('--path', required=True)
    read.add_argument('--offset', type=int, default=0)
    read.add_argument('--max-bytes', type=int, default=16384)
    write = commands.add_parser('write', parents=[selection, project])
    write.add_argument('--cwd')
    write.add_argument('--path', required=True)
    write.add_argument('--overwrite', action='store_true')
    content = write.add_mutually_exclusive_group(required=True)
    content.add_argument('--content')
    content.add_argument('--content-file')
    content.add_argument('--stdin', action='store_true')
    copy = commands.add_parser('copy', parents=[project])
    copy.add_argument('--source-node', required=True)
    copy.add_argument('--source', required=True)
    copy.add_argument('--destination-node', required=True)
    copy.add_argument('--destination', required=True)
    copy.add_argument('--overwrite', action='store_true')
    copy.add_argument('--expected-sha256')
    hashed = commands.add_parser('hash', parents=[selection, project])
    hashed.add_argument('--cwd')
    hashed.add_argument('--path', required=True)
    for name in ('job','cancel','jobs'):
        job = commands.add_parser(name, parents=[selection, project])
        if name == 'jobs': job.add_argument('--limit', type=int, default=20)
        else: job.add_argument('--job-id', required=True)
        if name == 'job':
            job.add_argument('--stdout-offset', type=int, default=0)
            job.add_argument('--stderr-offset', type=int, default=0)
            job.add_argument('--max-bytes', type=int, default=65536)
    secret = commands.add_parser("secret-set")
    secret.add_argument("name")
    secret.add_argument("--from-env", required=True)
    for command_parser in commands.choices.values():
        # Keep a leading --json true even if it is not repeated after the subcommand.
        command_parser.add_argument('--json', action='store_true', default=argparse.SUPPRESS,
                                    help='Return structured JSON; place before the target program')
        command_parser.add_argument('--compact', action='store_true', default=argparse.SUPPRESS,
                                    help='Compact JSON for successful program and run results')
    tokens = list(sys.argv[1:] if argv is None else argv)
    prefix = []
    while tokens and tokens[0] in ('--json', '--compact'):
        prefix.append(tokens.pop(0))
    if native:
        tokens = native_arguments(tokens, commands.choices)
    args = parser.parse_args(prefix + tokens)
    if args.action == "secret-set":
        save_secret(args.name, os.environ.get(args.from_env, ""))
        print(json.dumps({"saved": True, "credential": args.name, "storage": "Windows current-user DPAPI"}))
        return 0
    api = ExecutionNodes()
    def execute(name, arguments):
        return invoke(api, name, arguments, getattr(args, 'project', None))
    if args.action == "nodes":
        result = api.list_nodes()
    elif args.action == 'doctor': result = api.doctor(args.probe)
    elif args.action == 'context': result = execute('context', {'node':args.node,'cwd':args.cwd,'instructions':args.instructions})
    elif args.action == 'probe':
        paths = json.loads(Path(args.paths_file).read_text(encoding='utf-8-sig')) if args.paths_file else None
        result = execute('probe_nodes',{'nodes':args.nodes,'paths':paths})
    elif args.action == 'bootstrap-python':
        with api.session():
            result = api.bootstrap_windows_python(args.node, args.installer, args.expected_sha256,
                                                  args.install_dir, args.wheel, args.wheel_sha256)
    elif args.action == 'call':
        raw_request = sys.stdin.read() if args.stdin else Path(args.input).read_text(encoding='utf-8-sig')
        if not raw_request.strip().lstrip('\ufeff').strip():
            source = 'stdin' if args.stdin else 'request file'
            raise json.JSONDecodeError('Empty JSON request from ' + source + '; pipe a JSON request to nodecli call --stdin or use nodecli call --input request.json', raw_request, 0)
        request = json.loads(raw_request.lstrip('\ufeff'))
        allowed = {'list_nodes','doctor','probe_nodes','run_command','run_program','read_file','write_file',
                   'transfer_file','file_hash','start_job','get_job','cancel_job','list_jobs','context'}
        name, arguments = request['tool'], request.get('arguments',{})
        if name not in allowed: raise ValueError('Unknown public tool: ' + str(name))
        result = execute(name,arguments)
    elif args.action == 'run':
        if args.stdin_file:
            with Path(args.stdin_file).open('r', encoding='utf-8', newline='') as source: data = source.read()
        else: data = sys.stdin.read() if args.stdin else ''
        result = execute('run_command',dict(node=args.node,command=args.command,cwd=args.cwd,env=json.loads(args.env),
                        stdin=data,timeout_s=args.timeout))
    elif args.action in ('program','start'):
        if args.argv and (args.argv_file or args.argv_json):
            raise ValueError('Use either native argv after -- or a JSON argv source')
        if args.argv:
            arguments = args.argv[1:] if args.argv[0]=='--' else args.argv
        elif args.argv_file:
            arguments = json.loads(Path(args.argv_file).read_text(encoding='utf-8-sig'))
        else:
            arguments = json.loads(args.argv_json) if args.argv_json else None
        environment = json.loads(Path(args.env_file).read_text(encoding='utf-8-sig')) if args.env_file else json.loads(args.env)
        if args.stdin_file:
            with Path(args.stdin_file).open('r', encoding='utf-8', newline='') as source: data = source.read()
        else: data = sys.stdin.read() if args.stdin else ''
        common=dict(node=args.node,argv=arguments,cwd=args.cwd,env=environment,stdin=data)
        if args.action == 'program': result = execute('run_program',dict(common,timeout_s=args.timeout))
        else: result = execute('start_job',dict(common,command=args.command,request_id=args.request_id))
    elif args.action == 'read': result = execute('read_file',dict(node=args.node,path=args.path,cwd=args.cwd,offset=args.offset,max_bytes=args.max_bytes))
    elif args.action == 'write':
        if args.content_file:
            with Path(args.content_file).open('r', encoding='utf-8', newline='') as source:
                content = source.read()
        else:
            content = sys.stdin.read() if args.stdin else args.content
        result = execute('write_file',dict(node=args.node,path=args.path,cwd=args.cwd,content=content,overwrite=args.overwrite))
    elif args.action == 'copy': result = execute('transfer_file',dict(source_node=args.source_node,source_path=args.source,
        destination_node=args.destination_node,destination_path=args.destination,overwrite=args.overwrite,expected_sha256=args.expected_sha256))
    elif args.action == 'hash': result = execute('file_hash',dict(node=args.node,path=args.path,cwd=args.cwd))
    elif args.action == 'job': result = execute('get_job',dict(node=args.node,job_id=args.job_id,stdout_offset=args.stdout_offset,stderr_offset=args.stderr_offset,max_bytes=args.max_bytes))
    elif args.action == 'cancel': result = execute('cancel_job',dict(node=args.node,job_id=args.job_id))
    elif args.action == 'jobs': result = execute('list_jobs',dict(node=args.node,limit=args.limit))
    render_result(result, name if args.action == 'call' else args.action,
                  args.json or args.compact or not native, args.compact)
    if native and args.action in ('program','run') and result.get('status') == 'completed':
        return result.get('exit_code') if isinstance(result.get('exit_code'), int) else 1
    return result_exit_code(result)


def entrypoint(native=False):
    sys.stdout.reconfigure(encoding="utf-8", newline='')
    sys.stderr.reconfigure(encoding='utf-8', newline='')
    sys.stdin.reconfigure(encoding='utf-8', newline='')
    try:
        return main(native=native)
    except KeyboardInterrupt:
        print('Interrupted; an active remote job may continue. Use nodecli jobs/job/cancel to inspect it.', file=sys.stderr)
        return 130
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(entrypoint())
