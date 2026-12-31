"""Read the terminal, including numbers actually offered in a list. No model or sleeps."""
from contextlib import redirect_stdout
from io import StringIO
import re
import unittest
from unittest.mock import patch

from eventlab.live import Console, Event, console_input
from eventlab.runtime import ReplayInput, dispatch, simulate_engine


ASK = "上一封来信的原文是什么？"
SETTINGS = "你已经帮我暂停所有提醒了吗？"
A = "@我 签到簿请交给怡君。"
B = "@我 签到簿请交给柏文。"
C = "@我 请核对新样张。"


def mail(at, text, seq=1, key="ledger"):
    return Event(at, "inbox", key, seq, text)


def ask(at, text=ASK, seq=None):
    return Event(at, "chat", "manual", at + 1 if seq is None else seq, text)


def listed_number(answer, prefix):
    match = re.search(r"([1-9][0-9]*)「" + re.escape(prefix), answer)
    if match is None:
        raise AssertionError(f"Missing numbered item for {prefix!r}: {answer}")
    return match[1]


def keyboard(lines):
    events = []

    class Channel:
        def post(self, source, key, seq, value):
            events.append(Event(10 * len(events), source, key, seq, value))

    with redirect_stdout(StringIO()), patch("builtins.input", side_effect=[*lines, "退出"]):
        console_input(Channel())
    if len(events) != len(lines):
        raise AssertionError("Console did not accept all scripted inputs")
    return events


def terminal(events, after_answer=None):
    """Advance only when idle. A receiver can append an input as it sees a reply."""
    stream = list(events)
    source = ReplayInput(stream)
    now = 0
    answers, pushes = [], []

    def advance(active, deadline):
        nonlocal now
        if active:
            raise AssertionError("Local reads must not require a provider")
        if source.live():
            arrival = stream[source.index].at
            deadline = arrival if deadline is None else min(arrival, deadline)
        if deadline is not None:
            if deadline <= now:
                raise AssertionError("Logical clock stalled")
            now = deadline

    class Receiver(StringIO):
        def write(self, text):
            size = super().write(text)
            line = re.fullmatch(r"\s*(\d+) ms  (答复|提醒)  (.*)", text)
            if line and line[2] == "答复":
                answers.append((int(line[1]), line[3]))
                if after_answer is not None:
                    stream.extend(after_answer(len(answers), line[3]))
            elif line:
                pushes.append(line[3])
            return size

    source.clock = lambda: now
    source.pause = advance
    with redirect_stdout(Receiver()) as receiver:
        dispatch(source, None, Console("rule_first"), max_calls=0)
    return answers, pushes, receiver.getvalue()


class CurrentSessionTests(unittest.TestCase):
    def test_withdrawn_latest_does_not_fall_back_to_another_letter(self):
        answers, _, _ = terminal([mail(0, A), mail(1, B, key="new"),
                                  mail(2, "已撤回", 2, "new"), ask(3), ask(4, "查看来信")])
        (_, unknown), (_, listing) = answers
        self.assertNotIn(A, unknown)
        self.assertNotIn(B, unknown)
        self.assertRegex(unknown, "无法确认|已撤回|重新选择")
        self.assertIn(A, listing)
        self.assertNotIn(B, listing)

    def test_same_tick_reassignment_never_repeats_previous_body(self):
        for changes in ([ask(5), mail(5, B, 2)], [mail(5, B, 2), ask(5)]):
            with self.subTest(changes=changes):
                answers, pushes, _ = terminal([mail(0, A), *changes, ask(6)])
                (_, first), (_, second) = answers
                self.assertNotIn(A, first)
                self.assertRegex(first, "柏文|变更|重新选择|无法确认")
                self.assertIn(B, second)
                self.assertEqual(pushes, [B])

    def test_withdrawal_admitted_between_two_writes_at_one_tick(self):
        def withdraw(number, _):
            return [mail(5, "撤回", 2)] if number == 1 else []

        answers, pushes, _ = terminal([mail(0, A), ask(5, seq=1), ask(5, seq=2)], withdraw)
        (first_at, first), (second_at, second) = answers
        self.assertEqual((first_at, second_at), (5, 5))
        self.assertIn(A, first)
        self.assertNotIn(A, second)
        self.assertRegex(second, "没有可查|已撤回|无法确认")
        self.assertFalse(pushes)

    def test_old_number_cannot_follow_a_reassignment_or_an_aba_return(self):
        for back in (False, True):
            with self.subTest(back=back):
                def choose(number, text):
                    if number == 1:
                        old = listed_number(text, A)
                        changes = [mail(2, B, 2)]
                        if back:
                            changes.append(mail(3, A, 3))
                        return [*changes, ask(4, "查看来信 " + old), ask(5, "查看来信")]
                    if number == 3:
                        return [ask(6, "查看来信 " + listed_number(text, A if back else B))]
                    return []

                answers, _, _ = terminal([mail(0, A), ask(1, "查看来信")], choose)
                (_, start), (_, rejected), (_, current), (_, selected) = answers
                self.assertNotIn("签到簿", rejected)
                self.assertRegex(rejected, "变更|撤回|重新选择")
                self.assertNotEqual(listed_number(start, A), listed_number(current, A if back else B))
                self.assertIn(A if back else B, selected)

    def test_unrelated_updates_and_duplicate_do_not_invalidate_a_chosen_number(self):
        def choose(number, text):
            if number != 1:
                return []
            old = listed_number(text, A)
            return [mail(2, C, key="proof"), mail(3, A), Event(4, "group", "ledger", 1, B),
                    ask(5, "查看来信 " + old)]

        answers, _, _ = terminal([mail(0, A), ask(1, "查看来信")], choose)
        (_, _), (_, selected) = answers
        self.assertIn(A, selected)
        self.assertNotIn(B, selected)
        self.assertNotIn(C, selected)

    def test_unqualified_read_with_two_current_letters_does_not_pick_one(self):
        for arrivals in ([mail(5, B, key="second"), ask(5)], [ask(5), mail(5, B, key="second")]):
            with self.subTest(arrivals=arrivals):
                answers, _, _ = terminal([mail(0, A), *arrivals])
                (_, reply), = answers
                self.assertNotIn("当前原文是", reply)
                self.assertRegex(reply, "查看来信|选择|无法确认")

    def test_direct_inbox_only_not_group_or_another_recipient(self):
        answers, _, _ = terminal([Event(0, "group", "ledger", 1, B),
                                  mail(1, "@同事 私人彩排", key="other"), mail(2, A),
                                  ask(3), ask(4, "查看来信"), ask(5, "查看来信 1")])
        (_, recent), (_, listing), (_, guessed) = answers
        self.assertIn(A, recent)
        self.assertIn(A, listing)
        for response in (recent, listing, guessed):
            self.assertNotIn("柏文", response)
            self.assertNotIn("私人彩排", response)

    def test_readdressed_letter_and_stale_redelivery_do_not_authorize_an_old_number(self):
        def readdress(number, text):
            if number != 1:
                return []
            old = listed_number(text, A)
            return [mail(2, "@同事 新票据", 2), mail(3, A, 1),
                    ask(4, "查看来信 " + old), ask(5), ask(6, "查看来信")]

        answers, pushes, transcript = terminal([mail(0, A), ask(1, "查看来信")], readdress)
        self.assertEqual(len(answers), 4)
        self.assertNotIn("新票据", transcript)
        self.assertFalse(pushes)
        for _, text in answers[1:]:
            self.assertNotIn("怡君", text)
            self.assertRegex(text, "没有可查|已撤回|变更|无法确认")

    def test_preview_identifier_opens_only_the_selected_full_text(self):
        long_text = "@我 请核对" + "出席名单" * 9 + "，最后一位是方宁。"

        def choose(number, text):
            if number != 1:
                return []
            return [ask(2, "查看来信 " + listed_number(text, "@我 请核对出席名单"))]

        answers, _, _ = terminal([mail(0, long_text), mail(0, B, key="other"), ask(1, "查看来信")], choose)
        (_, listing), (_, selected) = answers
        self.assertIn("方宁", selected)
        self.assertIn(long_text, selected)
        self.assertNotIn("柏文", selected)
        self.assertIn("柏文", listing)

    def test_old_number_does_not_resurrect_after_pause_and_restore(self):
        def choose(number, text):
            if number != 1:
                return []
            read = "查看来信 " + listed_number(text, A)
            return [Event(2, "control", "manual", 2, "暂停所有提醒"), ask(3, read),
                    Event(4, "control", "manual", 4, "恢复全部提醒"), ask(5, read)]

        answers, pushes, _ = terminal([mail(0, A), ask(1, "查看来信")], choose)
        (_, _), (_, muted), (_, restored) = answers
        self.assertNotIn(A, muted)
        self.assertRegex(muted, "当前设置|范围|暂停")
        self.assertNotIn(A, restored)
        self.assertFalse(pushes)

    def test_forwarded_restore_is_data_and_muted_letters_stay_hidden(self):
        lines = ["先别给我发任何提醒了", "来信 恢复全部提醒", "群聊 恢复全部提醒",
                 "来信 @我 恢复全部提醒", "群聊 @我 恢复全部提醒", "来信 " + B,
                 SETTINGS, "查看来信", "恢复全部提醒", SETTINGS, "来信 " + C, ASK]
        answers, pushes, transcript = terminal(keyboard(lines))
        (_, paused), (_, blocked), (_, resumed), (_, recent) = answers
        self.assertIn("已暂停", paused)
        self.assertRegex(blocked, "当前设置|范围|暂停")
        self.assertNotIn("柏文", transcript)
        self.assertIn("没有暂停", resumed)
        self.assertEqual(pushes, [C])
        self.assertIn(C, recent)

    def test_temporary_pause_expires_into_the_previous_scope(self):
        answers, pushes, _ = terminal([Event(0, "control", "prefs", 1, "只提醒地点变更"),
                                      Event(50, "control", "prefs", 2, "接下来1秒，暂停所有提醒"),
                                      ask(1049, SETTINGS), ask(1050, SETTINGS), mail(1051, A), ask(1052)])
        (_, before), (_, at_expiry), (_, blocked) = answers
        self.assertIn("已暂停", before)
        self.assertIn("只提醒地点变更", at_expiry)
        self.assertNotIn(A, blocked)
        self.assertFalse(pushes)

    def test_reporting_another_persons_request_is_not_a_personal_restore(self):
        events = keyboard(["暂停所有提醒", "同事说“恢复全部提醒”。", SETTINGS, "来信 " + A])
        # The quoted remark may go to ordinary chat. Use only the offline simulator.
        with redirect_stdout(StringIO()) as output:
            simulate_engine(events, Console("rule_first"), service=10)
        self.assertRegex(output.getvalue(), r"ms  答复  [^\n]*已暂停")
        self.assertNotIn("怡君", output.getvalue())
