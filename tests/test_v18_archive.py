import os
import random
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from research_v4 import v18_archive as archive, v18_adaptive as adaptive


class Store:
    def __init__(self, root): self.root = root
    def exists(self): return self.root.exists()
    def ensure(self): self.root.mkdir(exist_ok=True)
    def save(self, path, row, dest):
        shutil.copyfile(path, self.root / row["asset"])
        self.download(row, dest)
    def download(self, row, dest):
        shutil.copyfile(self.root / row["asset"], dest)
        archive.verify(dest, row)


class ArchiveTests(unittest.TestCase):
    def test_lossless_cross_fragment_rotation_and_append(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=False), patch.object(adaptive,"MAX_SHARD_BYTES",1600):
            root=Path(tmp)/"ledger"; cache=Path(tmp)/"cache"; store=Store(Path(tmp)/"release")
            rng=random.Random(44)
            raw="".join(chr(rng.randrange(32,126)) for _ in range(5000))
            adaptive.append_batch(root,[],{"observed_ms":1,"payload":raw})
            old=adaptive.read_state(root)
            self.assertGreater(len(list(root.glob("ledger-*"))),2)
            moved=archive.prepare(root,cache,store,threshold=1)
            self.assertGreater(moved,0)
            self.assertEqual(adaptive.read_state(root),old)
            adaptive.append_batch(root,old,{"observed_ms":2,"payload":raw[::-1]})
            after=adaptive.read_state(root)
            self.assertEqual(after[0],old[0])
            self.assertEqual(after[1]["payload"],raw[::-1])
            # New runner hydrates only from remote content-addressed assets.
            new_cache=Path(tmp)/"fresh"
            archive.prepare(root,new_cache,store,threshold=1)
            self.assertEqual(adaptive.read_state(root),after)
            (new_cache/"ledger-000000.jsonl").write_text("corrupt")
            with self.assertRaisesRegex(ValueError,"SHARD_INTEGRITY"):
                adaptive.read_state(root)

    def test_publish_seals_even_single_shard_and_next_runner_can_append(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=False):
            root = Path(tmp) / "ledger"
            store = Store(Path(tmp) / "release")
            cache = Path(tmp) / "cache"
            adaptive.append_batch(root, [], {"observed_ms": 1, "payload": "original"})
            first = adaptive.read_state(root)
            self.assertEqual(archive.prepare(root, cache, store, seal_all=True), 1)
            self.assertEqual(list(root.glob("ledger-*.jsonl")), [])

            fresh_cache = Path(tmp) / "runner-2"
            self.assertEqual(archive.prepare(root, fresh_cache, store), 0)
            self.assertEqual(adaptive.read_state(root), first)
            adaptive.append_batch(root, first, {"observed_ms": 2, "payload": "next"})
            self.assertTrue((root / "ledger-000001.jsonl").exists())
            second = adaptive.read_state(root)
            self.assertEqual(archive.prepare(root, fresh_cache, store, seal_all=True), 1)
            self.assertEqual(list(root.glob("ledger-*.jsonl")), [])
            archive.prepare(root, Path(tmp) / "runner-3", store)
            self.assertEqual(adaptive.read_state(root), second)

    def test_failed_upload_preserves_active(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{},clear=False),patch.object(adaptive,"MAX_SHARD_BYTES",1500):
            root=Path(tmp)/"ledger"; cache=Path(tmp)/"cache"; store=Store(Path(tmp)/"release")
            rng=random.Random(1)
            adaptive.append_batch(root,[],{"observed_ms":1,"payload":"".join(chr(rng.randrange(32,126)) for _ in range(6000))})
            old={x.name:x.read_bytes() for x in root.iterdir()}
            with patch.object(store,"save",side_effect=RuntimeError("remote unavailable")):
                with self.assertRaises(RuntimeError):archive.prepare(root,cache,store,seal_all=True)
            self.assertEqual(old,{x.name:x.read_bytes() for x in root.iterdir()})

if __name__=="__main__":unittest.main()
