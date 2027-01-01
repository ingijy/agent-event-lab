"""Recount visible messages and optionally repeat only reproducible arms with this installed wheel."""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import runpy
import sys

HERE = Path(__file__).resolve().parent
INDEX = "83c5814eb329901b33796a35dcdcf1c8fd65a682fba4c42cc85065c52818a40a"
WHEEL = "f32404c301e6cb88327cf2b32d524e3747e3f5406f1f51f8b12069c005303776"
INSTALL = "7f369400471534a8f6bb27586c3966c98537184494c8e87ccf2f4250228ad1af"


def need(ok, why):
    if not ok:
        raise ValueError(why)


def read(p):
    return json.loads(p.read_bytes())


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def main():
    cli = argparse.ArgumentParser(allow_abbrev=False)
    cli.add_argument("--repeat", action="store_true", help="重做本版和简单对照")
    cli.add_argument("--case", choices=("C2", "C3", "C4"))
    args = cli.parse_args()
    need(sys.flags.isolated and sys.dont_write_bytecode and __debug__, "use -I -B")
    file = HERE / "index.json"
    need(digest(file) == INDEX, "index")
    plan = read(file)
    hashes = plan["sha256"]
    for path, expected in hashes.items():
        p = HERE / path
        need(p == p.resolve() and p.is_relative_to(HERE) and digest(p) == expected, path)
    checker = runpy.run_path(str(HERE / "judge.py"))["judge"]
    if args.repeat:
        install = HERE.parent / "验安装.py"
        need(digest(install) == INSTALL and plan["wheels"]["b4"] == WHEEL, "installer")
        runpy.run_path(str(install))["verify_install"]()
        collect = runpy.run_path(str(HERE / "renew" / "observe.py"))["collect"]
    done = repeated = 0
    for case, expected in (("C2", 6), ("C3", 14), ("C4", 14)):
        if args.case and case != args.case:
            continue
        inputs, answers = (HERE / case / x for x in ("stream.json", "expect.json"))
        arms = plan["cases"][case]
        need(len(arms) == expected, case)
        print(f"{case} · 路线 / 完整 / 漏交办 / 缺更正 / 多交办 / 重复 / 错号 / 可纠正却仍过时的步数")
        for name, trial in arms.items():
            note = case + "/" + name
            record = HERE / (note + ".json")
            raw = read(record)
            for field in ("strategy", "route", "group", "method", "tick_ms", "version"):
                need(raw[field] == trial[field], note + " " + field)
            need(raw["tick_ms"] == 240, note)
            grade = checker(inputs, answers, record)
            totals = grade["totals"]
            need(grade == read(HERE / (note + "-grade.json")) and totals == trial["counts"], note + " score")
            applicable = trial["build"] in ("b4", "table")
            if applicable and args.repeat:
                result = collect(inputs, raw["strategy"], route=raw["route"],
                                 group=raw["group"], method=raw["method"])
                # Multiple receipt references are tuples in the SDK and arrays on disk.
                # Compare both in their lossless JSON form, including every step and identifier.
                encoded = json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False)
                need(encoded == json.dumps(raw, ensure_ascii=False, sort_keys=True, allow_nan=False),
                     note + " receipts")
                repeated += 1
            tag = trial["build"] if applicable else trial["build"] + "存档"
            print(f"{name} ({tag}) {totals['complete']}/{totals['stories']}",
                  *(totals[k] for k in ("missed", "missed_retire", "extra", "repeat",
                                         "wrong_link", "stale_actionable")))
            done += 1
    print(f"交班复算完成 {done} 组，实际重放 {repeated} 组。合成记录，逻辑时钟。")


if __name__ == "__main__":
    main()
