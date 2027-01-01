"""Owner-side restrictions must not be consumed from a different input port."""
import unittest

from eventlab.model import Reply
from eventlab.session import LiveInbox, OwnerInput, Session, Source


class PrivateFollowUp(unittest.TestCase):
    def test_port_and_sequence_gaps(self):
        for interleave in (False, True):
            for sequence in (3, 11):
                with self.subTest(interleave=interleave, sequence=sequence):
                    calls, seen = [], []
                    box = LiveInbox()
                    north = OwnerInput(box, "north")
                    south = OwnerInput(box, "south")
                    session = Session(box, receiver=lambda n: seen.append(n) is None, allow_once=True)
                    north.post(1, "/停")
                    Source(box, "inbox").post("study", 1, "@我 开题材料放到 209 室。")
                    north.post_once(2, "只查一次来信 开题材料")
                    if interleave:
                        south.post(1, "单独写一句海洋日标题。")
                    north.post(sequence, "那申请表呢？")
                    if not interleave:
                        south.post(1, "单独写一句海洋日标题。")
                    box.close()

                    def provider(job):
                        calls.append(job.events[0].value)
                        return Reply("我们的蓝色海洋")

                    result = session.run(provider)
                    self.assertEqual(calls, ["单独写一句海洋日标题。"])
                    self.assertEqual(result["answers"], 3)
                    self.assertEqual(sum("209" in n.text for n in seen if n.kind == "answer"), 1)
                    self.assertTrue(any(n.kind == "answer" and "未读取" in n.text for n in seen))
