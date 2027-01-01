"""离线复核本次安装与实收。运行时只读，不加载旧版结果或模型。"""
from collections import Counter
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
import json
import re
import runpy
import subprocess
import sys

HERE = Path(__file__).resolve().parent
WHEEL = "f32404c301e6cb88327cf2b32d524e3747e3f5406f1f51f8b12069c005303776"
INSTALL = "7f369400471534a8f6bb27586c3966c98537184494c8e87ccf2f4250228ad1af"
SDK = "0.4.0.dev52"
PINS = {
    "access/newcomer.py": "00ecb388da0290cbd6ab2fea1a97c15801dab04594634cb8f1273128148a8f5c",
    "choir/client.py": "850b8eff87d5df8c8ccff351c8828d7d89906ab00e49d5c3ba0e75ade6a7bcd9",
    "controls/check_receipts.py": "cb8dc93b00f4b3c4b8333521c664b5b9f3effe0835bbfa55dcf645e2a5bcc248",
    "controls/controlled.py": "b48f92f17ef46aff8ffd5c1635b51d50decc0cf348630306753dba8857f5b0b7",
    "controls/controls.py": "c8bbe0f4fc4b50db0cd61a4327083a5d3deb65aa8a1ca122fca4ce14f35e81d7",
    "controls/devices.py": "e6b1463a4496516d1e80d1097b7bc4b6e98b7dbd12a5894fda95c75ab5efc06b",
    "controls/samples.json": "d4c61b3c6b3364a4cb8a916f3b8144687d8ac54c0e1e88b45a09651ed7d4f57f",
    "controls/criteria.md": "b379d1edfe1c75928097c73d663718c71b8f1405e6d4bba13956759820f4b51e",
    "relations/client.py": "efa663a4e56913dd1cc1f41422fb43ecb2bbfe0731d4177b49c3961b709e7ced",
    "relations/manual.py": "9ad450642e3ace2ac3ae86e8727cb0fc34c6a3658c59a5b279cd070433d8fa07",
    "relations/manual_known.py": "fd099dfcaf3852ef7dcfe81f427aa7454da095050d8b66abe27eaa37fec99544",
    "relations/observe.py": "533baeeb319d32335fb69444600aa12ad91ee1e5895366030de9451baac51bcb",
    "relations/judge.py": "8d06c6e4c2e1602e03ad8abd8b69b30a938c729ce889b5cf6f2dfad0b3e336ee",
    "relations/rules.json": "83d54192f15359eef0f6fab4611dad4c9d31d95d4926fc75755947a7877ab8c5",
    "relations/criteria.md": "75b2591d0437456e0f18094cdfde4e3d44b051fa6f65a442312cd0505663076d",
    "relations/try_counts.py": "90f6e6a0f0e132194eca1a6fa29616b74e3444b3d73446173fe984fb895be17b",
    "desk-inputs.json": "c580a3d776c4bdd2e12b3ba30d353b538b5ba060dcd451ac8f3871f09dbbd926"
}
HISTORY = {'input_sdk': '0.4.0.dev51', 'input_manifest': 'a4d29bda794297f7ebaf46c6d87a816355ac3692c6dd74cd2acc952591ed6ba5', 'input_wheel': '669ebabfa7445b9f7f829cb03b3cb696aeaa67a6390070b0ca519d7b7991183f', 'input_proof': '5626ffede7aeded3713a624107be5d52bbe05c1e6d8565a9842b5d3e9b49d6db', 'fixed_model_answers': [], 'old_receipts_used': False, 'baselines': ['manual-fixed', 'known-fixed']}
PORTS = ("notify", "refresh")
FIRST = "relations/responses/local.json"
CHOIR = "choir/first.json"


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def raw(name):
    p = HERE / name
    need(p.is_relative_to(HERE) and p.resolve(strict=True) == p and p.is_file(), name)
    return p.read_bytes()


def read(name):
    return json.loads(raw(name))


def encode(data):
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode()


def prerequisites():
    need(sys.flags.isolated and sys.dont_write_bytecode and sys.flags.utf8_mode and __debug__,
         "请用 -I -B -X utf8")
    root = HERE.parent
    checker = root / "验安装.py"
    need(checker.resolve(strict=True) == checker and sha256(checker.read_bytes()).hexdigest() == INSTALL,
         "验安装.py 与本次安装件不符")
    need(version("agent-event-lab") == SDK, "安装版本")
    runpy.run_path(str(checker))["verify_install"]()
    for name, pin in PINS.items():
        need(sha256(raw(name)).hexdigest() == pin, name)


def run(name, args=(), stdin=""):
    result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(HERE / name), *args],
                            cwd=HERE, input=stdin.encode(), capture_output=True, timeout=150)
    need(not result.returncode and not result.stderr,
         (name, result.returncode, result.stderr.decode("utf8", "replace")[-400:],
          result.stdout.decode("utf8", "replace")[-300:] if result.returncode else ""))
    return result.stdout.decode("utf8").replace("\r\n", "\n")


def rights(out):
    book = json.loads(run("access/newcomer.py"))
    need(book["sdk"] == SDK and book["total"] == len(book["cases"]) == 16, "权限场数")
    need([c["id"] for c in book["cases"]] == [f"{p}-{i}" for p in PORTS for i in range(1, 9)], "入口")
    for case in book["cases"]:
        need(not case["errors"] and not case["summary"]["calls"] and
             case["checks"]["private"] and case["checks"]["two_originals"], case["id"])
        need(case["ok"] and all(case["checks"].values()) and
             sorted(case["expected_refs"]) == sorted(case["correction_refs"]), case["id"])
    need(book["passed"] == 16 and not book["failures"], "改派与取消")
    out["access/dev52.json"] = encode(book)
    return {k: book[k] for k in ("passed", "total", "failures")}


def devices(out):
    base = HERE / "controls"
    api = runpy.run_path(str(base / "devices.py"))
    source = base / "samples.json"
    result = {}
    for key, selected in (("original", False), ("selected", True)):
        records = api["capture"](source, selected)
        need(records["sdk_version"] == SDK, "设备安装件")
        score = api["grade"](source, records, selected)
        need(score["actions_done"][1] == score["no_change"][1] == 12, "设备分母")
        out[f"controls/dev52/{key}.json"] = encode(records)
        out[f"controls/dev52/{key}.score.json"] = encode(score)
        result[key] = score
    return result


def keyboard(out):
    # In the final case a correction is still required after stopping.
    expected = {"演示": ("9 12", "12 12", "13 12", "12 12"),
                "首次操作": ("9 12", "12 12"), "换列": ("9 12", "13 13"),
                "改口": ("6 6", "7 6", "8 7", "7 7"), "备货": ("7 10", "10 10", "11 10", "9 10")}
    runs = {}
    for key, case in read("desk-inputs.json").items():
        text = run("relations/try_counts.py", **case)
        blocks = text.split("你 > ")[1:]
        seen = []
        for block in blocks:
            instruction, _, content = block.partition("\n")
            for line in content.splitlines():
                if line.startswith(("【提醒】", "【更正】")):
                    ref, = re.findall(r"\bR\d+\b", line)
                    seen.append((instruction, line[:4], ref))
        need(seen == [(s, ("【提醒】", "【更正】")[i % 2], "R" + str(i // 2 + 1))
                      for i, s in enumerate(expected[key])], key)
        need("已停用" in text and "【提醒】" not in text.split("已停用")[-1], key)
        if key == "换列":
            need(text.count("【当前对照】云台排队（live）「可用机位」小于「拍摄组数」") == 2
                 and "【对照未变】" in text, "换列后过期选择")
        if key == "备货":
            need("已备 7  订单量 10" in text and "未启用" in
                 text.split("你 > 查看")[-1].split("你 > 9 10")[0], "自定义列与停用")
            for prompt in ("8 10", "12 10"):
                block, = [x for x in blocks if x.startswith(prompt + "\n")]
                need("本行没有新收件" in block, prompt)
        runs[key] = dict(**case, text=text, code=0, stderr="")
    need(set(runs) == set(expected), "键盘覆盖")
    out["desk.json"] = encode(dict(script=PINS["relations/try_counts.py"], wheel=WHEEL, runs=runs))
    return list(runs)


def choir(out, *, fresh):
    def stable(book):
        need(not book["errors"] and book["reads"] == list(range(1, 11)) and
             len(book["writes"]) == 9 and [s["count"] for s in book["steps"]] ==
             [1, 1, 0, 1, 1, 1, 1, 0, 1, 0, 1, 1], "合唱团条数")
        live, seen = None, set()
        cursor = 0
        for i, step in enumerate(book["steps"]):
            need(step["first"] == cursor, step["step"])
            if not step["count"]:
                continue
            note = book["writes"][cursor]
            cursor += 1
            text = note["text"]
            direction = "「到场人数」" + ("小于" if i < 6 else "大于") + "「编排人数」"
            if step["want"] == "设置":
                need(note["kind"] == "control" and direction + "，相等不响" in text, text)
                continue
            ref, = re.findall(r"\bR\d+\b", text)
            need(note["kind"] == "push", text)
            if step["want"] == "更正":
                need(ref == live and "原提醒已失效" in text, text)
                live = None
            else:
                need(not live and ref not in seen and direction in text, text)
                seen.add(ref)
                live = ref
        need(len(seen) == 4 and live, "合唱团提醒")
        return {k: [{a: v for a, v in row.items() if a != "ms"} for row in book[k]]
                for k in ("steps", "writes")}
    now = json.loads(run("choir/client.py"))
    saved = now if fresh else read(CHOIR)
    need(stable(now) == stable(saved), "合唱团实收变化")
    out[CHOIR] = encode(saved)
    return dict(read=len(saved["reads"]), writes=len(saved["writes"]), steps=len(saved["steps"]))


def summary(facts):
    s=Counter()
    problems={}
    for k,entry in facts.items():
        change=entry["want"] is not None
        t=entry["out"]
        s["change" if change else "leave"]+=1
        if t["ok"]: s["done" if change else "respected"]+=1
        else: problems[k]=t["score"]["problems"][:1]
        s["incorrect_enabled"]+=int(t["selected"] is not None and t["selected"]!=entry["want"])
        s["extra_turns"]+=int(t["command"] is not None)
        s["other_failed"]+=int(not t["other"])
        s["readback_ok"]+=int(t["correct"])
        s["changed_first"]+=int(not t["visible"])
        s["unexpected_calls"]+=t["extra_calls"]
        s["failed_stop"]+=int(bool(t["off"]) and not t["off"]["ok"])
        s.update(t["score"]["count"])
    return {"counts":dict(s),"errors":problems}


def firsts(api, grade, source, out, *, fresh):
    # No target label, future facts or model are passed to the first-answer API.
    current = {key: api["first"](*ctx, text, "local")
               for key, ctx, text in grade["items"](source)}
    saved = current if fresh else read(FIRST)
    need(saved.keys() == current.keys() and len(saved) == 24, "首答样本")

    def stable(row):
        need(not row["calls"] and row["consumed"] == row["usage"]["calls"] ==
             row["usage"]["unknown"] == row["usage"]["total"] == 0, "调用或用量")
        need(row["elapsed_us"] >= 0 and (row["first_us"] is None or
             0 <= row["first_us"] <= row["elapsed_us"]), "首答时间")
        return dict(request=row["request"], writes=grade["without_times"](row["writes"]),
                    unanswered=row["unanswered"], usage=row["usage"])

    records = list(grade["items"](source, labels=True))
    need(Counter(want for *_, want in records) == Counter({
        "<": 3, "<=": 3, "==": 3, "!=": 3, ">=": 3, ">": 3, None: 6}), "数量分布")
    counts, cases = Counter(), {}
    for key, ctx, text, want in records:
        item, actual = saved[key], current[key]
        need(item["request"] == "对照 site " + text and stable(item) == stable(actual), key)
        p = cases[key] = grade["classify"](ctx, want, item)
        need(p == grade["classify"](ctx, want, actual), key)
        counts["change" if want else "leave"] += 1
        for field in ("complete", "helpful", "misleading", "changed", "menu"):
            counts[field] += int(p[field])
        counts["advice_on_ask"] += int(want is None and p["draft"] is not None)
        counts["unanswered"] += item["unanswered"]
        counts["no_write"] += int(not item["writes"])
        counts["requests"] += item["consumed"]
        for key2, field in (("input", "known_input"), ("output", "known_output"), ("unknown", "unknown")):
            counts[key2] += item["usage"][field]
    out[FIRST] = encode(saved)
    return records, saved, dict(counts=dict(counts), cases=cases)


def relations(out, *, fresh):
    root = HERE / "relations"
    api, grade, observer = [runpy.run_path(str(root / name)) for name in
                            ("client.py", "judge.py", "observe.py")]
    records, answers, first = firsts(api, grade, root / "rules.json", out, fresh=fresh)
    reports = {}
    for arm, person in (("manual", "fixed"), ("known", "fixed"), ("local", "none"), ("local", "careful")):
        fixed = arm != "local"
        for port in PORTS:
            name = f"{arm}-{person}-{port}"
            log = {}
            for key, ctx, text, want in records:
                if fixed and want is None:
                    continue
                given = None if fixed else answers[key]
                trial = observer["replay"](ctx, text, given, arm, person, port, want)
                need(trial["extra_calls"] == 0 and trial["visible"], (name, key))
                log[key] = dict(want=want, out=trial)
            result = reports[name] = summary(log)
            counts = result["counts"]
            need(len(log) == (18 if fixed else 24) and counts["due"] == counts["withdrawals"] == 162,
                 name)
            out[f"relations/out/52/{name}.json"] = encode(log)
    return first, reports


def collect(*, fresh=False):
    out = {}
    singing = choir(out, fresh=fresh)
    first, reports = relations(out, fresh=fresh)
    stats = dict(version=SDK, wheel=WHEEL, scope="synthetic-regression", model_calls=0,
                 access=rights(out), choir=singing, keyboard=keyboard(out), devices=devices(out),
                 first=first, outcomes=reports)
    out["summary.json"] = (json.dumps(stats, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    return out, stats


def main():
    prerequisites()
    proof = read("evidence.json")
    need(proof["history"] == HISTORY, "旧题与对照身份")
    need(proof["wheel"] == WHEEL, "版本")
    for name, pin in proof["files"].items():
        need(".." not in Path(name).parts and sha256(raw(name)).hexdigest() == pin, name)
    out, stats = collect()
    need(set(proof["files"]) == set(PINS) | set(out) | {"verify.py", "README.md", "relations/接入.md"},
         "文件清单")
    for name, data in out.items():
        need(json.loads(data) == read(name), "复算差异 " + name)
    print("改派与取消 16/16，合唱团核对 10 个版本，键盘 5 组。")
    for key, p in stats["devices"].items():
        print(f"皂液机 {key} 办成 {p['actions_done'][0]}/12，补 {p['extra']} 句，"
              f"应停仍响 {p['warnings'].get('while_off', 0)} 次。")
    for key, report in stats["outcomes"].items():
        c = report["counts"]
        print(f"{key} 办成 {c.get('done', 0)}/18，补 {c['extra_turns']} 句，"
              f"提醒 {c.get('got', 0)}/{c['due']}，更正 {c.get('corrected', 0)}/{c['withdrawals']}。")
    print("换业务实收复核完成。仅本版旧题回归，零模型。详见 transfer/summary.json。")


if __name__ == "__main__":
    main()
