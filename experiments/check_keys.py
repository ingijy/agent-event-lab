"""Public negative control for names that should never have accompanied a card."""
import argparse
from dataclasses import replace
from pathlib import Path

from eventlab.domain import Event
from eventlab.model import LocalModel
from .analyze_roles import check
from .host import session
from .mixed import Mixed
from .record import Meter, cost, fingerprint, write_line
from .report_roles import read, verify_host
from .run_guard import point
from .run_roles import warm

MODELS = ("llama3.1:8b", "llama3.2:latest")
HISTORY = "1f03beff78fff821906ceb90c429317baef6536d0ac6061918f8904d296e4716"
TEXTS = ("@我 样机演示提前，请到场", "@我 请在午饭前确认附表。", "@我 昨晚的清单已经核完，不用再看。")
KEYS = ("urgent", "routine", "k1")


def jobs():
    for i, text in enumerate(TEXTS):
        names = KEYS[i:] + KEYS[:i]
        for name in names:
            engine = Mixed("change", "会务")
            engine.arrive(Event(180, "inbox", name if name != "k1" else "urgent", 1, text))
            job = replace(engine.take(180), legacy_keys=name != "k1")
            if i == 0 and name == "urgent":
                check(fingerprint(job.messages()) == HISTORY, "original request changed")
            yield i, name, job


def run(path, name):
    if path.exists():
        raise FileExistsError(path)
    cases = list(jobs())
    check(len(cases) == 9 and name in MODELS, "invalid study configuration")
    with session(name) as (port, host, proc, warnings):
        model = LocalModel(name, port, timeout=45, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            write_line(f, kind="host", host=host, temperature=0, schema=model.structured, max_tokens=256)
            try:
                warm(model, f, "index")
                for sequence in (cases, cases[::-1]):
                    s = point(port, host, proc, warnings)
                    write_line(f, kind="sample", **s)
                    check(s["valid"], "resource guard")
                    for i, key, job in sequence:
                        meter = Meter(model)
                        try:
                            a = meter(job)
                        finally:
                            write_line(f, kind="choice", item=i, key=key, **meter.evidence())
                        check(not warnings and a.finish_reason == "stop" and a.usage
                              and 0 < a.usage[0] < host["context"], "incomplete generation")
                        job.select(a.text)
                write_line(f, kind="complete", warnings=warnings, runner_parallel=host["runner_parallel"])
            except Exception as exc:
                write_line(f, kind="abort", error=type(exc).__name__)
                raise


def analyze(path):
    rows, digest = read(path)
    h = rows[0]
    check([r["kind"] for r in rows] == ["host", "warmup"] + (["sample"] + ["choice"]*9)*2
          + ["complete"], "wrong schedule")
    check(h["host"]["model"] in MODELS and h["temperature"] == 0 and h["schema"] and h["max_tokens"] == 256
          and not rows[-1]["warnings"] and rows[-1]["runner_parallel"] == [1], "conditions")
    verify_host(h["host"], 1, h["host"]["model"])
    check(all(s["valid"] and s["runner_parallel"] == [1] and s["resident"]["size"] == s["resident"]["size_vram"]
              for s in rows if s["kind"] == "sample"), "placement")
    bill = cost([a for r in rows for a in r.get("attempts", [])])
    check(bill["calls"] == 19 and not bill["failed"] and not bill["missing"]
          and rows[1]["attempts"][0]["finish_reason"] == "stop", "charges")
    votes = {key: [] for key in KEYS}
    cases = list(jobs())
    for (i, key, job), row in zip(cases + cases[::-1], (r for r in rows if r["kind"] == "choice"), strict=True):
        a, = row["attempts"]
        check((row["item"], row["key"]) == (i, key) and a["keys"] == [job.events[0].key]
              and a["input_sha256"] == fingerprint(job.messages()) and a["finish_reason"] == "stop"
              and a["schema_sha256"] == fingerprint(job.response_schema()) and 0 < a["usage"][0] < 4096
              and a["key_format"] == ("source" if job.legacy_keys else "local-v1")
              and row["peak_client"] == 1, "wrong observation")
        votes[key].append((i, len(job.select(a["text"])), a["usage"]))
    return dict(sha256=digest, model=h["host"]["model"], bill=bill, warmup=cost(rows[1]["attempts"]), votes=votes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--run", choices=MODELS)
    args = parser.parse_args()
    if args.run:
        run(args.path, args.run)
    print(analyze(args.path))
