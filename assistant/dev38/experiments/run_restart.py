"""Exit a new child at each commit boundary. Never connect to an actual mailbox."""
import argparse
from contextlib import closing, contextmanager
from itertools import product
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys

from eventlab.attention import ALLOW, QUIET
from .outbox import CUTS, POLICIES, accept, deliver, initialize, restore
from .record import fingerprint, write_line

ROOT = Path(__file__).resolve().parents[1]
DBS = ("sender.sqlite3", "recipient.sqlite3")
MAIL = "加急来信 a @我 演示设备已到，请签收。"
CHANGES = {
    "same": (MAIL,),
    "withdraw": ("撤回来信 a",),
    "replace": ("来信 a @我 计划已变，请等待新安排。",),
    "handled": ("标为已处理 1",),
    "read": ("标为已读 1",),
    "revoke": (QUIET, ALLOW),
    "pause": ("暂停所有提醒", "恢复全部提醒"),
    "unmark": (MAIL.removeprefix("加急"), MAIL),
    "stable": (),
}


@contextmanager
def connect(path):
    def open_db(name):
        db = sqlite3.connect((path/name).resolve().as_uri()+"?mode=rw", uri=True)
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            db.close()
            raise RuntimeError("unexpected journal mode")
        return closing(db)
    with open_db(DBS[0]) as sender, open_db(DBS[1]) as recipient:
        yield sender, recipient


def worker(path, stream, policy, cut):
    # Only invoked by a dedicated interpreter, never exit the caller running the study.
    def stop(where):
        if cut == where:
            os._exit(91+CUTS.index(cut))

    with connect(Path(path)) as (sender, recipient):
        accept(sender, stream, "grant", ALLOW)
        accept(sender, stream, "mail", MAIL, stop)
        deliver(sender, recipient, stream, "mail", policy, stop)
    raise RuntimeError("did not reach selected exit")


def snapshot(sender, recipient, stream):
    engine, plans = restore(sender, stream)
    events = sender.execute("SELECT step,packet,line FROM inputs WHERE stream=? ORDER BY step", (stream,)).fetchall()
    states = sender.execute("SELECT packet,ref,body,state FROM outgoing WHERE stream=? ORDER BY ref", (stream,)).fetchall()
    effects = recipient.execute("SELECT packet,body FROM effects WHERE stream=? ORDER BY rowid", (stream,)).fetchall()
    if len(states) > 1 or any(row != ("mail", plans["mail"].body) for row in effects):
        raise ValueError("unexpected notification")
    rev = engine.by_ref.get(1)
    return dict(inputs=len(events), versions=len(engine.by_ref), active=len(engine.active),
                state=states[0][-1] if states else "absent", eligible=plans["mail"].eligible if plans else None,
                read=bool(rev and rev.read_at is not None), handled=bool(rev and rev.handled_at is not None),
                sender_hash=fingerprint((events, states)), effects=len(effects))


def resume(sender, recipient, stream, policy, change):
    new = accept(sender, stream, "mail", MAIL)
    for i, line in enumerate(CHANGES[change]):
        accept(sender, stream, f"change-{i}", line)
    outcomes = [deliver(sender, recipient, stream, "mail", policy) for _ in range(2)]
    return dict(change=change, first_ingest=new, attempts=outcomes, after=snapshot(sender, recipient, stream))


def branches(sender, recipient, stream, policy):
    before = snapshot(sender, recipient, stream)
    results = []
    for name in CHANGES:
        if name == "stable":
            continue
        with closing(sqlite3.connect(":memory:")) as left, closing(sqlite3.connect(":memory:")) as right:
            sender.backup(left)
            recipient.backup(right)
            if snapshot(left, right, stream) != before:
                raise ValueError("backup mismatch")
            results.append(resume(left, right, stream, policy, name))
    results.append(resume(sender, recipient, stream, policy, "stable"))
    return before, results


def healthy(sender, recipient):
    return all(c.execute("PRAGMA integrity_check").fetchall() == [("ok",)] for c in (sender, recipient))


def path_for(name):
    if not name or Path(name).name != name or name in (".", "..") or not name.isascii() or not name.replace("-", "").isalnum():
        raise ValueError("use a fresh directory name of letters, digits and hyphens")
    folder = ROOT / "local" / name
    if folder.resolve().parent != ROOT / "local":
        raise ValueError("only create under the project's local directory")
    return folder


def write_exit(file, trial, policy, cut, code, before, outcomes, reopened):
    write_line(file, kind="restart", trial=trial, policy=policy, cut=cut, code=code,
               before=before, outcomes=outcomes, reopened=reopened)


def run(name):
    path = path_for(name)
    path.mkdir(parents=True, exist_ok=False)
    for db in DBS:
        (path/db).touch(exist_ok=False)
    with connect(path) as (sender, recipient):
        initialize(sender, recipient)
    with (path/"restart.jsonl").open("x", encoding="utf-8", newline="\n") as file:
        write_line(file, kind="start", python=platform.python_version(), os=platform.system(), sqlite=sqlite3.sqlite_version,
                   settings=dict(journal="delete", synchronous="FULL"), stream_hash=fingerprint([ALLOW, MAIL, CHANGES]))
        for stream, (policy, cut) in enumerate(product(POLICIES, CUTS)):
            cmd = "import sys;from experiments.run_restart import worker;worker(sys.argv[1],int(sys.argv[2]),*sys.argv[3:])"
            child = subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", "-c", cmd,
                                    str(path), str(stream), policy, cut], cwd=ROOT, timeout=15)
            if child.returncode != 91+CUTS.index(cut):
                write_line(file, kind="failed", trial=stream, code=child.returncode)
                raise RuntimeError("unplanned exit")
            with connect(path) as (sender, recipient):
                if not healthy(sender, recipient):
                    raise RuntimeError("invalid store after restart")
                before, outcomes = branches(sender, recipient, stream, policy)
            with connect(path) as (sender, recipient):
                reopened = snapshot(sender, recipient, stream)
                if reopened != outcomes[-1]["after"] or not healthy(sender, recipient):
                    raise RuntimeError("inconsistent second open")
            write_exit(file, stream, policy, cut, child.returncode, before, outcomes, reopened)
            print(stream, policy, cut, before["state"], before["effects"], reopened["effects"], flush=True)
        write_line(file, kind="complete", streams=len(POLICIES)*len(CUTS),
                   store_bytes=[(path/f).stat().st_size for f in DBS])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name", help="new directory name under local/")
    run(p.parse_args().name)
