import unittest
from research_v4.v18_observation_pack_pilot import encode,decode,benchmark

class ObservationPackTests(unittest.TestCase):
    def test_roundtrip_unknown_false_missing_and_values(self):
        batch={"schema":"legacy","attempts":[{"id":1}],"observations":[
            {"id":"a","features":{"x":False,"y":True,"z":None,"q":3}},
            {"id":"b","features":{"x":None,"y":False}},
            {"id":"c","features":{"q":True,"w":"abc"}},
            {"id":"d","features":{}}]}
        self.assertEqual(decode(encode(batch)),batch)
        self.assertTrue(benchmark(batch)["exact"])
    def test_invalid_mask(self):
        b=encode({"observations":[{"features":{"x":False}}]})
        b["rows"][0][2]="Ag=="
        with self.assertRaises(ValueError):decode(b)
    def test_compact_shared_schema(self):
        b={"observations":[{"id":i,"features":{f"indicator_feature_{j:04d}":(i+j)%3==0
            for j in range(120)}} for i in range(100)]}
        r=benchmark(b)
        self.assertLess(r["packed_bytes"],r["original_bytes"])
