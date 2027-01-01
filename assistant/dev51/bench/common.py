"""Check common work in the public dev7 traces. Never run the provider or the benchmark."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys


PINS = ("4f764c3dcaef3cc087bead72d26ab9855f7011dc33dbdce57836e125992e7357",
        "870322bb1207590650c7491c3fdaab71caff9a139efe3823158ba614a448bfe4")
TOTAL_RAW, TOTAL_FOCUS = 12256, 664  # Published dev7 totals from the dev8 bench README.


def require(ok, name):
    if not ok:
        raise ValueError(name)


def read(path, digest):
    b = path.read_bytes()
    require(sha256(b).hexdigest() == digest, path.name)
    return b


def signature(x):
    return sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()


def check(bench):
    messages, chat_events, usage, locks = set(), set(), set(), set()
    samples, quiet, arrivals = defaultdict(set), [], defaultdict(list)
    for slots, pin in enumerate(PINS, 1):
        base = bench / "evidence" / f"s{slots}"
        seal = json.loads(read(base / "seal.json", pin))
        cfg = json.loads(read(base / "lock.json", seal["lock.json"]))
        monitor = [json.loads(b) for b in read(base / "monitor.jsonl", seal["monitor.jsonl"]).splitlines()]
        host = monitor[1]["host"]
        require(host["sha256"] == cfg["weights"] and host["slots"] == slots
                and host["context"] == cfg["context"] and not host["cloud"], "warmup host")
        locks.add(tuple(cfg[k] for k in ("model", "weights", "context", "temperature", "output_limit")))
        rows = [json.loads(b) for b in read(base / "trials.jsonl", seal["trials.jsonl"]).splitlines()]
        require([r["spec"] for r in rows] == cfg["order"] and cfg["slots"] == slots, "plan")
        volume, sources, peaks, background = Counter(), Counter(), defaultdict(list), {}
        for row in rows:
            s, d = row["spec"], row["data"]
            method, scene = s["method"], s["scene"]
            samples[scene].add(s["sha256"])
            arrivals[scene].append(d["accepted_ns"])
            peaks[method].append(d["peak"])
            jobs = d["attempts"]
            volume[method] += len(jobs)
            require(all(len(a["reply"]["usage"]) == 2 and min(a["reply"]["usage"]) > 0
                        for a in jobs), "usage")
            chat, = [a for a in jobs if a["job"]["kind"] == "chat"]
            job = chat["job"]
            event, = job["events"]
            require(job["schema"] is None and len(job["messages"]) == 2 and
                    job["messages"][1] == dict(role="user", content=event["value"]), "chat input")
            messages.add(signature(job["messages"]))
            chat_events.add(signature(event))
            usage.add(tuple(chat["reply"]["usage"]))
            others = [a for a in jobs if a["job"]["kind"] == "event"]
            events = [e for a in others for e in a["job"]["events"]]
            if method in ("raw", "raw_batch"):
                require(len(events) + 5 == len(d["accepted_ns"]), "three questions and two controls")
                background[scene, method] = Counter(map(signature, events))
            else:
                require(len(jobs) == 1, "unexpected rule-method request")
            if method == "raw":
                require(all(len(a["job"]["events"]) == 1 for a in others), "not per arrival")
                sources.update(e["source"] for e in events)
                if scene == "quiet":
                    quiet.append(sum(sum(a["reply"]["usage"]) for a in others))
        require(all(background[scene, "raw"] == background[scene, "raw_batch"] for scene in samples),
                "different external inputs")
        require(monitor[-1]["phase"] == "closed" and monitor[-1]["attempts"] == sum(volume.values()) + 1,
                "one warmup plus measured calls")
        print("并发上限", slots, "请求", dict(volume), "逐条来源", dict(sources),
              "各路达到两并发的场数", {k: v.count(2) for k, v in peaks.items()})
    require(len(locks) == 1 and len(samples) == 4 and all(len(v) == 1 for v in samples.values()), "locks")
    require(len(messages) == len(chat_events) == len(usage) == 1 and quiet == [256, 256], "shared work")
    common = sum(next(iter(usage)))
    require(common * 8 == TOTAL_FOCUS, "published common cost")
    print("同一排程位置的最大入站差（毫秒）",
          {s: max(max(col)-min(col) for col in zip(*rows, strict=True))/1e6 for s,rows in arrivals.items()})
    print("32 次普通请求仅一种消息、一种输入事件。每次输入和输出", next(iter(usage)))
    for name, fixed, n in (("安静单场", quiet[0], 1), ("整体八场", TOTAL_RAW - TOTAL_FOCUS, 8)):
        limit = fixed // (4 * n)
        print(name, "逐条外部判断用量", fixed, "共同成本达到此值仍省八成", limit,
              {q: f"{fixed / (fixed + n*q):.4%}" for q in (common, limit, limit+1)})


if __name__ == "__main__":
    check(Path(sys.argv[1]))
