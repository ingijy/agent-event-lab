"""One cold start per case. The SDK only sees host facts and grants, never the answer file."""
from collections import Counter
from pathlib import Path
import argparse
import json

from eventlab.hub import EventHub, Feed
from eventlab.session import Session
from eventlab import replay


class LocalDesk(EventHub):
    # Time is synthetic; a marker at 50 is expired before 100.
    now = 100

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if not self.due(self.now):
            if deadline is None:
                self.close()
            else:
                self.now = max(self.now, deadline)


def run(case, route, entry):
    name, key = case["account"], case["key"]
    deps = tuple(map(tuple, case["requires"]))
    sources = {feed for feed, _ in deps} | {r["account"] for r in case["rows"]}
    assert name not in sources and len(deps) == len(set(deps))
    # An exact per-session bijection. Never infer a join by a similar spelling.
    labels = {n: "s"+str(i) for i,n in enumerate(sorted(sources))}
    keys = {n: "k"+str(i) for i,n in enumerate(sorted(
        {k for _, k in deps} | {r["key"] for r in case["rows"]}))}
    alias = {v: k for k,v in keys.items()}
    data = {(r["account"], r["key"]): r for r in case["rows"]}
    assert len(data) == len(case["rows"])
    task = dict(participants=case["person"], version=1, text=case["text"],
                requires=[(labels[n], keys[k]) for n,k in deps])
    stats, writes, lookups, reports, issues = Counter(), [], [], [], []

    def status(name):
        def fetch(k):
            ref = (name, alias[k])
            stats["status_read"] += 1
            lookups.append(ref)
            row = data[ref]
            return dict(rev=1, phase=row["state"], valid_until=50 if row["expired"] else None)

        def allow(person,k,version,purpose):
            stats["upstream_" + purpose] += 1
            return (person=="me" and version==1 and purpose=="status"
                    and data[name, alias[k]]["read"] is True)

        return Feed(fetch, allow, columns={"version":"rev","state":"phase","until":"valid_until"})

    def get(k):
        assert k == "item"
        stats["task_read"] += 1
        return task

    def grant(user,k,version,purpose):
        stats["task_" + purpose] += 1
        return (user,k,version)==("me","item",1) and purpose in ("push","read","invalidate")

    feeds = {labels[n]:status(n) for n in sorted(sources)}
    feeds["inbox"] = Feed(get, grant)
    links = [("inbox", labels[n]) for n in sorted(sources)]
    opts = {"status_links":links} if route=="linked" else {}
    hub = LocalDesk("me", feeds, **opts)
    session = Session(hub, track_mail=True, work="local", capture=True, window=20,
                      receiver=lambda n:writes.append([n.kind,n.at,n.text]) is None)

    def submit(n,k):
        port = hub.port(n)
        reports.append([n,k])
        accepted = port.notify(k) if entry=="notify" else port.refresh([k])
        issues.extend(a.issue for a in accepted if a.issue)

    if route=="preload" and case["person"]=="me":
        # Strong existing workaround: the host knows all explicit edges and
        # emits only those status records, never scans the whole registry.
        for n,k in deps:
            submit(labels[n],keys[k])
    submit("inbox","item")
    result = session.run(None, max_calls=0)
    assert result["calls"] == 0 and result["visible"] == len(writes)
    if session.events:
        assert result == replay.verify(*replay.snapshot(session))
    else:
        # A failed admission can leave no event for the standard replay.
        # Keep the input, issue and missing display in the denominator.
        assert result["received"] == 0 and not writes
    return dict(id=case["id"], route=route, entry=entry, writes=writes, reports=len(reports),
                issues=issues, counters=stats, outside=sum(p not in deps for p in lookups),
                wrong=sum(k!="push" or case["text"] not in t for k,_,t in writes), replay=bool(session.events))


def collect(cases,routes):
    return [run(c,r,e) for c in cases for r in routes for e in ("notify","refresh")]


def score(rows, truth):
    wanted = {q["id"]:q["push"] for q in truth}
    assert len(wanted)==len(truth) and all(type(v) is bool for v in wanted.values())
    report = {}
    for mode in sorted({r["route"] for r in rows}):
        group = [r for r in rows if r["route"]==mode]
        one = [r for r in group if r["entry"]=="notify"]
        assert set(q["id"] for q in one)==set(wanted) and len(group)==2*len(one)==2*len(wanted)
        assert [dict(q,entry="notify") for q in group if q["entry"]=="refresh"]==one
        pos = sum(wanted.values())
        calls = Counter()
        for q in one:
            calls.update(q["counters"])
        report[mode] = dict(n=len(one), needed=pos, quiet=len(one)-pos,
            received=sum(wanted[r["id"]] and bool(r["writes"]) and not r["wrong"] for r in one),
            extra=sum(not wanted[r["id"]] and bool(r["writes"]) for r in one),
            errors=[r["id"] for r in one if len(r["writes"])!=int(wanted[r["id"]]) or r["wrong"]],
            wrong=sum(r["wrong"] for r in one), outside=sum(r["outside"] for r in one),
            reports=sum(r["reports"] for r in one), calls=calls, equivalent=len(one),
            replayed=sum(r["replay"] for r in one))
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("cases", type=Path)
    cli.add_argument("--routes", nargs="+", choices=("cold","preload","linked"), default=["cold","preload","linked"])
    args = cli.parse_args()
    result = collect(json.loads(args.cases.read_bytes()),args.routes)
    print(json.dumps(result,ensure_ascii=False))
