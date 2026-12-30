"""A public, non-scheduling control for silent length-one responses."""
import argparse
from itertools import product
import json
from pathlib import Path

from eventlab.domain import Event
from eventlab.model import LocalModel
from .analyze_mixed import laws
from .analyze_roles import check
from .codec import CONTRACT, EncodingTrial, Flags
from .host import session
from .record import Meter, cost, fingerprint, write_line
from .report_roles import read, verify_host
from .run_guard import point
from .run_mixed import SOURCE, prepare
from .run_roles import warm

ROOT = Path(__file__).resolve().parents[1]
BUDGET = 193


class Inverted(Flags):
    def messages(self):
        msg = super().messages()
        suffix = "应提醒写true，否则写false。"
        if not CONTRACT.endswith(suffix):
            raise ValueError("original contract changed")
        prompt = msg[0]["content"]
        msg[0]["content"] = prompt.removesuffix(suffix) + "应提醒写false，否则写true。"
        return msg


def order():
    cells = list(product((2, 4, 8, 10), (0, 1), ("alone", "first", "last"),
                         (False, True), (True, False)))
    for n, sequence in enumerate((cells, reversed(cells))):
        for target, role, place, invert, schema in sequence:
            yield dict(repeat=n, target=target, role=role, place=place, invert=invert, schema=schema)


def build(example, spec):
    e = EncodingTrial("local", example["profiles"][spec["role"]], "bool")
    text, neutral = example["messages"][spec["target"]-1], example["messages"][0]
    batch = {"alone": [text], "first": [text, neutral], "last": [neutral, text]}[spec["place"]]
    for i, value in enumerate(batch):
        e.arrive(Event(0, "group", f"m-{i}", 1, value))
    e.flush(240)
    job = e.take(240)
    return Inverted(**vars(job)) if spec["invert"] else job


def decode(raw, size, spec):
    try:
        values = json.loads(raw)
    except ValueError:
        return None
    if type(values) is not list or len(values) != size or any(type(v) is not bool for v in values):
        return None
    return values[-1 if spec["place"] == "last" else 0]


def run(path):
    if path.exists():
        raise FileExistsError(path)
    example, = prepare("example", ROOT)["example"]
    name = "llama3.1:8b"
    with session(name) as (port, host, proc, warnings):
        clients = {active: LocalModel(name, port, timeout=45, structured=active) for active in (True, False)}
        with path.open("x", encoding="utf-8", newline="\n") as f:
            write_line(f, kind="host", host=host, temperature=0, max_tokens=256, source=SOURCE["example"][1])
            try:
                warm(clients[True], f, "index")
                for i, cell in enumerate(order(), 1):
                    if i >= BUDGET:
                        raise RuntimeError("budget exceeded")
                    if (i-1) % 24 == 0:
                        health = point(port, host, proc, warnings)
                        write_line(f, kind="sample", **health)
                        if not health["valid"]:
                            raise RuntimeError("resource stop")
                        print("completed", i-1, flush=True)
                    job = build(example, cell)
                    meter = Meter(clients[cell["schema"]])
                    try:
                        reply = meter(job)
                    finally:
                        write_line(f, kind="decision", cell=cell,
                                   sent_schema=(meter.provider.structured and job.kind == "event"),
                                   **meter.evidence())
                    if (warnings or reply.finish_reason != "stop" or not reply.usage
                            or reply.usage[0] >= host["context"]):
                        raise RuntimeError("incomplete generation")
                write_line(f, kind="complete", warnings=warnings, runner_parallel=host["runner_parallel"])
            except Exception as exc:
                write_line(f, kind="abort", error=type(exc).__name__)
                raise


def pair(a, b, swap=False):
    matched = [(x, y) for x, y in zip(a, b, strict=True) if x is not None and y is not None]
    return dict(total=len(a), both_valid=len(matched), bit_changes=sum(x != y for x, y in matched),
                decision_changes=sum(x != (y ^ swap) for x, y in matched))


def analyze(path):
    rows, digest = read(path)
    check([r["kind"] for r in rows] == ["host", "warmup"] + (["sample"]+["decision"]*24)*8
          + ["complete"], "incomplete sequence")
    h = rows[0]
    verify_host(h["host"], 1, "llama3.1:8b")
    check(h["temperature"] == 0 and h["source"] == SOURCE["example"][1] and h["max_tokens"] == 256
          and not rows[-1]["warnings"] and rows[-1]["runner_parallel"] == [1], "different conditions")
    check(all(r["valid"] and r["runner_parallel"] == [1] and r["resident"]["size"] == r["resident"]["size_vram"]
              for r in rows if r["kind"] == "sample"), "invalid placement")
    bill = cost([a for r in rows for a in r.get("attempts", [])])
    check(bill["calls"] == BUDGET and not bill["failed"] and not bill["missing"]
          and rows[1]["attempts"][0]["finish_reason"] == "stop", "billing")
    sources = prepare("example", ROOT)
    example, = sources["example"]
    truth = laws(ROOT, sources)["example"]
    results = {}
    for cell, row in zip(order(), (r for r in rows if r["kind"] == "decision"), strict=True):
        a, = row["attempts"]
        job = build(example, cell)
        # Meter stores the candidate schema even for an unconstrained call.
        # Record the realized client setting separately from the assignment.
        check(cell == row["cell"] and row["sent_schema"] is cell["schema"]
              and a["input_sha256"] == fingerprint(job.messages())
              and a["schema_sha256"] == fingerprint(job.response_schema()) and row["peak_client"] == 1
              and a["finish_reason"] == "stop" and 0 < a["usage"][0] < 4096, "request mismatch")
        bit = decode(a["text"], len(job.events), cell)
        key = (cell["place"], cell["invert"], cell["schema"], cell["repeat"], cell["target"], cell["role"])
        results[key] = bit

    def group(place, invert, schema, rounds=(0, 1)):
        return [results[place, invert, schema, n, target, role]
                for n, target, role in product(rounds, (2, 4, 8, 10), (0, 1))]

    expected = [target-1 in truth[role] for _, target, role in product((0, 1), (2, 4, 8, 10), (0, 1))]
    table = []
    for place, invert, schema in product(("alone", "first", "last"), (False, True), (True, False)):
        bits = group(place, invert, schema)
        voted = [None if v is None else v ^ invert for v in bits]
        hits = sum(bool(x) and y for x, y in zip(voted, expected))
        fp = sum(bool(x) and not y for x, y in zip(voted, expected))
        table.append(dict(place=place, inverted=invert, schema=schema, raw_true=bits.count(True),
                          valid=len(bits)-bits.count(None), positives=sum(expected), tp=hits, fp=fp,
                          missed_positive=sum(expected)-hits, total=len(bits),
                          repeats=pair(group(place, invert, schema, (0,)), group(place, invert, schema, (1,))),
                          polarity=pair(bits, group(place, not invert, schema), swap=True),
                          constrained=pair(bits, group(place, invert, not schema))))
    return dict(sha256=digest, total=bill, warmup=cost(rows[1]["attempts"]), table=table)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("file", type=Path)
    action = p.add_mutually_exclusive_group()
    action.add_argument("--run", action="store_true")
    action.add_argument("--check", type=Path)
    action.add_argument("--out", type=Path)
    args = p.parse_args()
    if args.run:
        run(args.file)
    result = analyze(args.file)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write("\n")
    if args.check:
        check(result == json.loads(args.check.read_text(encoding="utf-8")), "control summary mismatch")
    print(result["total"])
    print("place invert schema valid true tp fp repeat_flips polarity_flips format_flips (valid pairs only)")
    for row in result["table"]:
        print(*(row[k] for k in ("place", "inverted", "schema", "valid", "raw_true", "tp", "fp")),
              *(row[k]["decision_changes"] for k in ("repeats", "polarity", "constrained")))
