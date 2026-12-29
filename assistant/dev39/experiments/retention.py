"""An opt-in memory tradeoff for closed group summaries. Synthetic inputs only."""
import argparse
import gc
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import tracemalloc

from eventlab.domain import State
from eventlab.runtime import Engine
from .endurance import MARKS, SINKS, CounterSink, post, tick
from .record import write_line


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).digest()


class DiskIndex:
    """Single-session version cache. Reject existing files; never claim crash recovery."""
    def __init__(self, path):
        self.path = path
        with path.open("xb"):
            pass
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA cache_size = -512")
        self.db.execute("CREATE TABLE versions (k TEXT PRIMARY KEY, v TEXT, value_hash BLOB) WITHOUT ROWID")
        self.written = 0

    def get(self, key):
        row = self.db.execute("SELECT v,value_hash FROM versions WHERE k=?", (key,)).fetchone()
        return (int(row[0]), row[1]) if row else None

    def __setitem__(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO versions VALUES (?,?,?)", (key, str(value[0]), value[1]))
        self.written += 1
        if self.written % 512 == 0:
            self.db.commit()

    def __len__(self):
        return self.db.execute("SELECT COUNT(*) FROM versions").fetchone()[0]

    def close(self):
        self.db.commit()
        self.db.close()


class IndexedState(State):
    def __init__(self, index):
        super().__init__()
        self.index = index

    def apply(self, event):
        if event.source == "group" and ("group", event.key) not in self.latest:
            record = self.index.get(event.key)
            if record and event.seq <= record[0]:
                self.expire(event.at)
                if event.seq < record[0]:
                    return None, "同源乱序"
                if digest(event.value) == record[1]:
                    return None, "重复投递"
                return None, "同版本冲突，保留原记录"
        return super().apply(event)


class ArchiveEngine(Engine):
    """Only the closed-digest consumer. This is not a searchable inbox or a lifecycle ledger."""
    def __init__(self, index):
        super().__init__("rule_first")
        self.state = IndexedState(index)

    def finish(self, job, start, end, reply):
        count = len(self.out["digests"])
        super().finish(job, start, end, reply)
        if job.kind != "digest" or len(self.out["digests"]) == count:
            return
        for event in job.events:
            key = ("group", event.key)
            if (event.source == "group" and event.key != "gate" and self.state.latest.get(key) == event
                    and event.key not in self.state.digest and "group/" + event.key not in self.state.cards):
                self.state.index[event.key] = (event.seq, digest(event.value))
                self.state.latest.pop(key)


class HashSink(CounterSink):
    def __init__(self):
        super().__init__()
        self.hasher = hashlib.sha256()

    def append(self, row):
        super().append(row)
        self.hasher.update(json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n")


def bench(mode, path, n):
    import psutil

    proc = psutil.Process()
    start_rss = proc.memory_info().rss
    start, cpu = time.perf_counter(), time.process_time()
    tracemalloc.start(1)
    index = DiskIndex(path) if mode == "disk" else {}
    try:
        engine = Engine("rule_first") if mode == "original" else ArchiveEngine(index)
        engine.out.update({key: HashSink() for key in SINKS})
        points = []
        for i in range(n):
            e = post(i, True)
            engine.arrive(e)
            tick(engine, e.at)
            if i + 1 not in MARKS:
                continue
            if i + 1 == n and engine.timer() is not None:
                tick(engine, engine.timer())
            if mode == "disk":
                index.db.commit()
            gc.collect()
            live, peak = tracemalloc.get_traced_memory()
            if psutil.virtual_memory().available < 1500 * 2**20 or peak >= 300 * 2**20:
                raise RuntimeError("memory stop")
            points.append(dict(events=i+1, live=live, peak=peak, rss_delta=proc.memory_info().rss - start_rss,
                               disk_bytes=path.stat().st_size if mode == "disk" else 0,
                               archived=len(index), latest=len(engine.state.latest), active=len(engine.state.cards),
                               seen=len(engine.seen), elapsed_s=round(time.perf_counter()-start, 3),
                               cpu_s=round(time.process_time()-cpu, 3)))
        if engine.timer() is not None or engine.pending or engine.out["invalid"]:
            raise RuntimeError("replay incomplete")
        return dict(mode=mode, points=points,
                    outputs={k: [len(engine.out[k]), engine.out[k].hasher.hexdigest()] for k in SINKS})
    finally:
        tracemalloc.stop()
        if mode == "disk":
            index.close()


def compare(out, path, n):
    if path.exists():
        raise FileExistsError(path)
    previous = None
    with out.open("x", encoding="utf-8", newline="\n") as f:
        for mode in ("original", "memory", "disk"):
            cmd = [sys.executable, "-B", "-m", "experiments.retention", "--n", str(n),
                   "--child", mode, "--database", str(path)]
            row = json.loads(subprocess.check_output(cmd, timeout=240))
            write_line(f, **row)
            if previous is not None and row["outputs"] != previous:
                raise RuntimeError("trace changed")
            previous = row["outputs"]
            print(mode, row["points"][-1], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--database", type=Path, required=True)
    p.add_argument("--n", type=int, choices=MARKS, default=86400)
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument("--child", choices=["original", "memory", "disk"])
    action.add_argument("--out", type=Path)
    a = p.parse_args()
    if a.child:
        print(json.dumps(bench(a.child, a.database, a.n)))
    else:
        compare(a.out, a.database, a.n)
