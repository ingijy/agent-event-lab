"""Read, score and optionally repeat same-installation synthetic receipts."""
import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
KIT = HERE.parents[1]
INDEX = "4934d722cbd8b8145f243cffd95fd6b92f88be0f6d446fe6d41d06b02f086714"
WHL = "669ebabfa7445b9f7f829cb03b3cb696aeaa67a6390070b0ca519d7b7991183f"
VERSION = "0.4.0.dev51"

def check(ok, message):
    if not ok:
        raise ValueError(message)

def digest(path):
    check(path.resolve(strict=True) == path and path.is_file(), path.name)
    return sha256(path.read_bytes()).hexdigest()

def load(path):
    return json.loads(path.read_bytes())

def read_set(name):
    entry = load(HERE / (name + "-index.json"))
    check(entry["version"] == "0.4.0." + name, name + " version")
    for category in ("inputs", "tools", "raw"):
        root = HERE / name if category == "raw" else HERE
        for filename, key in entry[category].items():
            check(digest(root / filename) == key, filename)
    raw = {Path(k).stem: load(HERE / name / k) for k in entry["raw"]}
    check(set(raw) == {"direct","topics","single-original","single-selected",
                       "multi-original","multi-selected"}, "records")
    return entry, raw

def plain(data):
    return json.loads(json.dumps(data, allow_nan=False, ensure_ascii=False))

def main():
    p = argparse.ArgumentParser(description="核对两版原始来信、读数、本人选择和实际收件。")
    p.add_argument("--repeat", action="store_true", help="使用随包安装件从输入重做 dev51")
    args = p.parse_args()
    check(__debug__ and sys.flags.isolated and sys.dont_write_bytecode, "请用 python -I -B -X utf8 运行并保留断言")
    check(digest(HERE / "receipts.json") == INDEX, "index")
    pins = load(HERE / "receipts.json")
    for name, key in pins.items():
        check(digest(HERE / name) == key, name)
    check(digest(KIT / ("agent_event_lab-" + VERSION + "-py3-none-any.whl")) == WHL, "wheel")
    reader = runpy.run_path(str(HERE / "check_receipts.py"))
    fixtures = {k: load(HERE / (k + ".json")) for k in ("samples","cases","plans","duties")}
    signature = None
    for name in ["dev50", "dev51"]:
        book, observed = read_set(name)
        check(book["wheel"] == (WHL if name == "dev51" else "75adfcde6ccfdd4f7315ea5b270a208425225e1552a40ba594d3d1975991211d"), "wheel identity")
        result = load(HERE / (name + "-readback.json"))
        check(result["code"] == pins["check_receipts.py"], "score implementation")
        actual = plain(reader["grade"](fixtures, observed))
        check(actual == result["grade"], name + " regrade")
        stream = reader["signatures"](observed)
        check(stream == result["readings"] and signature in (None, stream), "probe readings")
        signature = stream
        for mode, title in [("original","原话"), ("selected","可再选择一次")]:
            s, m = (actual[mode][t] for t in ("single","multi"))
            u, w = m["warnings"], actual["direct"]["focus"]
            print(f'{name} {title} · 明确操作 {s["actions_done"][0]}/{s["actions_done"][1]}'
                  f'，多轮个人预警 {u["personal_matched"]}/{u["personal_due"]}'
                  f'，多轮原告警 {u["base_matched"]}/{u["base_due"]}'
                  f'，两组各追加 {s["extra"]}、{m["extra"]} 句。')
        print(f'{name} 直送误扰 {w["false_alerts"]}/{w["quiet"][1]}，'
              f'关注应到 {actual["topics"]["wanted"][0]}/{actual["topics"]["wanted"][1]}。')
    print("两版原始记录复算一致。")
    if args.repeat:
        check(version("agent-event-lab") == VERSION,"请使用随包安装的 Python 环境")
        runpy.run_path(str(KIT / "验安装.py"))["verify_install"]()
        seen = set()
        for key, data in runpy.run_path(str(HERE / "record.py"))["observe"](HERE):
            check(key in observed and key not in seen, key)
            check(plain(data) == observed[key], "实际回执有变化 " + key)
            seen.add(key)
        check(seen == set(observed), "missing records")
        print("当版实收重现。仅重做 dev51，dev50 通过历史原件复算。")

if __name__ == "__main__":
    main()
