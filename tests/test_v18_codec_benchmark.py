import hashlib
import shutil
import unittest
from research_v4.v18_codec_benchmark import benchmark, cdc_benchmark, chunks, MAX_SAMPLE_BYTES, MAX_CHUNK


class CodecBenchmarkTests(unittest.TestCase):
    def row(self, raw):
        return {"name": "ledger-000000.jsonl", "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(), "transport_bytes": len(raw)}

    def test_invalid_receipt_and_oversized_sample_fail(self):
        with self.assertRaises(ValueError):
            benchmark(b"x", self.row(b"y"))
        oversized = b"x" * (MAX_SAMPLE_BYTES + 1)
        with self.assertRaises(ValueError):
            benchmark(oversized, self.row(oversized))

    @unittest.skipUnless(shutil.which("zstd"), "zstd not available")
    def test_cdc_exact_and_manifest_accounted_for(self):
        raw=b'{"immutable":true}\n'*100000
        shifted=b"prefix"+raw
        a=self.row(raw);b=self.row(shifted);b["name"]="ledger-000001.jsonl"
        report=cdc_benchmark([(raw,a),(shifted,b)])
        self.assertTrue(report["exact"])
        self.assertGreater(report["manifest_bytes"],0)
        self.assertEqual(report["net_saved_bytes"],report["existing_transport_bytes"]-report["candidate_physical_bytes"])
        self.assertEqual(b"".join(chunks(shifted)),shifted)
        self.assertTrue(all(0<len(p)<=MAX_CHUNK for p in chunks(shifted)))
        self.assertFalse(report["production_format_changed"])
        with self.assertRaises(ValueError):cdc_benchmark([(b"bad",a)])

    @unittest.skipUnless(shutil.which("zstd"), "zstd not available")
    def test_all_codecs_exact(self):
        raw = b'{"immutable":true}\n' * 500
        report = benchmark(raw, self.row(raw))
        self.assertEqual({x["codec"] for x in report["codecs"]}, {"gzip-7","gzip-9","zstd-3","zstd-9","zstd-15"})
        self.assertEqual(report["raw_bytes"], len(raw))
        self.assertTrue(all(c["exact"] and c["bytes"] > 0 for c in report["codecs"]))


if __name__ == "__main__":
    unittest.main()
