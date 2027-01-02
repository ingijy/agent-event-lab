"""离线复采 device-sample/1。仅用本机可信的合成输入，完整原文会随记录保存。"""
import argparse
from collections import deque
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


def local(path):
    if str(path).replace("\\", "/").startswith("//"):
        raise ValueError("只支持本机文件")
    return path


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path, metavar="INPUT.json")
    cli.add_argument("out", type=Path, metavar="NEWDIR", help="尚不存在的结果目录")
    cli.add_argument("--source", type=Path, help="可选，可信的源码根，内含 eventlab/")
    cli.add_argument("--merge-ms", type=int, default=30, help="低值合并毫秒，默认 30")
    args = cli.parse_args()
    if args.source is not None:
        try:
            root = local(args.source).resolve(strict=True)
            if not (root / "eventlab" / "__init__.py").is_file():
                cli.error("--source 须指向含 eventlab 的源码根")
        except (OSError, ValueError) as exc:
            cli.error(str(exc))
        sys.path.insert(0, str(root))

try:
    from eventlab import devices, meters, replay
    from eventlab.ingress import LiveInbox
    from eventlab.session import Source
    from eventlab.sources import MAX_EVENTS
except ImportError as exc:
    raise SystemExit(f"请使用已安装 dev54 的 Python，或指定 --source 源码根。{exc}") from None


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 含重复字段")
    return obj


def milliseconds(value):
    return type(value) is int and 0 <= value <= 60_000


def load_input(path):
    raw = local(path).read_bytes()
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    replay.canonical(data)  # Also reject non-finite numbers and lone surrogates.
    if data["format"] != "device-sample/1" or not data["cases"] or not data["bindings"]:
        raise ValueError("需要非空 device-sample/1 输入")
    specs = {key: meters.MeterSpec(b["name"], b["field"], b["unit"], b["max"], b["low"], b["ttl_ms"])
             for key, b in data["bindings"].items()}
    sizes = {"open": (4,), "close": (4,), "sample": (7,), "ask": (3, 4), "set": (3,), "source": (6,)}
    for name, case in data["cases"].items():
        rows, end = case["events"], case["end_ms"]
        if not name or not milliseconds(end) or type(rows) is not list or not 0 < len(rows) <= MAX_EVENTS:
            raise ValueError(f"{name!r} 场名、截止时间或行数无效")
        prior = 0
        for i, row in enumerate(rows, 1):
            if (type(row) is not list or len(row) < 2 or not milliseconds(row[0])
                    or not prior <= row[0] <= end or len(row) not in sizes.get(row[1], ())
                    or row[1] == "ask" and len(row) == 4 and not milliseconds(row[3])
                    or row[1] in ("open", "close", "sample") and
                    (type(row[2]) is not str or type(row[3]) is not int or row[3] < 1)):
                raise ValueError(f"{name!r} 第 {i} 行顺序、时间、操作或连接标识无效")
            prior = row[0]
    return sha256(raw).hexdigest(), specs, data["cases"]


class Timeline(LiveInbox):
    """Only the clock, waiting and final receiver are simulated."""
    def __init__(self, case, specs, merge_ms):
        super().__init__()
        self.now = 0
        self.end = case["end_ms"]
        self.remaining = deque(case["events"])
        self.ports = {}
        self.offers = []
        self.echo_delays = deque()
        self.attempts, self.receipts = [], []
        self.owner = devices.MeterOwner(self)
        self.session = devices.MeterSession(self, specs, receiver=self.receive, merge_ms=merge_ms,
                                            capture=True, on_chat_limit="report")

    def clock(self):
        return self.now

    def offer(self, row):
        _, op, *args = row
        if op == "open":
            key, generation = args
            port = self.session.open(key, timeout=0)
            if port._generation != generation:
                raise RuntimeError("open 代号与宿主实际分配不符")
            self.ports[key, generation] = port
        elif op in ("sample", "close"):
            key, generation, *payload = args
            port = self.ports.get((key, generation))
            if port is None:
                raise RuntimeError("该连接未成功打开，无法投递")
            if op == "close":
                port.close(timeout=0)
            else:
                port.post(*payload, timeout=0)
        elif op in ("ask", "set"):
            event = self.owner.post(len(self.offers) + 1, args[0], timeout=0)
            if event.source == "chat":
                self.echo_delays.append(args[1] if len(args) == 2 else 0)
        elif op == "source":
            origin, key, seq, value = args
            Source(self, origin).post(key, seq, value, timeout=0)

    def advance(self, to):
        if to < self.now:
            raise RuntimeError("时钟倒退")
        while self.remaining and self.remaining[0][0] <= to:
            row = self.remaining.popleft()
            self.now = row[0]
            try:
                self.offer(row)
            except (ValueError, TimeoutError, OverflowError) as exc:
                self.offers.append([row, "rejected", f"{type(exc).__name__} {exc}"])
            except Exception as exc:
                self.offers.append([row, "error", f"{type(exc).__name__} {exc}"])
                raise
            else:
                self.offers.append([row, "queued", self.status()["accepted"]])
        self.now = to
        if self.now >= self.end and not self.remaining:
            self.close()

    def pause(self, active, deadline):
        if active:
            raise RuntimeError("离线采集不应有模型请求")
        if self.due(self.now):
            return
        target = self.remaining[0][0] if self.remaining else max(self.now, self.end)
        if deadline is not None:
            target = min(target, deadline) if self.live() else deadline
        self.advance(max(self.now, target))

    def receive(self, note):
        rid = f"w{len(self.attempts) + 1}"
        self.attempts.append([rid, self.clock(), asdict(note)])
        if note.kind == "chat":
            self.advance(self.now + self.echo_delays.popleft())
        self.receipts.append([rid, self.clock(), asdict(note)])
        return True


def annotate(rows, specs, errors):
    """Extract only visible facts. Never use a sample or an expected value as an answer."""
    result = []
    unknown = "，当前读数未知。"
    aliases = {s.name: key for key, s in specs.items()}
    for rid, at, note in rows:
        kind, text = note["kind"], note["text"]
        if kind in ("control", "chat"):
            continue
        if text.endswith(unknown) and len(text) > len(unknown):
            name = text[:-len(unknown)]
            result.append([rid, at, kind, aliases.get(name, name), None, text])
            continue
        matches = []
        for key, spec in specs.items():
            prefix = spec.name + "，" + spec.field
            if text.startswith(prefix):
                # Match the visible suffix literally, including digits or punctuation in a unit.
                match = re.fullmatch(r"(?:偏低，当前为|为)([0-9]+)(" + re.escape(spec.unit) +
                                     r")，采样于 ([0-9]+) ms。", text[len(prefix):])
                if match:
                    matches.append([rid, at, kind, key, [int(match[3]), int(match[1]), match[2]], text])
        if len(matches) == 1:
            result.append(matches[0])
        else:
            errors.add(f"{rid} 非唯一可识别的设备输出，核对原文")
            result.append([rid, at, kind, "<unparsed>", None, text])
    return result


def native_receipts(line):
    """Verify local routing separately. Native replay contains no owner routing fields."""
    pending = deque()
    for position, event in enumerate(line.session.events, 1):
        if event["source"] in ("chat", "control"):
            for kind in (("chat", "answer") if event["source"] == "chat" else ("control",)):
                pending.append((kind, event["key"], event["seq"], position))
    projected = []
    for rid, at, original in line.receipts:
        note = original.copy()
        if note["kind"] in ("chat", "answer", "control"):
            if not pending:
                raise RuntimeError(f"{rid} 缺少对应的本人输入")
            kind, owner, seq, start = pending.popleft()
            actual_seq = note.pop("input_seq", None)
            if (note["kind"] != kind or note.pop("owner_key", None) != owner
                    or type(actual_seq) is not int or actual_seq != seq
                    or note["admitted"] < start):
                raise RuntimeError(f"{rid} 本人收件关联错误")
        projected.append(dict(note, printed_ns=at * 1_000_000))
    if pending:
        raise RuntimeError("本人收件不全")
    return projected


def collect_case(line, specs, path, digest, name):
    errors = set()
    summary, native = {}, {"directory": path.name, "verified": False}
    try:
        line.advance(0)
        summary = line.session.run(None, max_calls=0)
        positions = [x[2] for x in line.offers if x[1] == "queued"]
        if positions != list(range(1, summary["received"] + 1)) or line.now < line.end or line.remaining:
            raise RuntimeError("进线次序或观察终点不完整")
        writes = native_receipts(line)
        if writes != line.session.writes:
            raise RuntimeError("接收器实收与原生写出不符")
        detail = dict(input_sha256=digest, case=name, offers_sha256=replay.digest(line.offers))
        native["digest"] = replay.save(line.session, path, detail=detail)
        checked, key = replay.check(path, native["digest"])
        native["format"] = json.loads((path / "observed.json").read_bytes())["format"]
        if checked != summary or key != native["digest"] or native["format"] != "eventlab.local/6":
            raise RuntimeError("回放格式、摘要或结果不符")
        native["verified"] = True
    except Exception as exc:
        errors.add(f"{type(exc).__name__} {exc}")
    sent = annotate(line.attempts, specs, errors)
    received = annotate(line.receipts, specs, errors)
    return dict(attempted=len(line.offers), through_ms=None if errors else line.now,
                error=" | ".join(sorted(errors)) or None, sent=sent, received=received,
                offers=line.offers, admitted=line.session.events, ingress=line.status(),
                sample_status=[r for r in line.session.out["log"] if r[1] == "device"],
                attempts=line.attempts, receipts=line.receipts, summary=summary, replay=native)


def collect(args):
    digest, specs, cases = load_input(args.input)
    out = local(args.out)
    versions = {m.__name__: sha256(Path(m.__file__).read_bytes()).hexdigest()
                for m in (devices, meters, replay)}
    runs = {}
    for number, (name, case) in enumerate(cases.items(), 1):
        line = Timeline(case, specs, args.merge_ms)
        if number == 1:
            out.mkdir(exist_ok=False)
        runs[name] = collect_case(line, specs, out / f"case-{number:04d}", digest, name)
    record = dict(input_sha256=digest, candidate=f"{replay.VERSION}, merge_ms={args.merge_ms}",
                  modules=versions, runs=runs)
    with (out / "observed.json").open("xb") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":"),
                                allow_nan=False).encode("utf-8") + b"\n")
    verified = sum(r["replay"]["verified"] for r in runs.values())
    attempted = sum(r["attempted"] for r in runs.values())
    admitted = sum(len(r["admitted"]) for r in runs.values())
    rejected = sum(o[1] == "rejected" for r in runs.values() for o in r["offers"])
    print(f"{record['candidate']}。尝试 {attempted}，入口拒绝 {rejected}，消费 {admitted}。"
          f"原生存盘复验 {verified}/{len(runs)}。结果见 {out / 'observed.json'}")
    for run in runs.values():
        if run["error"]:
            print(run["replay"]["directory"], run["error"], file=sys.stderr)
    return int(any(run["error"] for run in runs.values()))


if __name__ == "__main__":
    try:
        sys.exit(collect(args))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        cli.error(str(exc))
