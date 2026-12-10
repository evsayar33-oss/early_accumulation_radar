import json
from pathlib import Path
import tempfile
import unittest
from research_v4 import v18_replay_receipt as r


class ReplayReceiptTests(unittest.TestCase):
    def test_exact_prefix_survives_append_but_not_rewrite_or_version_change(self):
        with tempfile.TemporaryDirectory() as d:
            a = [{'sha256':'a'}, {'sha256':'b'}]
            tail = {'sha256':'tail', 'scan_utc_ms':42}
            p = r.proof(a, tail, 5, 'v1')
            r.write(d, p)
            self.assertEqual(r.load(d, a+[{'sha256':'c'}], 'v1', lambda n:tail), p)
            self.assertIsNone(r.load(d, [{'sha256':'x'},a[1]], 'v1', lambda n:tail))
            self.assertIsNone(r.load(d, a, 'v2', lambda n:tail))
            self.assertIsNone(r.load(d, a, 'v1', lambda n:{**tail,'sha256':'wrong'}))
            self.assertIsNone(r.load(d, a[:1], 'v1', lambda n:tail))

    def test_missing_corrupt_oversize_receipt_is_not_authority(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/r.NAME
            for content in (None, b'{', b'x'*4097, b'[]', b'{"shards":true}'):
                if content is not None:path.write_bytes(content)
                self.assertIsNone(r.load(d,[{}],'v1',lambda n:{}))

    def test_bad_count_and_unknown_fields_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            rows=[{'sha256':'a'}];tail={'sha256':'tail','scan_utc_ms':1}
            p=r.proof(rows,tail,1,'v1')
            for change in ({'batches':0},{'batches':True},{'extra':1},{'shards':False}):
                r.write(d,{**p,**change})
                self.assertIsNone(r.load(d,rows,'v1',lambda n:tail))

if __name__ == '__main__':unittest.main()
