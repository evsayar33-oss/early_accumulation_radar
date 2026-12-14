import json
import os
import subprocess
import random
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from research_v4 import v18_archive as archive, v18_adaptive as adaptive


class Store(archive.ReleaseStore):
    """Real transport verification, local emulation of immutable gh assets only."""
    def __init__(self, root): self.root = root
    def gh(self, action, tag, *args, check=True):
        release=self.root/tag
        if action=='view':status=0 if release.is_dir() else 1
        elif action=='create':release.mkdir(parents=True,exist_ok=True);status=0
        elif action=='upload':
            src=Path(args[0]);target=release/src.name
            status=1 if target.exists() else 0
            if not status:shutil.copyfile(src,target)
        elif action=='download':
            src=release/args[args.index('--pattern')+1]
            status=0 if src.is_file() else 1
            if not status:shutil.copyfile(src,Path(args[args.index('--dir')+1])/src.name)
        else:raise AssertionError(action)
        if status and check:raise subprocess.CalledProcessError(status,action)
        return subprocess.CompletedProcess(action,status)
    def ensure(self, tag=archive.TAG):
        with patch.dict(os.environ,{'GITHUB_SHA':'a'*40}):super().ensure(tag)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        capacity = patch.object(archive.shutil, "disk_usage",
                                return_value=SimpleNamespace(total=16 * archive.GIB, free=14 * archive.GIB))
        capacity.start()
        self.addCleanup(capacity.stop)

    def test_cold_archive_selects_sparse_before_disk_pressure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"ledger-000002.jsonl").write_bytes(b"active")
            rows=[{"bytes": archive.MAX_SHARD} for _ in range(512)]
            with patch.object(archive,"manifest",return_value=rows):
                with patch.object(archive.shutil,"disk_usage",return_value=SimpleNamespace(total=16*archive.GIB,free=14*archive.GIB)):
                    self.assertFalse(archive.sparse_required(root,root))
                with patch.object(archive.shutil,"disk_usage",return_value=SimpleNamespace(total=16*archive.GIB,free=6*archive.GIB)):
                    self.assertTrue(archive.sparse_required(root,root))
            self.assertEqual((root/"ledger-000002.jsonl").read_bytes(),b"active")

    def test_rotation_rolls_back_when_physical_verification_fails(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=False):
            root=Path(tmp)/"ledger";cache=Path(tmp)/"cache";store=Store(Path(tmp)/"release")
            adaptive.append_batch(root,[],{"observed_ms":1,"payload":"old"})
            original={p.name:p.read_bytes() for p in root.iterdir()}
            real=archive.combined_files
            calls=0
            def fail_after(*a,**kw):
                nonlocal calls
                calls+=1
                if calls==2:raise ValueError("simulated post-rotation integrity failure")
                return real(*a,**kw)
            with patch.object(archive,"combined_files",side_effect=fail_after):
                with self.assertRaisesRegex(ValueError,"post-rotation"):
                    archive.prepare(root,cache,store,seal_all=True)
            self.assertEqual(original,{p.name:p.read_bytes() for p in root.iterdir()})
            self.assertEqual(archive.prepare(root,cache,store,seal_all=True),1)

    def test_hydration_repairs_only_damaged_scratch_and_preserves_order(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=False), patch.object(adaptive,"MAX_SHARD_BYTES",1500):
            root=Path(tmp)/"ledger";cache=Path(tmp)/"cache";store=Store(Path(tmp)/"release")
            rng=random.Random(55)
            payload="".join(chr(rng.randrange(32,126)) for _ in range(7000))
            adaptive.append_batch(root,[],{"observed_ms":1,"payload":payload})
            original=adaptive.read_state(root)
            archive.prepare(root,cache,store,seal_all=True)
            rows=archive.manifest(root)
            self.assertGreater(len(rows),4)
            fresh=Path(tmp)/"fresh"
            with patch.object(store,"download",wraps=store.download) as download:
                archive.prepare(root,fresh,store)
                self.assertEqual(download.call_count,len(rows))
            self.assertEqual(adaptive.read_state(root),original)
            (fresh/rows[2]["name"]).write_bytes(b"damaged scratch")
            with patch.object(store,"download",wraps=store.download) as download:
                archive.prepare(root,fresh,store)
                self.assertEqual(download.call_count,1)
            self.assertEqual(adaptive.read_state(root),original)

    def test_low_disk_preserves_active_shards(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=False):
            root = Path(tmp) / "ledger"
            adaptive.append_batch(root, [], {"observed_ms": 1, "payload": "original"})
            before = {path.name: path.read_bytes() for path in root.iterdir()}
            store = Store(Path(tmp) / "release")
            disk = SimpleNamespace(total=16 * archive.GIB, free=archive.GIB)
            with patch.object(archive.shutil, "disk_usage", return_value=disk), patch.object(store, "save") as save:
                with self.assertRaisesRegex(ValueError, "V18_ARCHIVE_MEASURED_DISK_CAPACITY"):
                    archive.prepare(root, Path(tmp) / "cache", store, seal_all=True)
            save.assert_not_called()
            self.assertEqual(before, {path.name: path.read_bytes() for path in root.iterdir()})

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

    def test_legacy_and_segmented_gzip_hashes_and_tamper(self):
        # Exercise the historical gzip format regardless of production codec flags.
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{"V18_ZSTD_WRITE":"0","V18_ZSTD_DENSE_WRITE":"0"},clear=False), patch.object(archive,'SHARDS_PER_RELEASE',1):
            root=Path(tmp)/'ledger';cache=Path(tmp)/'cache';store=Store(Path(tmp)/'release')
            adaptive.append_batch(root,[],{'observed_ms':1,'payload':'legacy'})
            old=adaptive.read_state(root);p=root/'ledger-000000.jsonl';h=archive.sha(p)
            row=dict(name=p.name,sha256=h,bytes=p.stat().st_size,asset=f'v18-shard-000000-{h}.jsonl')
            store.ensure();shutil.copyfile(p,store.root/archive.TAG/row['asset']);p.unlink()
            (root/archive.MANIFEST).write_text(json.dumps({'schema':'EAR.v18.archive.v1','shards':[row]}))
            archive.prepare(root,cache,store)
            adaptive.append_batch(root,old,{'observed_ms':2,'payload':'new'*2000})
            expected=adaptive.read_state(root)
            self.assertEqual(list(adaptive.iter_state(root)),expected)
            archive.prepare(root,cache,store,seal_all=True)
            rows=archive.manifest(root);self.assertEqual(rows[0],row)
            newer=rows[1];self.assertEqual(newer['encoding'],'gzip')
            self.assertEqual(archive.tag_for(newer),archive.TAG+'-000001')
            archive.prepare(root,Path(tmp)/'fresh',store)
            self.assertEqual(adaptive.read_state(root),expected)
            target=store.root/archive.tag_for(newer)/newer['asset']
            target.write_bytes(b'changed transport')
            bad=Path(tmp)/'bad';bad.mkdir()
            with self.assertRaisesRegex(ValueError,'TRANSPORT_INTEGRITY'):
                store.download(newer,bad/newer['name'])
            self.assertFalse((bad/newer['name']).exists())

    def test_spill_and_streaming_cross_legacy_replay_limit(self):
        from research_v4 import v18_history
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=False):
            root=Path(tmp)/'ledger';cache=Path(tmp)/'cache';store=Store(Path(tmp)/'release')
            rng=random.Random(44)
            sample=''.join(chr(rng.randrange(32,126)) for _ in range(5000))
            base={'schema':adaptive.VERSION,'cursor':0,'observations':[],'settlements':[],
                  'attempts':[],'locks':[],'decisions':[],'payload':sample}
            adaptive.append_batch(root,[],{**base,'observed_ms':1})
            old=adaptive.read_state(root)
            with patch.object(archive,'MAX_REPLAY',100):
                with self.assertRaisesRegex(ValueError,'REPLAY_CAPACITY'):
                    adaptive.read_state(root)
                self.assertEqual(archive.prepare(root,cache,store,seal_all=True),1)
                with v18_history.verified_history(adaptive.iter_state(root),memory_budget=1) as history:
                    self.assertIsNotNone(history.db)
                    self.assertEqual(list(history),old)
                    self.assertEqual(list(reversed(history)),old[::-1])
                    self.assertEqual(adaptive.restore(history),adaptive.restore(old))
                    self.assertEqual(history[-1],old[-1])
                    spill=history.path
                    adaptive.append_batch(root,history,{**base,'observed_ms':2,'cursor':1})
                self.assertFalse(spill.exists())
                archive.prepare(root,Path(tmp)/'fresh',store,seal_all=True)
                actual=list(adaptive.iter_state(root))
                self.assertEqual(actual[0],old[0])
                self.assertEqual(actual[1]['payload'],sample)
                self.assertEqual(actual[1]['cursor'],1)

    def test_measured_memory_prevents_unbounded_decompression(self):
        from research_v4 import v18_history
        import zlib
        with patch.object(v18_history,'available_memory',return_value=40*1024*1024):
            self.assertEqual(v18_history.decode(zlib.compress(b'test')),b'test')
            with self.assertRaisesRegex(ValueError,'MEASURED_BATCH_CAPACITY'):
                v18_history.decode(zlib.compress(b'x'*(9*1024*1024)))

    def test_sparse_replay_and_rotation_preserve_all_history(self):
        from research_v4 import v18_history,v18_replay
        from radar.ledger import digest
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{},clear=False):
            root=Path(tmp)/"ledger";cache=Path(tmp)/"cache";store=Store(Path(tmp)/"release")
            store.repo="owner/repo"
            adaptive.append_batch(root,[],{"observed_ms":1,"payload":"old"})
            archive.prepare(root,cache,store,seal_all=True,reuse_verified=True)
            prior=adaptive.read_state(root)
            adaptive.append_batch(root,prior,{"observed_ms":2,"payload":"new"})
            archive.prepare(root,cache,store,seal_all=True,reuse_verified=True)
            expected=adaptive.read_state(root);rows=archive.manifest(root)
            fresh=Path(tmp)/"fresh"
            with patch.dict(os.environ,{"V18_SPARSE_ARCHIVE":"1","V18_ARCHIVE_CACHE":str(fresh),"GITHUB_REPOSITORY":"owner/repo"}),patch(
                    "research_v4.v18_archive_cache.remote_receipts",return_value={r["name"] for r in rows}):
                with patch.object(store,"download",wraps=store.download) as download:
                    archive.prepare(root,fresh,store,reuse_verified=True)
                    self.assertEqual(download.call_count,1) # raw tail only
                with patch.object(archive,"ReleaseStore",return_value=store):
                    actual=list(adaptive.iter_state(root))
                    self.assertEqual(actual,expected)
                    self.assertFalse(list(fresh.glob("ledger-*.jsonl")))
                    with adaptive.verified_prior_history(root) as old:
                        adaptive.append_batch(root,old,{"observed_ms":3,"payload":"third"})
                archive.prepare(root,fresh,store,seal_all=True,reuse_verified=True)
                with patch.object(archive,"ReleaseStore",return_value=store):
                    self.assertEqual(list(adaptive.iter_state(root))[:2],expected)
                    self.assertEqual(list(adaptive.iter_state(root))[-1]["payload"],"third")
            self.assertEqual(archive.manifest(root)[:len(rows)],rows)
            # A local valid shard cannot mask a missing original remote asset.
            (store.root/archive.tag_for(rows[0])/rows[0]["asset"]).unlink()
            with patch("research_v4.v18_archive_cache.remote_receipts",return_value=set()):
                with self.assertRaises((ValueError,subprocess.CalledProcessError)):
                    archive.verify_sparse_prefix(root,archive.manifest(root),1,cache=cache,store=store)

    def test_prepare_compresses_each_new_shard_once(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=False):
            root=Path(tmp)/'ledger';cache=Path(tmp)/'cache';store=Store(Path(tmp)/'release')
            adaptive.append_batch(root,[],{'observed_ms':1,'payload':'repeated'*10000})
            expected=adaptive.read_state(root)
            original={p.name:archive.receipt(p,i) for i,p in enumerate(sorted(root.glob('ledger-*.jsonl')))}
            with patch.object(archive,'gzip_file',wraps=archive.gzip_file) as compress:
                moved=archive.prepare(root,cache,store,seal_all=True)
                self.assertEqual(compress.call_count,moved)
            self.assertGreater(moved,0)
            self.assertEqual(archive.manifest(root),list(original.values()))
            archive.prepare(root,Path(tmp)/'fresh',store)
            self.assertEqual(adaptive.read_state(root),expected)

    def test_prepared_transport_tamper_fails_before_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/'release');store.ensure()
            raw=root/'ledger-000000.jsonl';raw.write_bytes(b'x'*10000)
            packed=root/'prepared.gz'
            row=archive.receipt(raw,0,prepared_transport=packed)
            self.assertEqual(row,archive.receipt(raw,0))
            data=packed.read_bytes();packed.write_bytes(data[:-1]+bytes([data[-1]^1]))
            with patch.object(store,'gh',wraps=store.gh) as gh:
                with self.assertRaisesRegex(ValueError,'TRANSPORT_INTEGRITY'):
                    store.save(raw,row,root/'hydrated',prepared_transport=packed)
                gh.assert_not_called()
            self.assertFalse((root/'hydrated').exists())
            self.assertEqual(raw.read_bytes(),b'x'*10000)

    def test_expansion_bounded_and_no_partial_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=Store(root/'release');store.ensure()
            raw=root/'ledger-000000.jsonl';raw.write_bytes(b'x'*10000)
            row=archive.receipt(raw,0);store.save(raw,row,root/'hydrated')
            self.assertEqual((root/'hydrated').read_bytes(),raw.read_bytes())
            row['bytes']=500
            with self.assertRaisesRegex(ValueError,'EXPANSION_LIMIT'):
                store.download(row,root/'partial')
            self.assertFalse((root/'partial').exists())

    def test_sealed_prefix_append_only_decodes_new_batch(self):
        from research_v4 import v18_history
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=False):
            root=Path(tmp)/'ledger';cache=Path(tmp)/'cache';store=Store(Path(tmp)/'release')
            adaptive.append_batch(root,[],{'observed_ms':1,'payload':'old'})
            old=adaptive.read_state(root)
            archive.prepare(root,cache,store,seal_all=True)
            with adaptive.verified_prior_history(root) as prior:
                self.assertIsNotNone(prior._sealed_prefix)
                with patch.object(v18_history,'decode',wraps=v18_history.decode) as decode:
                    adaptive.append_batch(root,prior,{'observed_ms':2,'payload':'new'})
                    self.assertEqual(decode.call_count,1)
            actual=adaptive.read_state(root)
            self.assertEqual(actual[:1],old)
            self.assertEqual(actual[-1]['payload'],'new')

    def test_incremental_append_fails_closed_on_corrupt_prefix(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=False):
            root=Path(tmp)/'ledger';cache=Path(tmp)/'cache';store=Store(Path(tmp)/'release')
            adaptive.append_batch(root,[],{'observed_ms':1,'payload':'old'})
            archive.prepare(root,cache,store,seal_all=True)
            before=(root/archive.MANIFEST).read_bytes()
            with adaptive.verified_prior_history(root) as prior:
                old=cache/'ledger-000000.jsonl'
                original=old.read_bytes()
                old.write_bytes(bytes([original[0]^1])+original[1:])
                with self.assertRaisesRegex(ValueError,'SHARD_INTEGRITY'):
                    adaptive.append_batch(root,prior,{'observed_ms':2,'payload':'new'})
            self.assertEqual(list(root.glob('ledger-*.jsonl')),[])
            self.assertEqual((root/archive.MANIFEST).read_bytes(),before)
            archive.prepare(root,cache,store)
            self.assertEqual(adaptive.read_state(root)[-1]['payload'],'old')

    def test_persistent_archive_receipt_reuses_only_verified_prefix(self):
        from research_v4 import v18_history, v18_replay_receipt as rr
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=False):
            root=Path(tmp)/'ledger';cache=Path(tmp)/'cache';store=Store(Path(tmp)/'release')
            adaptive.append_batch(root,[],{'observed_ms':1,'payload':'old'})
            archive.prepare(root,cache,store,seal_all=True,reuse_verified=True)
            self.assertTrue((root/rr.NAME).is_file())
            with patch.object(v18_history,'decode',wraps=v18_history.decode) as decode:
                archive.prepare(root,cache,store,reuse_verified=True)
                self.assertEqual(decode.call_count,0)
            adaptive.append_batch(root,adaptive.read_state(root),{'observed_ms':2,'payload':'new'})
            with patch.object(v18_history,'decode',wraps=v18_history.decode) as decode:
                archive.prepare(root,cache,store,seal_all=True,reuse_verified=True)
                self.assertEqual(decode.call_count,1)
            self.assertEqual([x['payload'] for x in adaptive.read_state(root)],['old','new'])
            (root/rr.NAME).write_text('{}')
            with patch.object(v18_history,'decode',wraps=v18_history.decode) as decode:
                archive.prepare(root,cache,store,reuse_verified=True)
                self.assertEqual(decode.call_count,2)

if __name__=="__main__":unittest.main()


class ZstdArchiveTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("zstd"), "zstd unavailable")
    def test_select_smaller_transport_and_restore_with_gzip_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/"ledger-000000.jsonl";packed=root/"candidate"
            src.write_bytes((b'{"field":"'+b'abcdefghi'*100+b'"}\n')*1000)
            with patch.dict(os.environ,{"V18_ZSTD_WRITE":"0"}):
                legacy=archive.receipt(src,0)
            with patch.dict(os.environ,{"V18_ZSTD_WRITE":"1"}):
                row=archive.receipt(src,0,prepared_transport=packed)
            self.assertEqual(row["sha256"],legacy["sha256"])
            self.assertEqual(row["bytes"],legacy["bytes"])
            self.assertEqual(row["encoding"],"zstd")
            self.assertLess(row["transport_bytes"],legacy["transport_bytes"])
            (root/archive.MANIFEST).write_text(json.dumps({"schema":"EAR.v18.archive.v1","shards":[row]}))
            self.assertEqual(archive.manifest(root),[row])
            store=Store(root/"release");store.ensure()
            dest=root/"restored"
            with patch.dict(os.environ,{"V18_ZSTD_WRITE":"0"}):
                store.save(src,row,dest,prepared_transport=packed)
            self.assertEqual(dest.read_bytes(),src.read_bytes())
            with self.assertRaisesRegex(ValueError,"EXPANSION_LIMIT"):
                archive.decode_transport(packed,root/"bad",{**row,"bytes":10})

    @unittest.skipUnless(shutil.which("zstd"), "zstd unavailable")
    def test_zstd_failure_keeps_verified_gzip_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"ledger-000000.jsonl";src.write_bytes(b"repeat"*2000)
            with patch.dict(os.environ,{"V18_ZSTD_WRITE":"1"}),patch.object(archive,"zstd_file",side_effect=subprocess.TimeoutExpired("zstd",60)):
                row=archive.receipt(src,0)
            self.assertEqual(row["encoding"],"gzip")


class MeasuredArchiveTests(unittest.TestCase):
    def test_exact_legacy_comparison_and_unchanged_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"ledger-000000.jsonl";p.write_bytes(b"repeat"*20000)
            m={}
            with patch.dict(os.environ,{"V18_ZSTD_WRITE":"0"}):
                plain=archive.receipt(p,0)
                measured=archive.receipt(p,0,measurement=m)
            self.assertEqual(plain,measured)
            self.assertEqual(m["legacy_bytes"],m["selected_bytes"])
            self.assertEqual(m["saved_bytes"],0)
            self.assertEqual(m["sha256"],plain["sha256"])
            if shutil.which("zstd"):
                with patch.dict(os.environ,{"V18_ZSTD_WRITE":"1"}):
                    selected=archive.receipt(p,0,measurement=m)
                self.assertEqual(m["selected_bytes"],selected.get("transport_bytes",selected["bytes"]))
                self.assertEqual(m["saved_bytes"],m["legacy_bytes"]-m["selected_bytes"])
                self.assertGreaterEqual(m["saved_bytes"],0)



class DenseArchiveTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("zstd"), "zstd unavailable")
    def test_dense_selection_never_larger_and_exact_restore(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);p=root/"ledger-000000.jsonl";packed=root/"candidate"
            p.write_bytes((b'{"field":"'+b'abcdefghi'*100+b'"}\n')*1000)
            with patch.dict(os.environ,{"V18_ZSTD_WRITE":"1","V18_ZSTD_DENSE_WRITE":"0"}):
                former=archive.receipt(p,0)
            measured={}
            with patch.dict(os.environ,{"V18_ZSTD_WRITE":"1","V18_ZSTD_DENSE_WRITE":"1"}):
                row=archive.receipt(p,0,prepared_transport=packed,measurement=measured)
            self.assertLessEqual(row.get("transport_bytes",row["bytes"]),former.get("transport_bytes",former["bytes"]))
            self.assertEqual(measured["additional_saved_bytes"],measured["previous_codec_bytes"]-measured["selected_bytes"])
            self.assertEqual(row["sha256"],former["sha256"])
            archive.decode_transport(packed,root/"restored",row)
            self.assertEqual((root/"restored").read_bytes(),p.read_bytes())
