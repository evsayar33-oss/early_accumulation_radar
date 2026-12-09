import hashlib
import json
from unittest.mock import patch
from pathlib import Path
import tempfile
import unittest

from research_v4.v18_archive_cache import groups, import_cache, stage_cache, remote_receipts, GROUP_SHARDS, MAX_GROUPS


def rows(n):
    return [{'name': f'ledger-{i:06d}.jsonl', 'bytes': len(str(i)),
             'sha256': hashlib.sha256(str(i).encode()).hexdigest()}
            for i in range(n)]


class ArchiveCacheTests(unittest.TestCase):
    def test_complete_groups_stable_and_bounded(self):
        first = groups(rows(GROUP_SHARDS + 1))
        self.assertEqual(first, groups(rows(2 * GROUP_SHARDS - 1)))
        self.assertEqual(first[0], groups(rows(2 * GROUP_SHARDS))[0])
        many = groups(rows(GROUP_SHARDS * (MAX_GROUPS + 5)))
        self.assertEqual(len(many), MAX_GROUPS)
        self.assertEqual(sum(len(g['rows']) for g in many), GROUP_SHARDS * MAX_GROUPS)
        changed = rows(GROUP_SHARDS)
        changed[0]['sha256'] = '0' * 64
        self.assertNotEqual(first[0]['key'], groups(changed)[0]['key'])

    def test_verified_reuse_and_corrupt_cache_fallback(self):
        selected = groups(rows(GROUP_SHARDS))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, buckets, target = root / 'source', root / 'buckets', root / 'target'
            source.mkdir()
            for i, row in enumerate(selected[0]['rows']):
                (source / row['name']).write_text(str(i))
            stage_cache(selected, buckets, source)
            group = buckets / selected[0]['key']
            # Replace one local cache entry, not the original hard-linked source.
            bad = group / selected[0]['rows'][0]['name']
            bad.unlink()
            bad.write_text('x')
            report = import_cache(selected, buckets, target, {r['name'] for r in selected[0]['rows']})
            self.assertEqual(report['reused_shards'], GROUP_SHARDS - 1)
            self.assertEqual(report['invalid_or_unusable'], 1)
            self.assertFalse((target / bad.name).exists())
            self.assertEqual((source / bad.name).read_text(), '0')
            with self.assertRaises(ValueError):
                stage_cache(selected, buckets, target)

    def test_remote_digest_required_and_missing_remote_falls_back(self):
        selected = groups(rows(GROUP_SHARDS))
        for r in selected[0]['rows']:
            r['asset'] = r['name']
        r = selected[0]['rows'][0]
        asset = {'name': r['asset'], 'state': 'uploaded', 'size': r['bytes'],
                 'digest': 'sha256:' + r['sha256']}
        from types import SimpleNamespace
        def response(payload):
            return SimpleNamespace(stdout=json.dumps(payload))
        with patch('research_v4.v18_archive_cache.subprocess.run',
                   side_effect=[response({'id': 1}), response([[asset]])]):
            self.assertEqual(remote_receipts(selected, 'owner/repo'), {r['name']})
        asset['digest'] = None
        with patch('research_v4.v18_archive_cache.subprocess.run',
                   side_effect=[response({'id': 1}), response([[asset]])]):
            self.assertEqual(remote_receipts(selected, 'owner/repo'), set())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            for i, row in enumerate(selected[0]['rows']):
                (source / row['name']).write_text(str(i))
            stage_cache(selected, root / 'buckets', source)
            self.assertEqual(import_cache(selected, root / 'buckets', root / 'target', set())['reused_shards'], 0)

    def test_empty_and_symlink_cache(self):
        self.assertEqual(groups(rows(GROUP_SHARDS - 1)), [])
        selected = groups(rows(GROUP_SHARDS))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            buckets = root / 'buckets'
            directory = buckets / selected[0]['key']
            directory.mkdir(parents=True)
            outside = root / 'outside'
            outside.write_text('0')
            (directory / selected[0]['rows'][0]['name']).symlink_to(outside)
            report = import_cache(selected, buckets, root / 'target', {r['name'] for r in selected[0]['rows']})
            self.assertEqual(report['reused_shards'], 0)
            self.assertEqual(outside.read_text(), '0')


if __name__ == '__main__':
    unittest.main()
