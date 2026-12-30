"""Offline stream boundaries. No HTTP client or model is needed."""
import json
import unittest

from eventlab import model


def frame(content="", **fields):
    return dict(choices=[dict(index=0, delta=dict(content=content), **fields)])


def bill(output=3):
    return dict(choices=[], usage=dict(prompt_tokens=8, completion_tokens=output))


def parse(*frames, done=True, observe=None):
    lines = [b"data: " + json.dumps(f).encode() for f in frames]
    if done:
        lines.append(b"data: [DONE]")
    return model.read_stream(lines, 0, 5, clock=lambda: 0, on_content=observe)


class FinishTests(unittest.TestCase):
    def test_done_alone_cannot_certify_an_edit(self):
        edit = '{"action":"EDIT","text":"请先到南库，再将画架送往"}'
        with self.assertRaises(model.StreamError) as error:
            parse(frame(edit), bill())
        self.assertIsInstance(error.exception, model.IncompleteStream)
        self.assertEqual(error.exception.usage, (8, 3))
        self.assertNotIn(edit, str(error.exception))
        self.assertIsNone(model.Reply("自定义答复").finish_reason)

    def test_invalid_reason_and_no_bill(self):
        for bad in (None, "", " ", " stop", False, 1, {}, []):
            with self.subTest(reason=bad), self.assertRaises(model.StreamError) as error:
                parse(frame("正文", finish_reason=bad))
            self.assertIsInstance(error.exception, model.IncompleteStream)
            self.assertIsNone(error.exception.usage)

    def test_null_midstream_then_final_text_and_late_metadata(self):
        for reason in ("length", "stop"):
            result = parse(frame("首", finish_reason=None), frame("末", finish_reason=reason),
                           dict(title="忽略此标题"), frame(finish_reason=reason), bill())
            self.assertEqual(result, model.Reply("首末", 0, (8, 3), reason))
            missing = parse(frame("正文", finish_reason=reason))
            self.assertEqual((missing.finish_reason, missing.usage), (reason, None))

    def test_bill_can_precede_the_last_token_but_must_agree(self):
        last = frame("乙", finish_reason="stop")
        self.assertEqual(parse(frame("甲"), bill(), last).text, "甲乙")
        self.assertIsNone(parse(last, bill(), bill(4)).usage)
        with self.assertRaises(model.StreamError) as error:
            parse(frame("甲"), bill(), bill(4))
        self.assertIsNone(error.exception.usage)

    def test_no_new_body_or_conflicting_reason_after_finish(self):
        for tail in (frame("新标题"), frame(finish_reason="length")):
            parts = []
            with self.assertRaises(model.StreamError) as error:
                parse(frame("原文", finish_reason="stop"), tail, bill(), observe=parts.append)
            self.assertEqual(parts, ["原文"])
            self.assertEqual(error.exception.usage, (8, 3))

    def test_explicit_stop_still_needs_transport_end_and_nonempty_body(self):
        with self.assertRaises(model.StreamError) as error:
            parse(frame("原文", finish_reason="stop"), bill(), done=False)
        self.assertEqual(error.exception.usage, (8, 3))
        with self.assertRaises(model.StreamError):
            parse(frame(" ", finish_reason="stop"))


if __name__ == "__main__":
    unittest.main()
