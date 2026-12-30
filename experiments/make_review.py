"""Build an offline, shareable teaching page from public synthetic trials only."""
import argparse
import json
from pathlib import Path

from eventlab.scoring import percentile
from .analyze_roles import analyze
from .corpus import data
from .record import cost
from .run_roles import EXAMPLE

HERE = Path(__file__).parent
TRUTH = HERE / "example-answers.json"
EVIDENCE = HERE.parent / "evidence"


def card_trial(row, need, size, gap):
    calls = row["attempts"]
    alerts = {int(n["key"].split("-")[-1]): n["at"] for n in row["alerts"]}
    decisions = {}
    for call in calls:
        if call["kind"] != "event":
            continue
        for index, key in enumerate(call["keys"]):
            i = int(key[2:])
            decisions[i] = dict(in_batch=index + 1, batch=len(call["keys"]), reply=call["text"],
                                start_ms=round(call["start_ms"]), end_ms=round(call["end_ms"]),
                                tokens=sum(call["usage"]))
    delayed = [alerts[i] - i * gap for i in need if i in alerts]
    correct = sum(t <= 1500 for t in delayed)
    return dict(tokens=cost(calls)["known"], calls=len(calls), timely=correct,
                late=len(delayed) - correct, missed=len(need - alerts.keys()), fp=len(alerts.keys() - need),
                chat_p95=percentile([a["done"] for a in row["chats"]], .95),
                decisions=[dict(alert=alerts.get(i), **decisions.get(i, {})) for i in range(size)])


def dataset():
    source, digest = data(EXAMPLE)
    truth, _ = data(TRUTH)
    example, = source
    needs = [[i - 1 for i in p["need"]] for p in truth[0]]
    trials = {}
    for model in ("3b", "8b"):
        for protocol, tag in [("index", "1"), ("vote", "vote")]:
            path = EVIDENCE / f"public-{model}-{tag}.jsonl"
            summary = analyze(path, EXAMPLE, TRUTH)
            if summary["protocol"] != protocol or summary["rounds"] != 1 or summary["gap"] != 30:
                raise ValueError("unexpected public record")
            if any(not v["valid_for_ratio"] for v in summary["policies"].values()):
                raise ValueError("incomplete public comparison")
            rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
            for r in rows:
                if r["kind"] == "trial" and r["policy"] != "idle":
                    key = f"{r['case']}-{model}-{protocol}-{r['policy']}"
                    trials[key] = card_trial(r, set(needs[r["case"]]), len(example["messages"]), 30)
    if len(trials) != 32:
        raise ValueError("expected every role, model, format and policy")
    return dict(**example, need=needs, trials=trials, digest=digest)


def render():
    template = (HERE / "review.html").read_text(encoding="utf-8")
    payload = json.dumps(dataset(), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return template.replace("__PUBLIC_DATA__", payload.replace("<", "\\u003c"))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    page = render()
    with args.out.open("x", encoding="utf-8", newline="\n") as out:
        out.write(page)
    print(args.out)
