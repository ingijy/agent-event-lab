import unittest

from experiments.deadline import phase, inspect


class TestDeadline(unittest.TestCase):
    def test_threshold_rounding_and_origin_are_conservative(self):
        call = dict(ready=100, start=1200, end=1610)
        request = dict(start_ms=1200.51, end_ms=1605, first_ms=301)
        self.assertEqual(phase(1500, call, request, 0), "first")
        # An allowed shift of just 0.01 ms precludes certifying lateness at the first chunk.
        self.assertEqual(phase(1500, call, request, .01), "request_end")
        self.assertEqual(phase(1500, call, dict(request, start_ms=1501.2), .1), "request")
        self.assertEqual(phase(1500, call, dict(request, first_ms=50, end_ms=1501), 0), "published")
        self.assertEqual(phase(1500, dict(call, start=1501), request, 0), "worker")
        self.assertEqual(phase(1500, dict(call, ready=1501), request, 0), "ready")
        with self.assertRaises(ValueError):
            phase(1500, dict(call, end=1500), dict(request, first_ms=50, end_ms=1499), 0)

    def test_prior_group_ignores_chat_and_uses_per_message_deadline(self):
        from eventlab.domain import Event
        events = [Event(i*10, "group", f"m-{i}", 1, "例") for i in range(3)]
        for occupied, expected in ((1521, 0), (1522, 1)):
            work = [(0, occupied, "m-0"), (occupied, 1810, "q"), (1810, 1900, "m-1"), (1900, 2000, "m-2")]
            calls = [dict(ready=0 if key == "m-0" else 40, start=s, end=e) for s, e, key in work]
            attempts = [dict(start_ms=s+.1, end_ms=e+.2, first_ms=40, keys=[key], input_sha256=key)
                        for s, e, key in work]
            row = dict(factor="D", attempts=attempts, run=dict(calls=calls), elapsed_ms=2001)
            result = dict(need={0, 1, 2}, chosen={0: occupied, 2: 1980}, excluded=set(),
                          parts=dict(group=[attempts[i] for i in (0, 2, 3)]))
            # The second group contributes 89 ms of already charged time before m-2.
            self.assertEqual(inspect(row, events, result)["prior_group_alone"], 1)
            # If it has zero charge, the first group alone is exactly on either side of the bound.
            calls[2]["end"] = 1810
            attempts[2].update(end_ms=1810.2, first_ms=0)
            counts = inspect(row, events, result)
            self.assertEqual(counts["prior_group_alone"], expected)
            self.assertEqual((counts["not_selected"], counts["worker"], counts["request_end"]), (1, 1, 1))
