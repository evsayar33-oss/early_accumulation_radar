import hashlib
import shutil
import unittest
from research_v4.v18_codec_benchmark import benchmark, MAX_SAMPLE_BYTES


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
    def test_both_codecs_exact(self):
        raw = b'{"immutable":true}\n' * 500
        report = benchmark(raw, self.row(raw))
        self.assertEqual(len(report["codecs"]), 2)
        self.assertEqual(report["raw_bytes"], len(raw))
        self.assertTrue(all(c["exact"] and c["bytes"] > 0 for c in report["codecs"]))


if __name__ == "__main__":
    unittest.main()
