"""The global CLI is a deterministic adapter, not another shell rewriter."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from node_tool import main


class TerminalCLITests(unittest.TestCase):
    def run_cli(self, arguments, result, native=True):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch('node_tool.invoke', return_value=result) as invoke, contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(arguments, native=native)
        return code, stdout.getvalue(), stderr.getvalue(), invoke

    def test_implicit_program_preserves_argv(self):
        marker='中文 "quotes" $literal; & | %PATH% space'
        result={'status':'completed','exit_code':0,'stdout':marker+'\n','stderr':''}
        code, output, error, call=self.run_cli(['--node','mac','--','python','-c','print(1+2)',marker],result)
        self.assertEqual((code,output,error),(0,marker+'\n',''))
        self.assertEqual(call.call_args.args[1],'run_program')
        self.assertEqual(call.call_args.args[2]['argv'],['python','-c','print(1+2)',marker])
        self.assertEqual(call.call_args.args[2]['node'],'mac')

    def test_program_without_separator_and_bound_node(self):
        _, _, _, call=self.run_cli(['python','-m','pytest'],{'status':'completed','exit_code':0})
        self.assertIsNone(call.call_args.args[2]['node'])
        self.assertEqual(call.call_args.args[2]['argv'],['python','-m','pytest'])

    def test_programs_own_wrapper_looking_flags_are_not_consumed(self):
        _, _, _, call=self.run_cli(['--node','linux','--','tool','--json','--node','other'],{'status':'completed','exit_code':0})
        self.assertEqual(call.call_args.args[2]['argv'],['tool','--json','--node','other'])

    def test_json_output_is_explicit_for_native_entry(self):
        value={'node':'mac-mini','status':'completed','exit_code':0,'stdout':'3\n'}
        code, output, error, _=self.run_cli(['--json','--node','mac','--','python','demo.py'],value)
        self.assertEqual(json.loads(output),value)
        self.assertEqual((code,error),(0,''))

    def test_json_after_node_options_is_supported(self):
        value={'status':'completed','exit_code':0,'stdout':'3\n'}
        code,output,_,call=self.run_cli(['--node','mac','--json','--','python','demo.py'],value)
        self.assertEqual(json.loads(output),value)
        self.assertEqual(code,0)
        self.assertEqual(call.call_args.args[2]['argv'],['python','demo.py'])

    def test_json_after_context_and_instruction_flag(self):
        value={'node':'mac-mini','instructions':[]}
        _,output,_,call=self.run_cli(['context','--node','mac','--instructions','--json'],value)
        self.assertEqual(json.loads(output),value)
        self.assertTrue(call.call_args.args[2]['instructions'])

    def test_routing_options_before_context_do_not_launch_context_as_a_program(self):
        value={'node':'mac-mini','instructions':[]}
        _,output,_,call=self.run_cli(['--json','--node','mac','--cwd','/work','context','--instructions'],value)
        self.assertEqual(json.loads(output),value)
        self.assertEqual(call.call_args.args[1],'context')
        self.assertEqual(call.call_args.args[2],{'node':'mac','cwd':'/work','instructions':True})

    def test_equals_options_before_context(self):
        _,_,_,call=self.run_cli(['--node=linux','--cwd=/work','context','--instructions','--json'],{'node':'remote-a'})
        self.assertEqual(call.call_args.args[1],'context')
        self.assertEqual(call.call_args.args[2]['cwd'],'/work')

    def test_routing_options_before_file_verb(self):
        _,_,_,call=self.run_cli(['--node','mac','--cwd','/work','read','--path','a.txt'],{'content':'test'})
        self.assertEqual(call.call_args.args[1],'read_file')
        self.assertEqual(call.call_args.args[2]['cwd'],'/work')

    def test_separator_preserves_native_program_named_context(self):
        _,_,_,call=self.run_cli(['--node','mac','--','context','--instructions'],{'status':'completed','exit_code':0})
        self.assertEqual(call.call_args.args[1],'run_program')
        self.assertEqual(call.call_args.args[2]['argv'],['context','--instructions'])

    def test_native_program_argument_named_context_is_not_reordered(self):
        _,_,_,call=self.run_cli(['--node','mac','--','python','context'],{'status':'completed','exit_code':0})
        self.assertEqual(call.call_args.args[2]['argv'],['python','context'])

    def test_leading_json_is_not_reset_by_subcommand_defaults(self):
        value={'status':'completed','exit_code':0,'stdout':'3\n'}
        _,output,_,_=self.run_cli(['--json','program','--node','local','--','python','demo.py'],value)
        self.assertEqual(json.loads(output),value)

    def test_actual_program_exit_code_and_stderr(self):
        value={'status':'completed','exit_code':7,'stdout':'','stderr':'failed\r\n'}
        code, output, error, _=self.run_cli(['--node','local','--','python','demo.py'],value)
        self.assertEqual((code,output,error),(7,'','failed\r\n'))

    def test_original_json_entry_remains_compatible(self):
        value={'status':'completed','exit_code':7,'stdout':'','stderr':'failed'}
        code, output, error, _=self.run_cli(['program','--node','local','--','python','demo.py'],value,native=False)
        self.assertEqual(code,1)
        self.assertEqual(json.loads(output),value)
        self.assertEqual(error,'')

    def test_shell_command_text_is_not_translated(self):
        command='ls -lah | head -5'
        _, output, _, call=self.run_cli(['run','--node','mac','--command',command],{'status':'completed','exit_code':0,'stdout':'listing\n'})
        self.assertEqual(output,'listing\n')
        self.assertEqual(call.call_args.args[1],'run_command')
        self.assertEqual(call.call_args.args[2]['command'],command)

    def test_unknown_execution_keeps_job_id_on_stderr(self):
        value={'status':'unknown','job_id':'a'*32,'node':'mac-mini','stdout':'partial','stderr':''}
        code, output, error, _=self.run_cli(['--node','mac','--','python','demo.py'],value)
        self.assertEqual((code,output),(1,'partial'))
        self.assertEqual(json.loads(error)['job_id'],'a'*32)

    def test_output_limit_is_not_hidden(self):
        value={'status':'completed','exit_code':0,'stdout':'partial','truncated':True,'job_id':'b'*32}
        _, output, error, _=self.run_cli(['--node','linux','--','tool'],value)
        self.assertEqual(output,'partial')
        self.assertTrue(json.loads(error)['truncated'])

    def test_read_preserves_exact_content(self):
        _, output, error, _=self.run_cli(['read','--node','mac','--path','a.txt'],{'content':'hello\r\n','has_more':False})
        self.assertEqual((output,error),('hello\r\n',''))

    def test_partial_file_read_keeps_pagination_metadata(self):
        _, output, error, _=self.run_cli(['read','--node','mac','--path','a.txt'],{'content':'partial','has_more':True,'next_offset':7})
        self.assertEqual(output,'partial')
        self.assertEqual(json.loads(error)['next_offset'],7)

    def test_job_query_remains_structured(self):
        value={'status':'running','job_id':'c'*32,'stdout':'partial'}
        _, output, _, _=self.run_cli(['job','--job-id','c'*32],value)
        self.assertEqual(json.loads(output),value)

    def test_compact_success_and_argument_positions(self):
        value={'node':'mac-mini','cwd':'/tmp','status':'completed','exit_code':0,
               'stdout':'3\n','stderr':'','job_id':'a'*32,'elapsed_s':1.2}
        for args in (['--json','--compact','--node','mac','--','python','demo.py'],
                     ['--node','mac','--compact','--','python','demo.py'],
                     ['program','--compact','--node','mac','--','python','demo.py']):
            code,output,_,_=self.run_cli(args,value)
            self.assertEqual(code,0)
            self.assertEqual(json.loads(output),{k:value[k] for k in ('node','cwd','status','exit_code','stdout')})

    def test_compact_preserves_abnormal_results_and_pagination(self):
        for extra in ({'status':'unknown','exit_code':None}, {'exit_code':7},
                      {'truncated':True,'stdout_has_more':True,'stdout_next_offset':5},
                      {'logs_capped':True}, {'timed_out':True}):
            value={'node':'remote-a','cwd':'/tmp','status':'completed','exit_code':0,
                   'stdout':'data','job_id':'a'*32,'message':'diagnostic'}
            value.update(extra)
            _,output,_,_=self.run_cli(['--compact','--node','linux','--','tool'],value)
            self.assertEqual(json.loads(output),value)

    def test_compact_retains_nonempty_stderr_and_does_not_trim_context(self):
        value={'node':'local','cwd':'x','status':'completed','exit_code':0,'stdout':'ok','stderr':'warning'}
        _,output,_,_=self.run_cli(['--compact','--','tool'],value)
        self.assertEqual(json.loads(output),value)
        context={'node':'local','instructions':['rule'], 'project_default_node':'local'}
        _,output,_,_=self.run_cli(['--compact','context','--instructions'],context)
        self.assertEqual(json.loads(output),context)

    def test_compact_after_separator_belongs_to_program(self):
        _,_,_,call=self.run_cli(['--','tool','--compact'],{'status':'completed','exit_code':0})
        self.assertEqual(call.call_args.args[2]['argv'],['tool','--compact'])

    def test_program_and_shell_can_read_utf8_stdin_file_without_shell_quoting(self):
        script='print("中文 \\\"quotes\\\"")\r\nprint(2)\n'
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'input.txt'
            path.write_bytes(script.encode('utf-8'))
            for args in (['--node','mac','--stdin-file',str(path),'--','python','-'],
                         ['run','--node','linux','--stdin-file',str(path),'--command','python3 -'],
                         ['start','--node','mac','--stdin-file',str(path),'--','python','-']):
                _,_,_,call=self.run_cli(args,{'status':'completed','exit_code':0})
                self.assertEqual(call.call_args.args[2]['stdin'],script)

    def test_empty_call_input_has_actionable_json_error(self):
        with patch('sys.stdin',io.StringIO(' \n')):
            with self.assertRaises(json.JSONDecodeError) as error:
                main(['call','--stdin'],native=True)
        self.assertIn('Empty JSON request from stdin',str(error.exception))
        self.assertIn('call --input request.json',str(error.exception))

    def test_call_stdin_accepts_bom_and_valid_request(self):
        with patch('sys.stdin',io.StringIO('\ufeff'+json.dumps({'tool':'run_program','arguments':{'argv':['python','-V']}}))):
            _,_,_,call=self.run_cli(['--compact','call','--stdin'],{'status':'completed','exit_code':0})
        self.assertEqual(call.call_args.args[1],'run_program')
        self.assertEqual(call.call_args.args[2]['argv'],['python','-V'])

    def test_write_content_file_preserves_crlf_and_bom(self):
        payload='\ufeffline1\r\nline2\r\n'
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'input.txt'
            path.write_bytes(payload.encode('utf-8'))
            _,_,_,call=self.run_cli(['write','--node','local','--path','out.txt','--content-file',str(path)],{'verified':True})
        self.assertEqual(call.call_args.args[1],'write_file')
        self.assertEqual(call.call_args.args[2]['content'],payload)


if __name__=='__main__':unittest.main()
