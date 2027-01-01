"""State checks runnable directly or under the host's unittest discovery."""

import unittest
from dataclasses import FrozenInstanceError, replace

from eventlab.meters import MeterReading, MeterSpec, MeterState


class MeterTests(unittest.TestCase):
    def setUp(self):
        self.spec = MeterSpec("储料器", "余量", "克", 80, 8, 100)
        self.bindings = {"a": self.spec, "b": MeterSpec("备用池", "容量", "%", 100, 2, 50)}
        self.s = MeterState(self.bindings)

    def test_implicit_start_threshold_and_same_value_new_version(self):
        self.assertIsNone(self.s.current("a", 0))
        self.assertFalse(self.s.apply("a", 1, 1, 0, 80, 0).alert)
        result = self.s.apply("a", 1, 2, 5, 8, 7)
        self.assertTrue(result.accepted and result.alert)
        before = self.s.current("a", 7)
        result = self.s.apply("a", 1, 3, 6, 8, 7)
        self.assertTrue(result.accepted)
        self.assertFalse(result.alert)
        self.assertEqual(before, MeterReading(1, 2, 5, 8))
        self.assertEqual(self.s.current("a", 7), MeterReading(1, 3, 6, 8))
        self.assertFalse(self.s.apply("a", 1, 4, 8, 9, 8).alert)
        self.assertTrue(self.s.apply("a", 1, 5, 9, 0, 9).alert)

    def test_duplicate_and_renumbered_replay_never_refresh(self):
        self.assertTrue(self.s.apply("a", 1, 1, 12, 8, 35).alert)
        for seq, when, status in [(1, 99, "duplicate"), (2, 110, "stale")]:
            result = self.s.apply("a", 1, seq, 12, 8, when)
            self.assertEqual(result.status, status)
            self.assertFalse(result.accepted or result.alert)
        self.assertEqual(self.s.current("a", 111), MeterReading(1, 1, 12, 8))
        self.assertIsNone(self.s.current("a", 112))
        self.assertIsNone(self.s.current("a", 111))
        self.assertEqual(self.s.apply("a", 1, 3, 13, 80, 113).status, "expired")
        self.assertEqual(self.s.apply("a", 1, 4, 120, 80, 119).status, "future")
        self.assertIsNone(self.s.current("a", 120))

    def test_not_just_sequence_or_timestamp(self):
        self.s.apply("a", 1, 5, 8, 9, 10)
        for seq, stamp in [(4, 12), (6, 7), (7, 8)]:
            self.assertEqual(self.s.apply("a", 1, seq, stamp, 0, 12).status, "stale")
        self.assertEqual(self.s.current("a", 12), MeterReading(1, 5, 8, 9))

    def test_conflict_is_sticky_until_both_coordinates_advance(self):
        self.s.apply("a", 1, 2, 4, 12, 4)
        for stamp, value in [(4, 3), (4, 12), (11, 12)]:
            result = self.s.apply("a", 1, 2, stamp, value, 11)
            self.assertEqual(result.status, "conflict")
            self.assertFalse(result.accepted or result.alert)
            self.assertIsNone(self.s.current("a", 11))
        self.assertFalse(self.s.open("a", 1))
        self.assertEqual(self.s.apply("a", 1, 3, 11, 0, 12).status, "stale")
        self.assertIsNone(self.s.current("a", 12))
        self.assertTrue(self.s.apply("a", 1, 4, 13, 0, 13).alert)
        self.assertEqual(self.s.current("a", 13), MeterReading(1, 4, 13, 0))

    def test_reopen_and_late_close(self):
        self.assertTrue(self.s.open("a", 1))
        self.s.apply("a", 1, 9, 0, 9, 0)
        self.assertTrue(self.s.close("a", 1))
        self.assertFalse(self.s.open("a", 1))
        self.assertEqual(self.s.apply("a", 1, 10, 2, 0, 2).status, "closed")
        self.assertIsNone(self.s.current("a", 2))
        self.assertTrue(self.s.open("a", 2, at=4))
        self.assertEqual(self.s.apply("a", 2, 1, 3, 0, 5).status, "stale")
        self.assertIsNone(self.s.current("a", 5))
        self.assertTrue(self.s.apply("a", 2, 1, 4, 8, 6).alert)
        self.assertFalse(self.s.close("a", 1))
        self.assertFalse(self.s.open("a", 1))
        self.assertEqual(self.s.apply("a", 1, 11, 7, 80, 7).status, "stale")
        self.assertEqual(self.s.current("a", 7), MeterReading(2, 1, 4, 8))

    def test_closed_before_first_sample_and_new_generation_reset(self):
        self.assertTrue(self.s.close("a", 2))
        self.assertFalse(self.s.close("a", 2))
        self.assertFalse(self.s.open("a", 2))
        self.assertFalse(self.s.apply("a", 2, 99, 0, 2, 0).accepted)
        self.assertTrue(self.s.apply("a", 3, 100, 5, 14, 9).accepted)
        self.assertFalse(self.s.apply("a", 4, 1, 5, 14, 10).accepted)
        self.assertIsNone(self.s.current("a", 10))
        self.assertTrue(self.s.apply("a", 4, 2, 11, 16, 12).accepted)
        self.assertEqual(self.s.apply("a", 5, 1, 12, 3, 112).status, "expired")
        self.assertIsNone(self.s.current("a", 112))
        self.assertFalse(self.s.apply("a", 4, 3, 113, 3, 113).accepted)

    def test_old_handle_cannot_roll_back_clock(self):
        self.s.apply("a", 2, 1, 10, 12, 10)
        self.assertEqual(self.s.apply("a", 1, 8, 110, 1, 110).status, "stale")
        self.assertIsNone(self.s.current("a", 109))
        self.assertFalse(self.s.apply("a", 2, 2, 109, 3, 109).accepted)

    def test_low_latch_survives_gap_conflict_and_reconnect(self):
        self.assertTrue(self.s.apply("a", 1, 1, 0, 0, 0).alert)
        self.assertEqual(self.s.apply("a", 1, 1, 0, 80, 1).status, "conflict")
        self.assertFalse(self.s.apply("a", 1, 2, 1, 2, 1).alert)
        self.assertIsNone(self.s.current("a", 101))
        self.assertTrue(self.s.close("a", 1))
        self.assertFalse(self.s.apply("a", 2, 1, 102, 7, 103).alert)
        self.s.apply("a", 2, 2, 104, 14, 104)
        self.assertTrue(self.s.apply("a", 2, 3, 105, 4, 105).alert)

    def test_aliases_isolated_and_bindings_snapshotted(self):
        self.bindings.clear()
        self.assertTrue(self.s.apply("a", 1, 1, 2, 4, 2).alert)
        self.assertFalse(self.s.apply("b", 1, 1, 2, 4, 2).alert)
        self.assertIsNone(self.s.current("b", 52))
        self.assertTrue(self.s.apply("b", 1, 2, 55, 2, 55).alert)
        self.s.close("b", 1)
        self.assertEqual(self.s.current("a", 55), MeterReading(1, 1, 2, 4))
        self.assertFalse(self.s.apply("a", 1, 2, 55, 4, 55).alert)
        self.assertIsNone(self.s.current("unknown", 1000))
        with self.assertRaises(ValueError):
            self.s.apply("unknown", 1, 2, 55, 4, 55)

    def test_malformed_input_does_not_rotate_connection(self):
        self.s.apply("a", 1, 1, 0, 9, 0)
        for index in range(5):
            for bad in (True, False, "/开", 1.0, -1, 2**63, None):
                row = [2, 1, 2, 4, 3]
                row[index] = bad
                with self.subTest(index=index, bad=bad), self.assertRaises(ValueError):
                    self.s.apply("a", *row)
        for row in [(0, 1, 2, 4, 3), (2, 0, 2, 4, 3), (2, 1, 2, 81, 3)]:
            with self.assertRaises(ValueError):
                self.s.apply("a", *row)
        self.assertEqual(self.s.current("a", 1), MeterReading(1, 1, 0, 9))
        with self.assertRaises(ValueError):
            self.s.close("a", True)
        with self.assertRaises(ValueError):
            self.s.open("a", 2, False)
        with self.assertRaises(ValueError):
            self.s.current("a", 1.5)

    def test_configuration_and_immutable_snapshots(self):
        for field, bad in [("name", ""), ("field", "x\ny"), ("unit", " %"),
                           ("low", 81), ("low", False), ("maximum", 0), ("ttl_ms", 0)]:
            with self.assertRaises(ValueError):
                replace(self.spec, **{field: bad})
        for bad in [None, [], {"": self.spec}, {"a": {}}, {True: self.spec}]:
            with self.assertRaises(ValueError):
                MeterState(bad)
        with self.assertRaises(FrozenInstanceError):
            self.spec.low = 10
        self.s.apply("a", 1, 1, 0, 9, 0)
        with self.assertRaises(FrozenInstanceError):
            self.s.current("a", 0).value = 0


if __name__ == "__main__":
    unittest.main()
