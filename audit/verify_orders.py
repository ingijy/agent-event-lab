"""Reproduce one offline audit with historical product calls. Never writes live state."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SOURCE = "5b2d390990ca94ff67245de9a4e81cbcc08d49b6"
RULE = "2108719b9da94eb368b80706f7c0792a88c1da9e"
PREF_DIGEST = "d8c5e28d524a538872c7e1cddc985915f1e352879166a1cc37cc066ff18ada88"
PYTHON = [sys.executable, "-I", "-B", "-S", "-X", "utf8"]


def check(ok, why):
    if not ok:
        raise ValueError(why)


def run(path, folder):
    raw = (HERE.parent / "playbook" / "preferences.json").read_bytes().replace(b"\r\n", b"\n")
    check(hashlib.sha256(raw).hexdigest() == PREF_DIGEST, "use the release preferences")
    sync = dict(role="review", ready=RULE, status="offline_copy", options=json.loads(raw)["review"])
    audit = HERE / "audit.py"
    ledger = folder / "replay.sqlite"
    ticket = dict(task="orders-cost", role="review", attempt="1", goal="cost-80",
                  candidate=SOURCE, criteria="same-scene-role-v1", input="orders-runs",
                  work="compare", variant="R-B0", basis="archived-calls", risk="routine", purpose="work")

    def call(action, data=None, args=(), reject=False):
        # A fresh process each time: no inherited Python variables or conversation.
        p = subprocess.run([*PYTHON, audit, action, ledger, "--role", "review", "--mode", "replay", *args],
                           input=json.dumps(data).encode(), capture_output=True, timeout=15)
        check(p.returncode == (2 if reject else 0), action + " failed")
        return None if reject else json.loads(p.stdout)

    start = dict(next="sum", pending=["compare"], evidence="source", decision="pair")
    call("begin", dict(ticket=ticket, sync=sync, state=start))
    imported = json.loads(subprocess.check_output([*PYTHON, HERE / "orders.py", path], timeout=15))
    body = imported["summary"]
    check(body["source_verified"], "need exact published file, including LF line endings")
    b, r = [body["arms"][arm]["tokens"] for arm in ("B0", "R")]
    pairs = body["pairs_80pct"]
    check((b,r,pairs) == (38166,7456,dict(passed=3,compared=12,missing=0)), "paired baseline")
    result = folder / "result.json"
    result.write_bytes(json.dumps(body, sort_keys=True).encode())
    point = dict(next="compare", pending=["compare"], evidence="result", decision="pair")
    call("save", dict(ticket=ticket, seq=1, state=point))
    ctl = dict(pinned=RULE, paused=False, authorized=True, budget_available=True,
               inflight=True, seq=1, pending=["compare"])
    hold = call("restore", dict(ticket=ticket, control=dict(ctl, paused=True)))
    check(hold["status"] == "hold" and "state" not in hold, "pause")
    recovered = call("restore", dict(ticket=ticket, control=ctl))
    check(recovered["state"] == point, "saved checkpoint")
    content = dict(conclusion=f"R saves {1-r/b:.2%} overall; {pairs['passed']}/{pairs['compared']} pairs meet 80%.",
                   next="Inspect pairs with small budgets.", evidence=f"R {r} / B0 {b}",
                   limits="Archived product usage only. No developer billing or live agent receipt.")
    report = call("render", dict(ticket=ticket,content=content))
    check([x["kind"] for x in report["sections"]] == ["conclusion","next","evidence","limits"], "actual layout")
    delivered = folder / "delivered.json"
    args = ["--report", delivered, "--evidence", result]
    data = dict(ticket=ticket,seq=1,result="success",usage=imported["usage"])
    delivered.write_bytes(json.dumps(dict(report,ticket=dict(report["ticket"],ready="b"*40))).encode())
    call("finish", data, args, reject=True)
    delivered.write_bytes(json.dumps(report).encode())
    receipt = call("finish", data, args)
    check(receipt["report_match"] is True and receipt["priority_match"] is None, "receipt")
    check(call("finish", data, args) == receipt, "idempotence")
    state = call("summary")
    check(len(state["receipts"]) == 1 and not state["open"], "replay counted twice")
    usage = state["usage"]
    check(usage["development"] is None and (usage["product"]["tokens"],usage["product"]["calls"])
          == (88551,810), "mixed scope or duplicate billing")
    # Inject an unplanned repeat of the same calculation, without recharging any model calls.
    second = dict(ticket=dict(ticket,attempt="2"))
    call("begin", dict(second, sync=sync, state=start))
    repeat = call("finish", dict(second,seq=0,result="success"), ["--evidence",result])
    check(repeat["flags"] == ["check_reuse"], "repeat not flagged")
    return dict(mode="replay", source=SOURCE, rules=RULE, summary=body, receipt=receipt,
                checks=dict(restart=recovered["status"], paused=hold["status"], wrong_version="rejected",
                            duplicate_receipts=len(state["receipts"]), injected_repeat=repeat["flags"]))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: verify_orders.py PATH_TO_RUNS")
    with TemporaryDirectory() as temp:
        print(json.dumps(run(Path(sys.argv[1]), Path(temp)), indent=2))
