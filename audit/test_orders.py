import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import orders


def row(trial, arm, counts, digest="a"):
    return json.dumps(dict(trial=trial, arm=arm, scene=0, role=0, input_sha256=digest * 64,
                           calls=[dict(usage=counts, reply="PRIVATE_SAMPLE")])).encode()


B = row(2, "B0", [8, 2])
R = row(3, "R", [1, 1])


class TestOrders(unittest.TestCase):
    def test_replay_and_redaction(self):
        result = orders.convert(B + b"\n" + R)
        self.assertEqual(result, orders.convert(b"\n".join([R, B, R])))
        self.assertEqual(result["summary"]["pairs_80pct"], dict(passed=1, compared=1, missing=11))
        self.assertEqual(len({u["id"] for u in result["usage"]}), 2)
        self.assertTrue(all(u["scope"] == "product" and u["model"] is None for u in result["usage"]))
        self.assertNotIn("PRIVATE_SAMPLE", json.dumps(result))

    def test_conflicts(self):
        for bad in [row(2, "B0", [9, 1]), row(2, "R", [1, 1]), row(4, "B0", [8, 2]),
                    row(3, "R", [False, 2]), row(3, "R", [-1, 1]), b'{"n":1,"n":2}']:
            with self.assertRaises(ValueError):
                orders.convert(B + b"\n" + bad)

    def test_uncomparable(self):
        for bad in [row(3, "R", [None, 1]), row(3, "R", None), row(3, "R", [1, 1], "b")]:
            summary = orders.convert(B + b"\n" + bad)["summary"]
            self.assertEqual(summary["pairs_80pct"]["compared"], 0)
            self.assertIsNone(summary["arms"]["R"]["tokens"])


if __name__ == "__main__":
    unittest.main()
