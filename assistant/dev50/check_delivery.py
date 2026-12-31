"""Check installed-version delivery evidence and reproduce deterministic receipts."""
from collections import Counter
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import runpy
import subprocess
import sys


HERE = Path(__file__).resolve().parent
WHEELS = {"dev49":"317e038e1ce4c10d4f9c56a136508b8ae4b6f71a7cbc8fb1db6ecc72190dc604",
          "dev50":"75adfcde6ccfdd4f7315ea5b270a208425225e1552a40ba594d3d1975991211d"}
BINDING = "71288add87eb69d9ff965f83e18724aba3f11fc942a59acf6b39898e04243eb3"


def need(ok, why):
    if not ok:
        raise ValueError(why)


def read(p):
    return json.loads(p.read_bytes())


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def examine_delays(tag, folder):
    # Independent offer, observed display, and external confirmation, in this order.
    delays = read(folder / ("delay-" + tag + ".json"))
    need(delays["wheel_sha256"] == WHEELS[tag] and delays["version"] == "0.4.0." + tag, "version")
    groups = {}
    for row in delays["runs"]:
        a, b = [r for r in row["terminal"] if r["route"]]
        offered = row["inputs"][1]["offer_ns"]
        need([a["route"], b["route"]] == [row["first"],row["second"]] and
             a["write_ns"] < offered <= b["write_ns"] and
             row["report"]["calls"] == 0 and row["report"]["alerts"] == row["report"]["answers"] == 1,
             "inconsistent delay receipts")
        wait = row["requested_hold_ms"]
        need(a["confirmation_ns"] - a["write_ns"] >= wait*1_000_000, "short hold")
        ms = (b["write_ns"] - offered)/1_000_000
        early = b["write_ns"] < a["confirmation_ns"]
        need(early == row["second_write_before_first_true"] and
             round(ms,3) == row["second_offer_to_write_ms"], "second visibility")
        key = (row["mode"], row["slots"], a["route"], wait)
        need(key not in groups, "duplicate sample")
        groups[key] = (early, ms)
    modes = ("sync","written")
    need(set(groups) == {(m,c,r,dt) for m in modes for c in (1,2)
                         for r in ("query","urgent") for dt in (0,1200)}, "coverage")
    for mode in modes:
        held = [v for k,v in groups.items() if k[0] == mode and k[3]]
        print(f"{tag} {mode} · 首件确认前写出第二件 {sum(a for a,_ in held)}/{len(held)}，"
              f"第二件提交至写出 {min(t for _,t in held):.3f}–{max(t for _,t in held):.3f} ms")


def restore(tag, folder):
    rows = read(folder / ("restore-" + tag + ".json"))
    audit = runpy.run_path(str(HERE / "pressure/withdrawals.py"))["audit"]
    need(rows["wheel_sha256"] == WHEELS[tag] and len(rows["runs"]) == 8, "restore count")
    for row in rows["runs"]:
        tr = dict(row["trace"])
        # JSON encodes tuples as arrays.
        for r in tr["writes"]:
            if r.get("origin"):
                r["origin"] = tuple(r["origin"])
        got = json.loads(json.dumps(audit(tr)))
        need(all(row["audit"][k] == v for k, v in got.items()), "recount withdrawals")
        need(got["complete"] and not got["problems"], "malformed record")
        print(f"{tag} · 并发 {tr['slots']}，{tr['case']}，慢在 {tr['mode']}，合读 {tr['batched']}，"
              f"按时更正 {len(got['timely'])}/{len(got['wanted'])}，急件按时 {int(got['urgent_ok'])}/1")


def theatre(tag):
    root = HERE / "owner/theatre"
    for prefix in ("", "scope-"):
        p = root / (prefix + tag + ".json")
        data, binding = read(p), read(root / (p.stem + "-run.json"))
        need(binding["wheel"] == WHEELS[tag.split("-")[0]] and binding["result"] == digest(p) and
             binding["protocol"] == digest(root / ("work_scope.py" if prefix else "new_host.py")), "host")
        initial = [r["ref"] for r in data["screen"] if r["kind"] == "push" and r["status"] == "current"]
        corrections = [ref for r in data["screen"] if r["status"] == "unavailable"
                       for ref in (r["refs"] or [r["ref"]])]
        need(len(set(initial)) == len(initial) == 2 and data["summary"]["visible"] == len(data["screen"]) and
             not any("墨竹帘" in r["text"] or "靛蓝箱" in r["text"] for r in data["screen"]), "receipt")
        if prefix:
            need(data["passed"] and Counter(initial) == Counter(corrections), "work-only pause")
        else:
            need(not data["passed"] and not corrections and data["errors"], "unexpectedly rewrote first failure")


def submit(script, *args, code=0):
    proc = subprocess.run([sys.executable,"-I","-B","-X","utf8",str(HERE / script),*args],
                          cwd=HERE, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    need(proc.returncode == code, script + " " + proc.stderr.decode("utf8", "replace")[-450:])
    return proc.stdout.decode("utf8")


def main():
    need(sys.flags.isolated and sys.dont_write_bytecode and __debug__, "use -I -B")
    index = HERE / "delivery.json"
    need(digest(index) == BINDING, "delivery binding")
    for path, d in read(index).items():
        need(digest(HERE / path) == d, path)
    need(version("agent-event-lab") == "0.4.0.dev50", "install the wheel from this kit")
    pairs = HERE / "owner/receipts"
    probe = runpy.run_path(str(pairs / "probe.py"))
    for tag in WHEELS:
        reader = runpy.run_path(str(pairs / "probe49.py")) if tag=="dev49" else probe
        results = reader["audit"](pairs / (tag + ".json"),tag)
        r = results["routes"]["focus"]["metrics"]
        print(f"{tag} · 直送应达 {r['got']}/{r['needs']}，静默件被打扰 {r['disturbed']}/{r['quiet']}，"
              f"整对正确 {r['exact']}/{r['pairs']}")
        examine_delays(tag, HERE / "pressure/results")
        restore(tag, HERE / "pressure/results")
        theatre(tag)
        theatre(tag+"-sync")
    need(probe["collect"]("dev50", HERE) == results, "current direct recipients")
    print("皮影后台 · 全局停开未收到两单更正，暂停事项再恢复后收齐。原失败保留。")
    check = json.loads(submit("owner/theatre/work_scope.py"))
    need(check["passed"] and check["delayed"] and check["held"] == 2, "work and pending writes")
    need("已确认 4 条" in submit("examples/receiver.py"), "delivery")
    need("失败 1 条" in submit("examples/receiver.py","--reject",code=2), "negative acknowledgement")
    print("实际收件与更正复核完成。仅重做本版确定性试用，毫秒数来自所附实测。")


if __name__ == "__main__":
    main()
