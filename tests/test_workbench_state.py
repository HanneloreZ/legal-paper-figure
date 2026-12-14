"""Integration check for the interactive workbench using the shipped example."""
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'skills/legal-paper-figure/scripts'))
import workbench_serve as wb


class TestWorkbench(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        for key in ('ROOT', 'LAST', 'LAST_CMD', 'LAST_OVERRIDES', 'PARAMS', 'RENDER_CACHE', 'CACHE_ORDER'):
            self.addCleanup(setattr, wb, key, getattr(wb, key))
        wb.ROOT = Path(td.name).resolve()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(wb.ROOT)
        wb.PARAMS, wb.RENDER_CACHE, wb.CACHE_ORDER = {}, {}, []
        wb.LAST = wb.LAST_CMD = wb.LAST_OVERRIDES = None
        self.doc = json.loads((REPO / 'examples/sample_review_framework.json').read_text('utf-8'))
        (wb.ROOT / 'first.json').write_text(json.dumps(self.doc), encoding='utf-8')
        self.payload = {'file': 'first.json', 'tpl': 'fw:layered'}

    def request(self, path, data=None):
        raw = json.dumps(data).encode('utf-8')
        h = object.__new__(wb.Handler)
        h.server = SimpleNamespace(server_address=('127.0.0.1', 8061))
        h.path = '/api/' + path
        h.headers = {'Host': '127.0.0.1:8061', 'Content-Length': str(len(raw))}
        h.rfile = io.BytesIO(raw)

        def collect(code, body, *args, **kwargs):
            self.assertEqual(code, 200)
            if isinstance(body, bytes):
                return body
            result = json.loads(body)
            self.assertTrue(result.get('ok'), result.get('error'))
            return result

        h._send = collect
        return h.do_POST() if data is not None else h.do_GET()

    def check_downloads(self, state):
        for ext in ['svg', 'png', 'cap']:
            name = 'caption.md' if ext == 'cap' else 'framework.' + ext
            expected = (wb.ROOT / state['dir'] / name).read_bytes()
            actual = self.request('download?type=' + ext)
            with self.subTest(format=ext):
                self.assertEqual(hashlib.sha256(actual).hexdigest(), hashlib.sha256(expected).hexdigest())

    def test_numbered_download(self):
        self.check_downloads(self.request('render', dict(self.payload, fig='1')))

    def test_structure_download(self):
        (wb.ROOT / 'chart.json').write_text('original', encoding='utf-8')
        first = self.request('render', self.payload)
        self.doc['nodes'][0]['label'] = '收到书面申请'
        self.doc['title'] = '书面复核路径'
        state = self.request('structure', self.doc)
        self.assertNotEqual(state['svg'], first['svg'])
        self.check_downloads(state)
        self.assertEqual((wb.ROOT / 'chart.json').read_text('utf-8'), 'original')
        self.assertEqual(json.loads(self.request('json')['text']), self.doc)
        self.assertIn(str(wb.ROOT / wb.PARAMS['file']), wb.LAST_CMD)
        self.assertTrue(self.request('structure', self.doc)['cached'])

    def test_edits_accumulate(self):
        state = self.request('render', self.payload)
        ids = [node.get('id') for node in ET.fromstring(state['svg']).iter()
               if (node.get('id') or '').startswith('t') and node.get('id')[1:].isdigit()]
        self.assertGreaterEqual(len(ids), 2)
        for tid, label in zip(ids[:2], ['甲组', '乙组']):
            state = self.request('text-edit', {'id': tid, 'new': label})
            self.assertIn(label, state['svg'])
        self.check_downloads(state)
        self.assertTrue('甲组' in state['svg'], 'first edit lost')
        self.assertIn('乙组', state['svg'], 'second edit lost')
        # A cache hit on the original must not inherit its past edits.
        original = self.request('render', self.payload)
        self.assertTrue(original['cached'])
        edited = self.request('text-edit', {'id': ids[1], 'new': '丙组'})
        self.assertNotIn('甲组', edited['svg'])
        self.assertIn('丙组', edited['svg'])


if __name__ == '__main__':
    unittest.main()
