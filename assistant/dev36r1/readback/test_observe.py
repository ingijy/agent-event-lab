"""Self-tests for the adapter only. No eventlab installation or model needed."""
from dataclasses import dataclass
from contextlib import redirect_stdout
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch


spec = spec_from_file_location("observer", Path(__file__).with_name("observe.py"))
observer = module_from_spec(spec)
spec.loader.exec_module(observer)


class PermissionTest(unittest.TestCase):
    def test_redelivery_and_explicit_restore(self):
        source = observer.Authority()
        self.assertFalse(source.permits("q", "1", 1))
        source.update("q", "1", 1)
        self.assertTrue(source.permits("q", "1", 1))
        source.update("q", "1", 1, False)
        source.update("q", "1", 1)
        source.update("r", "1", 1)
        source.update("q", "2", 1)
        self.assertFalse(source.permits("q", "1", 1))
        self.assertTrue(source.permits("r", "1", 1))
        self.assertTrue(source.permits("q", "2", 1))
        source.update("q", "1", 1, True)
        self.assertTrue(source.permits("q", "1", 1))

    def test_source_ahead_and_late_old_decisions(self):
        source = observer.Authority()
        source.update("q", "1", 1)
        source.update("q", "1", 2, False)
        self.assertFalse(source.permits("q", "1", 1))
        source.update("q", "1", 1, True)
        source.update("q", "1", 1)
        source.update("q", "1", 2)
        self.assertFalse(source.permits("q", "1", 1))
        self.assertFalse(source.permits("q", "1", 2))
        source.update("q", "1", 3)
        source.update("q", "1", 2, False)
        source.update("q", "1", 2)
        self.assertTrue(source.permits("q", "1", 3))
        self.assertFalse(source.permits("q", "1", 2))


@dataclass
class Note:
    at: int
    kind: str
    admitted: bool
    label: str
    text: str


class Ports:
    """Test double echoes port arguments. It implements no message policy."""
    class OwnerInput:
        def __init__(self, box):
            self.box = box

        def post(self, turn, text):
            self.box.emit("owner", True, str(turn), text)

    class Source:
        def __init__(self, box, name):
            self.box, self.name = box, name

        def post(self, key, seq, text):
            self.box.emit(self.name, True, f"{key}/{seq}", text)

    class Mailboxes:
        def __init__(self, checks, *, explicit_recipients):
            if explicit_recipients is not True:
                raise ValueError("explicit recipients required")
            self.checks, self.closed = checks, False

        def mailbox(self, account):
            def post(key, seq, text, *, direct):
                allowed = self.checks[account](key, seq, "probe")
                self.emit("mail", allowed, f"{account}/{key}/{seq}/{direct}", text)
            return SimpleNamespace(post=post)

        def close(self):
            self.closed = True

        def status(self):
            return {"complete": self.closed}

    class Session:
        def __init__(self, box, method, *, slots, receiver, allow_once, capture, track_mail, check_mail):
            self.box, self.receiver, self.events = box, receiver, []
            self.options = dict(method=method, once=allow_once, slots=slots, capture=capture,
                                track_mail=track_mail, check_mail=check_mail)

        def run(self, local_reply, *, max_calls):
            notes = []
            calls = 0

            def emit(kind, allowed, label, text):
                nonlocal calls
                note = Note(self.box.clock(), kind, allowed, label, text)
                self.events.append({"at": note.at})
                notes.append(note)
                self.receiver(note)
                if kind == "owner":
                    reply = local_reply(SimpleNamespace(kind="chat", events=[SimpleNamespace(value=text)]))
                    calls += 1
                    self.options["reply"] = reply
            self.box.emit = emit
            for _ in range(max_calls + 2):
                self.box.pause([], 5 if self.box.clock() < 5 else None)
                if self.box.closed:
                    break
            self.notes = notes
            return dict(visible=len(notes), received=len(notes), calls=calls, **self.options)

    @staticmethod
    def Reply(text, *, finish_reason):
        return [text, finish_reason]

    @staticmethod
    def snapshot(app):
        return app.notes, {"test_double": True}


API = (Ports, Ports, "self-test")


def scene(*events):
    return dict(id="ink2", pair="c", events=list(events))


class WiringTest(unittest.TestCase):
    def test_cli_writes_all_three_files_before_reporting_errors(self):
        raw = observer.encoded(scene([1, "mail", "p", "2", 1, True, "投递"])) + b"{}\n"
        files = {}

        class Output(io.BytesIO):
            def __init__(self, path, mode):
                self.path = path
                if mode != "xb":
                    raise ValueError("exclusive creation required")
                super().__init__()

            def close(self):
                if not self.closed:
                    files[self.path.name] = json.loads(self.getvalue())
                super().close()

        argv = ["observe.py", "input.jsonl", "out", "bound", "focus", "--no-allow-once"]
        with patch.object(observer, "installed", return_value=API), patch("sys.argv", argv), \
                patch.object(Path, "exists", return_value=False), patch.object(Path, "mkdir") as mkdir, \
                patch.object(Path, "read_bytes", return_value=raw), \
                patch.object(Path, "open", lambda path, mode: Output(path, mode)), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(observer.main(), 1)
            mkdir.assert_called_once_with(exist_ok=False)
        self.assertEqual(set(files), {"actual.json", "errors.json", "records.json"})
        self.assertFalse(files["actual.json"]["allow_once"])
        self.assertEqual(files["actual.json"]["total"], 2)
        self.assertEqual(files["errors.json"][0]["index"], 1)
        self.assertEqual(len(files["records.json"]), 1)

    def test_recipient_is_metadata(self):
        case = scene([0, "mail", "j", "4", 1, False, "@我  留下原文"],
                     [7, "authority", "j", "4", 1, False],
                     [8, "mail", "j", "4", 1, False, "@我  留下原文"],
                     [9, "mail", "k", "4", 1, True, "未写收件人"],
                     [10, "organizer", "南门"])
        row, record = observer.observe(case, "bound", "focus", False, api=API)
        self.assertEqual(row["checks"], [[0, "j", "4", 1, "probe", True],
                                         [8, "j", "4", 1, "probe", False],
                                         [9, "k", "4", 1, "probe", True]])
        self.assertEqual([n["label"] for n in row["notes"]],
                         ["j/4/1/False", "j/4/1/False", "k/4/1/True", "gate/1"])
        self.assertEqual(row["notes"][0]["text"], "@我  留下原文")
        self.assertEqual(record["events"], row["notes"])
        self.assertFalse(row["summary"]["once"])
        self.assertEqual(row["summary"]["method"], "focus")

    def test_error_does_not_drop_later_cases(self):
        bad = scene([6, "mail", "p", "4", 1, True, "先到"],
                    [7, "mail", "p", "4", 1, 0, "错误"])
        good = scene([0, "owner", "闲聊"])
        raw = b"\xef\xbb\xbf\r\n" + observer.encoded(bad) + b"{\n" + observer.encoded(good)
        actual, records, errors = observer.run(raw, "bound", "rule_first", True, api=API)
        self.assertEqual((actual["total"], actual["complete"], actual["incomplete"]), (3, 1, 2))
        self.assertEqual(actual["input_sha256"], sha256(raw).hexdigest())
        self.assertEqual([e["index"] for e in errors], [0, 1])
        self.assertEqual(errors[0]["partial_notes"][0]["text"], "先到")
        self.assertEqual(errors[0]["checks"], [[6, "p", "4", 1, "probe", True]])
        row, = actual["rows"]
        self.assertEqual((row["index"], row["fallback"], row["checks"]), (2, ["闲聊"], []))
        self.assertTrue(row["summary"]["once"])
        self.assertEqual(row["summary"]["reply"], ["本次为本机固定答复。", "stop"])
        self.assertEqual(records, [None])

    def test_invalid_shapes_and_clock(self):
        cases = [scene([1, "mail", "j", "4", True, False, "错版"]),
                 scene([0, "organizer", "北门"], [0, "owner", "同时"]),
                 scene([2, "authority", "j", "4", 1, "false"]),
                 scene([0, "mail", "k", "4", 1, "漏字段"])]
        raw = b"".join(map(observer.encoded, cases))
        actual, records, errors = observer.run(raw, "bound", "rule_first", api=API)
        self.assertEqual(len(errors), len(cases))
        self.assertEqual((actual["complete"], records), (0, []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
