"""The console must not present a label match as a fresh, visible alert."""
import contextlib
import io
import unittest

from eventlab.cli import display, parse, report


class DisplayTests(unittest.TestCase):
    def test_console_separates_label_timely_from_fresh_and_names_unscored_quality(self):
        rows = report(parse(["compare", "--scene", "change"]))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            display(rows, False)
        text = buf.getvalue()
        self.assertIn("fresh = timely_fresh", text)
        self.assertIn("timely_qualified", text)
        self.assertIn("chat/digest correctness", text)
        self.assertNotIn("on-time", text)
        line = next(line for line in text.splitlines() if " hybrid " in line)
        self.assertIn("2/2", line)  # label-level timely
        self.assertIn("1/2", line)  # fresh timely

    def test_gallery_uses_fresh_label_and_does_not_claim_no_real_models_ran(self):
        from eventlab.gallery import render

        html = render()
        self.assertIn("新鲜按时", html)
        self.assertIn("全部策略", html)
        self.assertNotIn("没有运行真实大模型", html)


if __name__ == "__main__":
    unittest.main()
