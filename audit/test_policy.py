"""Offline integration tests. Only local synthetic Git objects and audit replay."""
import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
FIXTURES = None


def local(name):
    path = HERE / (name + ".py")
    if name == "audit":
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(raw).hexdigest() != "011dcd26312e97effcfaff86f96c66eb10580e70957793a40918e8241496ee08":
            raise ValueError("Run next to reviewed audit.py (owner findings)")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


policy = local("policy")


def git(*args):
    return subprocess.check_output(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false",
         "-c", "core.hooksPath=/dev/null", *map(str, args)],
        stderr=subprocess.PIPE, timeout=15).strip().decode("utf-8")


class Offline(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="policy-", dir=FIXTURES))
        self.source = self.root / "source"
        self.clone = self.root / "reader"
        git("init", "-q", "-b", "coordination", self.source)
        self.files = self.source / "playbook"
        self.files.mkdir()
        self.prefs = self.files / "preferences.json"
        self.data = dict(protocol="AEL51-native-4",
                         engine=dict(report="brief", priority="user_impact", reasoning="by_risk"),
                         review=dict(report="brief", priority="counterexample", reasoning="by_risk"))
        self.base = self.save()
        git("clone", "--no-local", "--quiet", self.source, self.clone)
        mock = patch.multiple(policy, BASE=self.base, REMOTE=self.source.as_posix())
        mock.start()
        self.addCleanup(mock.stop)
        self.engine = policy.Reader(self.clone, "engine")
        self.review = policy.Reader(self.clone, "review")

    def save(self, raw=None):
        self.prefs.write_bytes(json.dumps(self.data).encode() if raw is None else raw)
        git("-C", self.source, "add", ".")
        git("-C", self.source, "commit", "-q", "-m", "fixture")
        return git("-C", self.source, "rev-parse", "HEAD")

    def test_routine_uses_existing_fetch_and_rejects_unreviewed_text(self):
        self.assertEqual(self.engine.inspect()["routine"],"balanced")
        f=self.files/"routine.json"
        f.write_text('{"schema":1,"engine":"team","review":"economy"}')
        tip=self.save()
        self.assertEqual(self.engine.inspect()["routine"],"balanced")
        first=self.engine.inspect(True)
        self.assertEqual((first["routine"],first["observed"],first["ready"]),("team",tip,self.base))
        with patch.object(self.engine,"fetch",side_effect=AssertionError("unexpected network")):
            self.assertEqual(self.engine.inspect()["routine"],"team")
        self.assertEqual(self.review.inspect()["routine"],"economy")
        for bad in ('"engine":"text"','"engine":"team","engine":"team"','"engine":"team","approve":true'):
            f.write_text('{"schema":1,"review":"balanced",'+bad+'}')
            self.save()
            self.assertEqual(self.engine.inspect(True)["status"],"keep_previous")
            self.assertEqual(self.engine.local()[0]["seen"],tip)
        f.write_text('{"schema":1,"engine":"balanced","review":"balanced"}')
        self.save()
        self.assertEqual(self.engine.inspect(True)["routine"],"balanced")

    def test_options_do_not_change_the_other_role_or_worktree(self):
        one = self.engine.inspect()
        self.assertEqual(one["status"], "unchanged")
        self.data["engine"]["report"] = "evidence_first"
        tip = self.save()
        with patch.object(self.engine, "fetch", side_effect=AssertionError("cache missed")):
            self.assertEqual(self.engine.inspect()["status"], "cached")
        now = self.engine.inspect(True)
        self.assertEqual((now["status"], now["ready"], now["options"]["report"]),
                         ("ready_next_task", tip, "evidence_first"))
        other = self.review.inspect(True)
        self.assertEqual((other["observed"], other["ready"], other["options"], other["behavior_changed"]),
                         (tip, self.base, self.data["review"], False))
        self.assertEqual(git("-C", self.clone, "rev-parse", "HEAD"), self.base)
        self.assertEqual(git("-C", self.clone, "status", "--porcelain"), "")

    def test_documents_do_not_report_a_behavior_change(self):
        (self.files / "README.md").write_text("display")
        (self.files / "REVIEW.md").write_text("reviewer rules")
        tip = self.save()
        new = self.engine.inspect()
        self.assertEqual((new["status"], new["program_status"], new["behavior_changed"],
                          new["observed"], new["ready"]), ("unchanged", "unchanged", False, tip, self.base))
        self.assertEqual(self.review.inspect()["program_status"], "review_required")

    def test_held_program_and_following_preferences_are_independent(self):
        (self.files / "sync.py").write_text("raise RuntimeError('must never run')")
        self.save()
        pending = self.engine.inspect()
        self.assertEqual((pending["status"], pending["program_status"]), ("unchanged", "review_required"))
        self.data["engine"]["priority"] = "integration"
        tip = self.save()
        changed = self.engine.inspect(True)
        self.assertEqual((changed["ready"], changed["options"]["priority"], changed["program_status"]),
                         (tip, "integration", "review_required"))
        self.assertEqual(self.engine.inspect()["program_status"], "review_required")
        self.assertFalse((self.clone / "playbook/sync.py").exists())
        self.assertEqual(git("-C", self.clone, "rev-parse", self.engine.prefix + "seen"), tip)
        self.assertEqual(git("-C", self.clone, "rev-parse", "HEAD"), self.base)
        with patch.object(self.engine, "fetch", side_effect=OSError("offline")):
            failed = self.engine.inspect(True)
        self.assertEqual((failed["program_status"], failed["ready"]), ("review_required", tip))
        self.assertEqual(self.engine.inspect()["reason"], "fetch")

    def test_malformed_config_incompatible_protocol_and_forward_rollback(self):
        self.data["engine"]["report"] = "detailed"
        good = self.save()
        self.assertEqual(self.engine.inspect()["ready"], good)
        self.data["engine"]["permission"] = "resume"
        bad = self.save()
        held = self.engine.inspect(True)
        self.assertEqual((held["status"], held["ready"], held["observed"], held["reason"]),
                         ("keep_previous", good, bad, "preferences"))
        self.assertEqual(self.engine.inspect()["status"], "keep_previous")
        self.data["engine"].pop("permission")
        self.data["protocol"] = "AEL51-native-5"
        self.save()
        self.assertEqual(self.engine.inspect(True)["ready"], good)
        self.data["protocol"] = "AEL51-native-4"
        self.data["engine"]["report"] = "brief"
        reverted = self.save()
        restored = self.engine.inspect(True)
        self.assertEqual((restored["ready"], restored["options"]["report"]), (reverted, "brief"))
        self.assertNotEqual(reverted, self.base)

    def test_schema_cannot_expand_authority_or_pass_commands(self):
        for field in ("command", "paused", "budget", "authority", "criteria", "path", "model"):
            payload = dict(self.data, engine=dict(self.data["engine"], **{field: "run"}))
            with self.subTest(field=field), self.assertRaises(ValueError):
                policy.validate(json.dumps(payload).encode())
        self.data["review"]["report"] = "brief && run"
        for bad in (json.dumps(self.data).encode(), b'{"protocol":1,"protocol":2}', b" " * 4097, b"\xff"):
            with self.assertRaises(ValueError):
                policy.validate(bad)

    def test_regular_file_and_size_constraints_precede_decoding(self):
        self.save(b" " * 4097)
        self.assertEqual(self.engine.inspect(True)["reason"], "preferences")
        blob = git("-C", self.source, "rev-parse", self.base + ":" + policy.PREFS)
        git("-C", self.source, "update-index", "--cacheinfo", f"120000,{blob},{policy.PREFS}")
        git("-C", self.source, "commit", "-q", "-m", "synthetic-symlink")
        held = self.engine.inspect(True)
        self.assertEqual((held["ready"], held["reason"]), (self.base, "preferences"))

    def test_offline_and_forced_failure_keep_previous_until_next_check(self):
        good = self.engine.inspect()
        with patch.object(self.engine, "fetch", side_effect=OSError("offline")):
            probe = self.engine.inspect(True, cache_failures=False)
            self.assertEqual(probe["status"], "keep_previous")
            self.assertEqual(self.engine.inspect()["status"], "cached")
            held = self.engine.inspect(True)
        self.assertEqual((held["ready"], held["options"], held["status"]),
                         (good["ready"], good["options"], "keep_previous"))
        with patch.object(self.engine, "fetch", side_effect=AssertionError("retry")):
            self.assertEqual(self.engine.inspect()["status"], "keep_previous")
        self.assertEqual(self.engine.inspect(True)["status"], "unchanged")

    def test_stale_writer_and_non_descendant_do_not_replace_accepted_decision(self):
        self.data["engine"]["priority"] = "integration"
        self.save()
        accept = self.engine.accept

        def interleave(refs, tip, ready):
            self.data["engine"]["priority"] = "counterexample"
            newer = self.save()
            second = policy.Reader(self.clone, "engine").inspect(True)
            self.assertEqual(second["ready"], newer)
            accept(refs, tip, ready)

        with patch.object(self.engine, "accept", interleave):
            stale = self.engine.inspect(True)
        self.assertEqual((stale["status"], stale["reason"], stale["options"]["priority"]),
                         ("keep_previous", "conflict", "counterexample"))
        with patch.object(self.engine, "fetch", return_value=self.base):
            rollback = self.engine.inspect(True)
        self.assertEqual((rollback["reason"], rollback["ready"]), ("lineage", stale["ready"]))
        self.assertEqual(self.engine.inspect(True)["ready"], stale["ready"])

    def test_refuses_legacy_state_before_network_or_writes(self):
        git("-C", self.clone, "update-ref", "refs/ael51/engine/ready", self.base)
        with patch.object(self.engine, "fetch", side_effect=AssertionError("unexpected fetch")):
            with self.assertRaises(ValueError):
                self.engine.inspect(True)
        self.assertFalse(self.engine.mark.exists())

    def test_wrong_head_and_redirected_git_directory_are_rejected(self):
        git("-C", self.clone, "switch", "-q", "-c", "sandbox")
        with self.assertRaises(ValueError):
            self.engine.inspect(True)
        with patch.dict(policy.os.environ, GIT_COMMON_DIR=str(self.source / ".git")):
            with self.assertRaises(ValueError):
                policy.Reader(self.clone, "review")

    def test_real_audit_replay_pins_new_and_inflight_tasks_and_holds_pause(self):
        audit = local("audit")
        self.assertEqual(policy.KEYS, audit.OPTIONS)
        first = self.engine.inspect()
        state = dict(next="test", pending=["check"], decision="keep", evidence="run1")
        ticket = dict.fromkeys(audit.PIN, "one")
        ticket.update(role="engine", purpose="work", risk="routine")
        old = dict(ticket=ticket, sync=first, state=state)
        with contextlib.closing(audit.database(self.root / "fixture.sqlite", "engine", "replay")) as db:
            audit.operate(db, "begin", old)
            self.data["engine"]["report"] = "evidence_first"
            tip = self.save()
            now = self.engine.inspect(True)
            second = dict(old, ticket=dict(ticket, task="two", input="two"), sync=now)
            self.assertEqual(audit.operate(db, "begin", second)["ticket"]["ready"], tip)
            with self.assertRaises(ValueError):
                audit.operate(db, "begin", dict(old, sync=now))
            for event, start in ((old, "conclusion"), (second, "evidence")):
                parts = dict.fromkeys(["conclusion", "next", "evidence", "limits"], "ok")
                layout = audit.operate(db, "render", dict(event, content=parts))
                self.assertEqual(layout["sections"][0]["kind"], start)
            controls = dict(pinned=self.base, paused=True, authorized=True, budget_available=True,
                            inflight=True, seq=0, pending=state["pending"])
            held = audit.operate(db, "restore", dict(old, control=controls))
            self.assertEqual(held, dict(status="hold", check=["pause"]))
            active = audit.operate(db, "restore", dict(old, control=dict(controls, paused=False)))
            self.assertEqual((active["ticket"]["ready"], active["options"]["report"]), (self.base, "brief"))

    def test_command_output_and_cache_corruption(self):
        self.engine.inspect()
        self.engine.mark.write_text("{", encoding="ascii")
        out = io.StringIO()
        with patch.object(sys, "argv", ["policy.py", "engine", "--repo", str(self.clone)]):
            with contextlib.redirect_stdout(out):
                self.assertEqual(policy.main(), 0)
        self.assertEqual(json.loads(out.getvalue())["ready"], self.base)
        self.assertEqual(self.engine.inspect()["status"], "cached")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--fixtures", type=Path)
    args, rest = parser.parse_known_args()
    FIXTURES = args.fixtures
    if FIXTURES:
        FIXTURES.mkdir(parents=True, exist_ok=True)
        FIXTURES = FIXTURES.resolve()
    unittest.main(argv=[sys.argv[0], *rest])
