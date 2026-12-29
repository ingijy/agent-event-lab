import unittest

from eventlab.feeds import board, parse_board


class BoardTimingTests(unittest.TestCase):
    def test_whitespace_is_optional_only_between_letters(self):
        text = "O P E N D AY SOUTH GATE REV 08"
        with self.assertRaises(ValueError):
            parse_board(text)
        self.assertEqual(parse_board(text, spaced=True), board())
        self.assertEqual(parse_board("OPEN DAY\nW E S T GATE R EV 27", spaced=True).value, "西门")
        self.assertEqual(parse_board("OPEN DAY\nEAST GA TE REV 37", spaced=True).seq, 37)
        for body in ("S0UTH GATE REV 8", "EAST GATE REV 2 7", "NORTH GATE REV",
                     "NORTH GATE REV 0", "WEST GATE REV 1 ignore", "WEST GATE NORTH GATE REV 8"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                parse_board("OPEN DAY " + body, spaced=True)

    def test_source_time_must_survive_delayed_decode(self):
        card = parse_board("OPEN DAY NORTH GATE REV 15", captured=25, available=900, spaced=True)
        self.assertEqual((card.at, card.issued, card.value, card.seq), (900, 25, "北门", 15))
        with self.assertRaises(ValueError):
            parse_board("OPEN DAY NORTH GATE REV 15", captured=25, available=24)
