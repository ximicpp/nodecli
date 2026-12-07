"""Read pagination must preserve valid UTF-8 text and byte offsets."""

from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from execution_nodes import ExecutionNodes
import job_runtime
from node_files import LocalFiles


class UTF8PaginationTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        registry = Path(fixture.name) / 'registry.toml'
        registry.write_text(
            '[nodes.local]\ntransport = "local"\nplatform = "linux"\n'
            'shell = "posix"\ncwd = "."\n',
            encoding='utf-8',
        )
        self.api = ExecutionNodes(registry)

    def read_memory(self, payload, limit, offset=0):
        @contextmanager
        def memory_file(node, path, mode):
            yield BytesIO(payload)
        self.api._file = memory_file
        return self.api.read_file('local', 'memory-only.txt', offset=offset, max_bytes=limit)

    def pages(self, text, limit):
        payload = text.encode('utf-8')
        offset, parts = 0, []
        while True:
            page = self.read_memory(payload, limit, offset)
            parts.append(page['content'])
            self.assertEqual(page['bytes_read'], len(page['content'].encode('utf-8')))
            self.assertEqual(page['next_offset'], offset + page['bytes_read'])
            self.assertLessEqual(page['bytes_read'], limit + 3)
            self.assertEqual(page['has_more'], page['next_offset'] < len(payload))
            if not page['has_more']:
                break
            self.assertGreater(page['next_offset'], offset)
            offset = page['next_offset']
        self.assertEqual(''.join(parts), text)
        self.assertEqual(page['next_offset'], len(payload))

    def test_original_18kb_chinese_reproduction(self):
        self.pages('中' * 6000, 16384)

    def test_mixed_text_all_small_page_sizes(self):
        text = '\ufeffASCII-é-中文-😀\r\n尾\n' * 10
        for limit in range(1, 18):
            with self.subTest(limit=limit):
                self.pages(text, limit)

    def test_default_and_maximum_page_boundaries(self):
        text = '中' * 6000 + 'start' + 'é😀\r\n' * 6500 + 'end'
        for limit in (16384, 65536):
            with self.subTest(limit=limit):
                self.pages(text, limit)

    def test_every_split_inside_two_three_and_four_byte_characters(self):
        for char in ('é', '中', '😀'):
            for prefix in range(8):
                for limit in range(1, len(char.encode('utf-8')) + 2):
                    with self.subTest(char=char, prefix=prefix, limit=limit):
                        self.pages('a' * prefix + char + 'tail', limit)

    def test_empty_exact_eof_and_beyond_eof(self):
        for payload, offset in ((b'', 0), (b'abc', 3), (b'abc', 20)):
            with self.subTest(payload=payload, offset=offset):
                value = self.read_memory(payload, 1, offset)
                self.assertEqual((value['content'], value['bytes_read'], value['next_offset'], value['has_more']),
                                 ('', 0, offset, False))

    def test_ascii_page_size_unchanged(self):
        value = self.read_memory(b'abcdef', 3)
        self.assertEqual((value['content'], value['bytes_read'], value['next_offset'], value['has_more']),
                         ('abc', 3, 3, True))

    def test_genuinely_invalid_utf8_keeps_existing_replacement_behavior(self):
        value = self.read_memory(b'a\xffb\xe4', 10)
        self.assertEqual(value['content'], 'a\ufffdb\ufffd')
        self.assertEqual(value['next_offset'], 4)
        self.assertFalse(value['has_more'])

    def test_invalid_continuation_run_stays_bounded_and_advances(self):
        value = self.read_memory(b'\x80' * 100, 1)
        self.assertEqual(value['bytes_read'], 4)
        self.assertEqual(value['next_offset'], 4)
        self.assertTrue(value['has_more'])

    def test_job_log_pagination_preserves_utf8_across_boundaries(self):
        text = '你好世界测试中文😀\r\n尾'
        payload = text.encode('utf-8')
        with TemporaryDirectory() as directory:
            job_dir = Path(directory)
            (job_dir / 'state.json').write_text(
                json.dumps({'job_id': 'a' * 32, 'status': 'completed', 'exit_code': 0,
                            'stdout_bytes': len(payload), 'stderr_bytes': 0}),
                encoding='utf-8',
            )
            (job_dir / 'stdout.log').write_bytes(payload)
            node = self.api._node('local')
            for limit in (1, 5):
                for reader in (
                    lambda off, lim: self.api._read_job(LocalFiles(), node, str(job_dir), stdout_offset=off, max_bytes=lim),
                    lambda off, lim: job_runtime.status(job_dir, stdout_offset=off, max_bytes=lim),
                ):
                    offset, parts = 0, []
                    while True:
                        page = reader(offset, limit)
                        self.assertNotIn('\ufffd', page['stdout'])
                        parts.append(page['stdout'])
                        if not page['stdout_has_more']:
                            break
                        self.assertGreater(page['stdout_next_offset'], offset)
                        offset = page['stdout_next_offset']
                    self.assertEqual(''.join(parts), text)
                    self.assertEqual(page['stdout_next_offset'], len(payload))

            short = '你好'.encode('utf-8')
            (job_dir / 'state.json').write_text(
                json.dumps({'job_id': 'a' * 32, 'status': 'completed', 'exit_code': 0,
                            'stdout_bytes': len(short), 'stderr_bytes': 0}),
                encoding='utf-8',
            )
            (job_dir / 'stdout.log').write_bytes(short)
            for page in (
                self.api._read_job(LocalFiles(), node, str(job_dir), stdout_offset=0, max_bytes=5),
                job_runtime.status(job_dir, stdout_offset=0, max_bytes=5),
            ):
                self.assertEqual(page['stdout'], '你好')
                self.assertFalse(page['stdout_has_more'])
                self.assertFalse(page['truncated'])

    def test_save_cleans_up_temp_file_on_failure(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / 'state.json'
            with patch.object(job_runtime, 'replace_atomic', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    job_runtime.save(target, {'status': 'running'})
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
