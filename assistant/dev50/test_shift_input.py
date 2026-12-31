"""Run directly with python -I -B -S -X utf8 test_shift_input.py."""
import json
from pathlib import Path
from runpy import run_path
import unittest


HERE = Path(__file__).resolve().parent
parse = run_path(str(HERE / "shift_input.py"))["parse"]


def encode(rows, name="demo"):
    return json.dumps({"id": name, "events": rows}, ensure_ascii=True).encode("ascii")


class ShiftInputTest(unittest.TestCase):
    def reject(self, rows):
        with self.subTest(rows=rows), self.assertRaises(ValueError):
            parse(encode(rows))

    def test_sample(self):
        data = (HERE / "sample-shift.jsonl").read_bytes()
        self.assertEqual(parse(data), [json.loads(data)])
        rows = parse(data)[0]["events"]
        self.assertEqual({r[1] for r in rows}, {"纸", "图", "信", "群", "校验", "本人"})
        self.assertGreaterEqual(sum(r[1] == "本人" for r in rows), 2)

    def test_round_trip(self):
        rows = [[0, "纸", 1, 100], [1, "图"], [2, "校验", True],
                [3, "信", "a", 1, False, " @我 /开 "], [4, "群", "a", 1, "/停"],
                [5, "信", "b" * 24, 1, True, "😀" * 500], [6, "群", "a", 6, "更正"],
                [7, "信", "a", 9, True, "改派"], [8, "纸", 2**63 - 1, 0],
                [35, "本人", " /查 "]]
        data = encode(rows, "1_-A" * 5) + b"\r\n" + encode(rows) + b"\r\n"
        result = parse(data)
        self.assertEqual(result, [{"id": "1_-A" * 5, "events": rows}, {"id": "demo", "events": rows}])
        self.assertIs(result[0]["events"][3][4], False)
        self.assertIs(type(result[1]["events"][0][2]), int)
        result[0]["events"].clear()
        self.assertEqual(parse(data)[0]["events"], rows)

    def test_counts_and_signal_only(self):
        rows = [[n, "纸", n + 1, 0] for n in range(36)]
        data = b"\n".join(encode(rows, str(i)) for i in range(16))
        self.assertEqual(len(parse(data)), 16)
        with self.assertRaises(ValueError):
            parse(data + b"\n" + encode([[35, "图"]]))
        self.reject(rows + [[36, "图"]])
        self.reject([])
        self.assertEqual(parse(encode([[35, "图"]]))[0]["events"], [[35, "图"]])

    def test_encoding_json_and_duplicate_fields(self):
        valid = encode([[0, "图"]])
        repeated_key = valid.replace(b'"id"', b'"\\u0069d":"other","id"')
        for data in (None, "input.jsonl", bytearray(valid), b"", b"\n", b"\n" + valid,
                     valid + b"\n \n", valid + b"\n\n", valid + b"\n" + valid, repeated_key,
                     b"\xef\xbb\xbf" + valid, valid + b"\n\xef\xbb\xbf" + encode([[0, "图"]], "two"),
                     valid.decode().encode("utf-16"), b"\xff", b"{", b"[" * 3000,
                     valid + valid, b"[]", b"null", b"{}", valid[:-1] + b',"extra":1}'):
            with self.subTest(data=str(data)[:60]), self.assertRaises(ValueError):
                parse(data)

    def test_numbers(self):
        for value in (b"NaN", b"Infinity", b"-Infinity", b"0.0", b"0e0", b"1e999", b"9" * 5000):
            with self.subTest(number=value[:12]), self.assertRaises(ValueError):
                parse(encode([[0, "图"]]).replace(b"0", value, 1))
        for row in ([True, "图"], [0, "纸", True, 1], [0, "纸", 1, False],
                    [0, "信", "key", True, True, "正文"], [0, "群", "key", True, "正文"],
                    [0, "校验", 0], [0, "信", "key", 1, 1, "正文"]):
            self.reject([row])

    def test_ids_and_structure(self):
        for name in (None, 1, [], "", "中", "-a", "_a", "ｚ", "a.b", "a/b", "a\n", "a" * 21):
            with self.subTest(name=name), self.assertRaises(ValueError):
                parse(encode([[0, "图"]], name))
        for rows in (None, {}, "图", [None], [[]], [[0]], [[0, {}]], [[0, "外部"]],
                     [[-1, "图"]], [[36, "图"]], [[0, "图"], [0, "校验", True]],
                     [[1, "图"], [0, "校验", True]], [[0, "图"], [1, "图"]],
                     [[1, "校验", True], [2, "校验", False]]):
            self.reject(rows)
        for row in ([0, "纸", 1, 3], [0, "图"], [0, "信", "a", 1, True, "信"],
                    [0, "群", "a", 1, "群"], [0, "校验", True], [0, "本人", "/查"]):
            self.reject([row[:-1]])
            self.reject([row + ["extra"]])

    def test_sequence_and_ranges(self):
        for make in (lambda i, n: [i, "纸", n, 3], lambda i, n: [i, "群", "a", n, "消息"],
                     lambda i, n: [i, "信", "a", n, True, "正文"]):
            for first in (0, 2, "1", None):
                self.reject([make(0, first)])
            for final in (5, 4):
                self.reject([make(0, 1), make(1, 5), make(2, final)])
        self.reject([[0, "纸", 1, 3], [1, "纸", 2**63, 5]])
        for value in (-1, 101, "0"):
            self.reject([[0, "纸", 1, value]])
        for key in (None, [], "", "a" * 25, "a1", "a_", "A", "ａ"):
            self.reject([[0, "群", key, 1, "正文"]])
            self.reject([[0, "信", key, 1, True, "正文"]])

    def test_text(self):
        for text in ("", "  ", "\t", "\r", "换\n行", "a\x00b", "a\u2028b", "a\ud800", "字" * 501, 3, []):
            self.reject([[0, "群", "a", 1, text]])
            self.reject([[0, "信", "a", 1, True, text]])
            self.reject([[0, "本人", text]])

    def test_line_and_event_without_echoing_text(self):
        data = encode([[0, "图"]]) + b"\n" + encode([[0, "图"], [1, "本人", "secret\n"]], "two")
        with self.assertRaisesRegex(ValueError, "第 2 行.*第 2 条事件") as caught:
            parse(data)
        self.assertNotIn("secret", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
