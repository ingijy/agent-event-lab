"""Post-hoc sensitivity, never used to choose deliveries or grade a trial."""
from collections import Counter
from fractions import Fraction

from .analyze_roles import check


def cheapest(costs):
    """Exact w >= 0 for which FP + w * missed is minimal. Endpoints include ties."""
    winners = {}
    for name, (fp, missed) in costs.items():
        lo, hi = Fraction(0), None
        for other, failures in costs.values():
            if missed == failures:
                if fp > other:
                    break
                continue
            cross = Fraction(other - fp, missed - failures)
            if missed > failures:
                hi = cross if hi is None else min(hi, cross)
            else:
                lo = max(lo, cross)
        else:
            if hi is None or lo <= hi:
                winners[name] = [str(lo), None if hi is None else str(hi)]
    return winners


def decisions(groups):
    """Apply only C's admission mask to the actual A decisions. No fabricated timestamps."""
    c = Counter(a_tp=0, a_fp=0, masked_tp=0, masked_fp=0, c_tp=0, c_fp=0,
                gained=0, lost=0, added_false=0, removed_false=0)
    for group in groups:
        a, trial = group["A"], group["C"]
        truth = a["need"]
        original, actual = set(a["chosen"]), set(trial["chosen"])
        mask = original - trial["excluded"]
        check(truth == trial["need"] and not actual & trial["excluded"], "invalid paired decisions")
        for name, selected in (("a", original), ("masked", mask), ("c", actual)):
            c[name + "_tp"] += len(selected & truth)
            c[name + "_fp"] += len(selected - truth)
        c.update(gained=len((actual-mask) & truth), lost=len((mask-actual) & truth),
                 added_false=len(actual-mask-truth), removed_false=len(mask-actual-truth))
    return dict(c)


def describe(summary, groups):
    projection = decisions(groups)
    flips = sum(projection[k] for k in ("gained", "lost", "added_false", "removed_false"))
    # Input and schema hashes of each shared singleton were matched by audit_pairs.
    check(flips <= summary["audit"]["changed_single_outputs"], "unexplained delivery flips")
    rows = {arm: m["group"] for arm, m in summary["methods"].items()}
    for arm in ("A", "C"):
        for key in ("tp", "fp"):
            check(projection[arm.lower()+"_"+key] == rows[arm][key], "different totals")
    by_loss = {}
    for key in ("tp", "in_time"):
        costs = {arm: (r["fp"], r["positives"]-r[key]) for arm, r in rows.items()}
        by_loss[key] = cheapest(costs)
    scenes = []
    for event in summary["changes"]["ED"]["by_scene"]:
        # E admitted all eligible messages. Keep the counts even if the quotient is undefined.
        d = {k: event[k] for k in ("removed_false", "lost", "timely_lost")}
        for field in ("lost", "timely_lost"):
            d["per_"+field] = str(Fraction(d["removed_false"], d[field])) if d[field] else None
        scenes.append(d)
    return dict(selection=projection, lowest_loss=by_loss, direct_to_batch=scenes)


def diagnose(summary, groups):
    return dict(sha256=summary["sha256"],
                datasets={name: describe(s, groups[name]) for name, s in summary["datasets"].items()})
