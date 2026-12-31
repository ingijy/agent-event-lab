"""A source's explicit column map is closed. Unmapped role-like names grant nothing."""
import unittest

from eventlab.facts import Feed


class ClosedMappingTests(unittest.TestCase):
    def test_text_field_named_value_is_not_a_host_reading(self):
        row = {"seq": 2, "value": "读数等同于行动吗", "participants": ["someone"],
               "copies": ["other"], "version": 1, "state": "done", "due": 0}
        config = {"version": "seq", "text": "value"}
        feed = Feed(lambda _: row, lambda *args: False, columns=config)
        config["participants"] = "participants"
        fact = feed.read("record")
        self.assertEqual((fact.version, fact.text, fact.value), (2, row["value"], None))
        self.assertIsNone(fact.participants)
        self.assertIsNone(fact.due)
        self.assertFalse(fact.copies)
        self.assertFalse(fact.finished)
        self.assertFalse(feed.permit("someone", "record", 2, "read"))
        del row["value"]
        with self.assertRaises(KeyError):
            feed.read("record")

    def test_numeric_field_named_text_is_not_a_letter(self):
        row = {"version": 1, "text": 8, "value": 9, "participants": ["me"]}
        feed = Feed(lambda _: row, lambda *args: True, columns={"version": "version", "value": "text"})
        fact = feed.read("k")
        self.assertEqual((fact.value, fact.text, fact.participants), (8, "", None))

    def test_two_active_bindings_cannot_reuse_one_column(self):
        for first, second in [("text", "value"), ("participants", "copies"), ("version", "start")]:
            with self.subTest(first=first, second=second), self.assertRaises(ValueError):
                Feed(lambda _: {}, lambda *args: True, columns={first: "one", second: "one"})
