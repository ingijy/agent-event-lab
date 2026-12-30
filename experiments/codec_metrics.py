"""Pair the same role and source exposures; check membership before attributing latency."""
from .analyze_guard import distribution
from .analyze_mixed import contrast, summarize
from .analyze_roles import check


def describe(row):
    run = row["run"]
    groups, other = {}, {}
    for c, a in zip(run["calls"], row["attempts"], strict=True):
        if a["keys"][0].startswith("m-"):
            keys = tuple(a["keys"])
            check(keys not in groups, "duplicate group request")
            groups[keys] = (a["usage"][1], c["end"] - c["start"])
        else:
            other[a["input_sha256"]] = a.get("schema_sha256")
    busy = [any(c["kind"] != "chat" and c["start"] <= q["at"] < c["end"] for c in run["calls"])
            for q in run["chats"] if not q.get("route")]
    return dict(batches=groups, other=other, busy=busy)


def differences(reference, variant):
    check(len(reference) == len(variant), "missing pair")
    result = dict(same_batches=0, same_other=0, corrected=0, broken=0, rescued=0, lost=0, fewer_fp=0, new_fp=0)
    generation, duration, answers = [], [], []
    for a, b in zip(reference, variant, strict=True):
        check(a["need"] == b["need"] and a["excluded"] == b["excluded"], "different task")
        result["same_other"] += a["other"] == b["other"]
        result["same_batches"] += a["batches"].keys() == b["batches"].keys()
        for key in a["batches"].keys() & b["batches"].keys():
            x, y = a["batches"][key], b["batches"][key]
            generation.append(y[0] - x[0])
            duration.append(y[1] - x[1])
        answers.extend(y - x for x, y in zip(a["done"], b["done"], strict=True))
        add, remove = b["chosen"].keys() - a["chosen"].keys(), a["chosen"].keys() - b["chosen"].keys()
        result["rescued"] += len(add & a["need"])
        result["lost"] += len(remove & a["need"])
        result["fewer_fp"] += len(remove - a["need"])
        result["new_fp"] += len(add - a["need"])
    result.update(corrected=result["rescued"] + result["fewer_fp"], broken=result["lost"] + result["new_fp"],
                  generated_delta=distribution(generation), duration_delta=distribution(duration),
                  shorter=sum(v < 0 for v in duration), question_delta=distribution(answers),
                  faster=sum(v < 0 for v in answers), slower=sum(v > 0 for v in answers))
    return result


def report(trials):
    output, comparisons = {}, {}
    for fmt in ("vote", "bool"):
        group = {}
        for arm in ("change", "local", "filter"):
            records = trials[arm, fmt]
            item = summarize(records)
            batches = [b for r in records for b in r["batches"].values()]
            item.update(batch_output=distribution([b[0] for b in batches]),
                        occupancy=distribution([b[1] for b in batches]),
                        busy=sum(sum(r["busy"]) for r in records))
            group[arm] = item
            item["relative"] = contrast(item, group["change"])
        output[fmt] = group
    for arm in ("change", "local", "filter"):
        comparisons[arm] = differences(trials[arm, "vote"], trials[arm, "bool"])
    return dict(methods=output, comparison=comparisons)


def encounters(row):
    """Compare foreground arrival to distinct recorded batches. No prediction or re-timing."""
    from .run_joint import clock_bounds

    calls = row["run"]["calls"]
    attempts = row["attempts"]
    low, high = clock_bounds(calls, attempts, row["elapsed_ms"])
    groups = [(c, a) for c, a in zip(calls, attempts, strict=True) if a["keys"][0].startswith("m-")]
    result = {}
    for q in row["run"]["chats"]:
        if q.get("route"):
            continue
        t = q["at"]
        held = [i for i, (c, _) in enumerate(groups, 1) if c["start"] <= t < c["end"]]
        # Report ambiguity if a feasible origin places a client boundary on the other side.
        certain = [i for i, (_, a) in enumerate(groups, 1)
                   if a["start_ms"] + .001 <= t + low and t + high < a["end_ms"] - .001]
        possible = [i for i, (_, a) in enumerate(groups, 1)
                    if a["start_ms"] - .001 <= t + high and t + low < a["end_ms"] + .001]
        check(len(held) <= 1, "multiple blockers in one slot")
        result[t] = (held[0] if held else 0, q["wait"], q["done"] - q["wait"], q["done"],
                     held == certain == possible)
    return result


def show_encounters(path, root):
    from .analyze_mixed import analyze
    from .report_roles import read

    summary = analyze(path, root, codec=True)
    rows, digest = read(path)
    check(digest == summary["sha256"], "source changed during analysis")
    matched = {}
    for row in rows:
        if row["kind"] != "trial" or row["arm"] == "change":
            continue
        for t, details in encounters(row).items():
            key = (row["dataset"], row["arm"], row["case"], t)
            matched.setdefault(key, {})[row["encoding"]] = details
    print("set arm case nominal_ms | vote / bool: group_batch(0=none), wait, after_start, done, client_match | delta")
    for key, values in sorted(matched.items()):
        a, b = values["vote"], values["bool"]
        print(*key, "|", *a, "/", *b, "|", b[3] - a[3])


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    show_encounters(parser.parse_args().file, Path(__file__).resolve().parents[1])
