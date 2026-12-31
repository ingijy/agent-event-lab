"""Offline receipt replay. The CLI uses Controlled only. See README.md for evaluate()."""
import argparse
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
VERIFY = "836aef50b93fe6f7d082b777e4bb53ba53fdffb324291e5907d8718afe7ad86d"
BRIEF = "2c4a868614b2602f15d855d7de55b0d85ab9537f8d954a84d46151be86ebbd80"
TARGET = "358f1a8c96d122327a00042086d29f27283d07fa9e0340f01edd5b06c3810480"
METHODS = ("direct", "batch", "simple", "rule_first", "focus")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def read(path, digest=None):
    def fields(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "JSON 字段重复")
        return obj

    with Path(path).open("rb") as source:
        data = source.read(262145)
    require(len(data) <= 262144, "JSON 文件超过 256 KiB")
    require(digest is None or sha256(data).hexdigest() == digest, "配套文件变化")
    return json.loads(data.decode("utf-8"), object_pairs_hook=fields)


def installed():
    require(__debug__ and sys.flags.isolated and sys.dont_write_bytecode, "请用 -I -B -X utf8 运行")
    verify = Path(sys.prefix).resolve().parent / "验安装.py"
    require(verify.resolve() == verify and sha256(verify.read_bytes()).hexdigest() == VERIFY,
            "请使用配套验安装.py")
    with redirect_stdout(StringIO()):
        runpy.run_path(str(verify))["verify_install"]()
    return runpy.run_path(str(HERE / "scoped.py"))["stream"]()


def bind(scene, target, key):
    require(target["id"] == scene["id"] and target.get("input", key) == key, "目标与输入不匹配")
    require(isinstance(target["targets"], list) and isinstance(target["never"], list)
            and all(type(item) is str and item for item in target["never"]), "目标格式")
    steps = scene["steps"]
    seen = set()
    for goal in target["targets"]:
        i, kind = goal["row"], goal["kind"]
        require(type(i) is int and 1 <= i <= len(steps) and goal["id"] not in seen, "目标行或编号")
        seen.add(goal["id"])
        line = steps[i-1]
        source = {"sensor": ("sample",), "owner": ("owner", "once"),
                  "correction": ("mail", "process"), "mail": ("mail",), "process": ("process",)}
        require(line[1] in source[kind] and line[0] == goal["earliest"] < goal["latest"], "目标来源或时窗")
        if kind in ("mail", "process"):
            require(goal["body"] and goal["body"] in line[-1], "目标正文与输入不匹配")
        if kind == "owner" and goal["action"] == "math":
            require(goal["seq"] == sum(r[1] in ("owner", "once") for r in steps[:i]), "提问序号")
        if kind == "correction":
            origin = goal["origin"]
            require(type(origin) is int and 1 <= origin < i and
                    steps[origin-1][1:3] == line[1:3], "更正与原件不匹配")


def evaluate(scene=None, target=None, *, method=None, slots=1, provider=None):
    """Accept parsed JSON objects. Only the built-in example has an implicit target."""
    stream = installed()
    grader = runpy.run_path(str(HERE / "score.py"))
    brief_target = read(HERE / "brief.target.json", TARGET)
    bundled = scene is None
    if bundled:
        scene = read(HERE / "brief.json")
        if target is None:
            target = brief_target
    stream.validate(scene)
    key = stream.tag(scene)
    require(key == BRIEF or not (bundled or target == brief_target), "随包目标仅适用原始 brief")
    require(scene["steps"][0][0] >= 0, "开始时间")
    if target is not None:
        stream.tag(target)
        bind(scene, target, key)
    gate = read(HERE / "brief.gate.json", stream.GATE_SHA) if method == "linger" else None
    require(gate is None or key == gate["input"] == BRIEF, "仅原始 brief 可用已记录的 Linger 闸门")
    if provider is None:
        provider = stream.Controlled()
    require(callable(provider) and type(provider.real) is bool, "provider 需声明 real 布尔值")
    result = dict(scene=scene["id"], input=key, target=stream.tag(target) if target is not None else None,
                  slots=slots, live=provider.real, runs={})
    if gate is not None:
        result["gate"] = gate
    for arm in METHODS if method is None else (method,):
        log = stream.trial(scene, arm, slots, provider, upstream=gate)
        result["runs"][arm] = log
        try:
            grader["identity"](log, scene, gate)
            if target is not None:
                log.update(grader["score"](log, scene, target))
        except Exception as error:
            log["grade_error"] = f"{type(error).__name__} {str(error)[:200]}"
    return result


def main():
    parser = argparse.ArgumentParser(description="离线重放合成输入，输出逐路 JSON 实收与判分")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--method", choices=METHODS + ("linger",))
    parser.add_argument("--slots", type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    try:
        scene = read(args.input) if args.input else None
        target = read(args.target) if args.target else None
        require(not args.input or type(scene) is dict, "输入必须为 JSON 对象")
        require(not args.target or type(target) is dict, "目标必须为 JSON 对象")
        record = evaluate(scene, target, method=args.method, slots=args.slots)
        print(json.dumps(record, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError) as error:
        parser.error(str(error))
    return int(any("failure" in row or "grade_error" in row or not row.get("metrics", {}).get("ok", True)
                   for row in record["runs"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
