"""One finite, local measurement per lock. No scheduled work or model downloads."""
import argparse
from contextlib import redirect_stdout
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1] / "工程交接-v2"
BUILD = LAB / "装包体验" / "dev7-build1"
SOURCE = LAB / "交互预研"
SITE = BUILD / "profile310/Lib/site-packages"
WHEEL = "5f49b3b5c78d2bcd1da4f28c6242446bba612d584d5c8c60bbc92d434ec00a6d"
NAME = "llama3.1:8b"
WEIGHTS = "46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e"
SCENES = ("quiet", "desk", "mixed", "rush")
METHODS = ("raw", "raw_batch", "rule_first", "focus")


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(p):
    require(p.resolve() == p and p.is_file(), "file changed or missing: " + p.name)
    return sha256(p.read_bytes()).hexdigest()


def installed():
    meta = json.loads((BUILD / "manifest.json").read_bytes())
    require(meta["version"] == "0.4.0.dev7" and meta["sha256"] == WHEEL, "version")
    from zipfile import ZipFile
    whl, = BUILD.glob("*.whl")
    require(digest(whl) == WHEEL, "wheel")
    with ZipFile(whl) as z:
        members = {n: sha256(z.read(n)).hexdigest() for n in z.namelist() if n.startswith("eventlab/")}
        require(members == meta["content"] and len(members) == 37, "payload")
        require(all(digest(SITE / n) == h for n, h in members.items()), "installation")


installed()
sys.path[:0] = [str(SITE), str(HERE), str(SOURCE)]
from eventlab.domain import Event
from eventlab.live import Console
from eventlab.model import LocalModel
from eventlab.runtime import dispatch, ReplayInput
from eventlab.sources import load_replay
from compare_raw import RawConsole, Vote
from experiments.host import session, preflight, current_model


def check_imports():
    for name, module in list(sys.modules.items()):
        if name == "eventlab" or name.startswith("eventlab."):
            require(Path(module.__file__).resolve().is_relative_to(SITE / "eventlab"), "wrong runtime")
    require(Path(sys.modules["experiments.host"].__file__).resolve() == SOURCE/"experiments"/"host.py", "host")


def inputs(scene):
    require(scene in SCENES, "unexpected scenario")
    return HERE / "examples" / (scene + ".jsonl")


def lock(slots):
    check_imports()
    files = [HERE/k for k in ("measure.py", "compare_raw.py", "deliveries.py", "grounding.py",
                              "chronology.py", "audit_trials.py", "recount.py", "约定.md", "计时说明.md", "witness.py")]
    files.extend(sorted((HERE/"examples").glob("*")))
    order = []
    # Four rotations give every method each ordinal position once within a block.
    for i, scene in enumerate(SCENES if slots == 1 else SCENES[::-1]):
        k = (i + 2 * (slots-1)) % 4
        for method in (METHODS[k:] + METHODS[:k]):
            order.append(dict(scene=scene, method=method, slots=slots, sha256=digest(inputs(scene))))
    return dict(files={p.relative_to(HERE).as_posix():digest(p) for p in files},
                host_digest=digest(SOURCE/"experiments/host.py"), order=order, slots=slots,
                python=sys.version.split()[0], format="dev7-console-1", wheel=WHEEL, model=NAME,
                weights=WEIGHTS, context=4096, temperature=0, output_limit=256, structured_events=True,
                batch_limit=12, window_ms=400, per_trial=70, total_with_warmup=87)


def setup():
    import psutil
    path = Path(os.environ.get("OLLAMA_MODELS", Path.home()/".ollama/models")).resolve()
    manifest = path/"manifests/registry.ollama.ai/library/llama3.1/8b"
    require(digest(manifest) == WEIGHTS, "unverified weights")
    data = json.loads(manifest.read_bytes())
    for part in [data["config"], *data["layers"]]:
        require((path/"blobs"/part["digest"].replace(":","-")).stat().st_size == part["size"], "layer size")
    dev = preflight(psutil)
    require(dev["available_mib"] >= 2500 and dev["free_mib"] >= 10000 and dev["load_pct"] <= 20,
            "insufficient initial headroom")
    return dev


def dump(f, obj):
    b=(json.dumps(obj, ensure_ascii=False, separators=(",",":"), allow_nan=False)+"\n").encode()
    require(f.write(b) == len(b), "short write")
    f.flush()


def save(path, obj):
    with path.open("xb") as f:
        dump(f, obj)


class Terminal:
    """Actual Console writes, byte-for-byte; timestamp only AFTER the file flush."""
    def __init__(self, origin, f, accept, out):
        self.origin, self.f, self.accept, self.out = origin, f, accept, out
        self.pending = ""

    def write(self, text):
        self.pending += text
        return len(text)

    def flush(self):
        if not self.pending:
            return
        line, self.pending = self.pending, ""
        b = line.encode()
        require(self.f.write(b) == len(b), "short terminal write")
        self.f.flush()
        end = time.perf_counter_ns() - self.origin
        match = re.fullmatch(r" *(\d+) ms  (\S+)  (.*)\n", line)
        require(match is not None, "unknown terminal output")
        at, label, text = match.groups()
        kind = {"提醒":"push", "答复":"answer", "偏好":"control", "预览":"preview", "失败":"failure",
                "无效":"invalid", "提问":"question", "日历":"calendar"}[label]
        self.out.append(dict(kind=kind, at_ms=int(at), prefix=len(self.accept), done_ns=end,
                             done_ms=end/1_000_000, text=text))


def describe(job):
    return dict(kind=job.kind, ready=job.ready, events=[asdict(e) for e in job.events],
                messages=job.messages(), schema=job.response_schema() if job.kind=="event" else None)


def trial(events, spec, model, store, partial, allowance):
    slots, method = spec["slots"], spec["method"]
    engine = (RawConsole(slots=slots, batched=method=="raw_batch") if method in ("raw","raw_batch")
              else Console(method=method, slots=slots))
    original = engine.arrive
    accepted, shown, calls = [], [], []
    partial.update(accepted_ns=accepted, terminal=shown, attempts=calls)
    guard = threading.Lock()
    active=0
    peak=0

    def receive(event):
        tick = time.perf_counter_ns() - channel.origin
        require(events[len(accepted)] is event, "out-of-order arrival")
        accepted.append(tick)
        original(event)

    def ask(job):
        nonlocal active, peak
        snap = describe(job)
        with guard:
            active += 1
            peak = max(peak,active)
            record = dict(job=snap, start_ns=time.perf_counter_ns()-channel.origin)
            calls.append(record)
        try:
            response=model(job)
            record["reply"] = asdict(response)
            return response
        except Exception as err:
            record.update(error=type(err).__name__, partial_usage=getattr(err,"usage",None))
            raise
        finally:
            with guard:
                record["end_ns"] = time.perf_counter_ns() - channel.origin
                active -= 1

    engine.arrive = receive
    channel = ReplayInput(events)
    output = Terminal(channel.origin, store, accepted, shown)
    with redirect_stdout(output):
        run = dispatch(channel, ask, engine, max_calls=min(70,allowance))
        output.flush()
    partial.update(elapsed_ns=time.perf_counter_ns()-channel.origin,peak=peak,
                   runtime={k:run[k] for k in ("method","slots","calls","dropped","invalid","max_pending")})
    require(not active and peak<=slots and len(accepted)==len(events) and not channel.live(), "delivery")
    require(len(run["calls"])==len(calls) and run["method"]==method, "attempts")
    return partial


def usage(reply):
    ticks=reply.get("usage")
    require(isinstance(ticks,(tuple,list)) and len(ticks)==2 and
            all(type(v) is int and v>0 for v in ticks), "missing usage")
    return sum(ticks)


def launch(folder, cfg):
    import psutil
    require(json.loads((folder/"lock.json").read_bytes()) == cfg, "lock mismatch")
    require(set(p.name for p in folder.iterdir()) == {"lock.json"},"never overwrite")
    dev=setup()
    attempts=tokens=0
    clock=time.monotonic()
    with (folder/"monitor.jsonl").open("xb") as monitor, (folder/"trials.jsonl").open("xb") as results:
        def log(phase,**kw):
            dump(monitor,dict(phase=phase,clock=datetime.now(timezone.utc).isoformat(),**kw))
        log("start",capacity_checked=True,lock=digest(folder/"lock.json"))
        try:
            with session(NAME,slots=cfg["slots"],context=4096) as (port,host,proc,warnings):
                require(host["sha256"]==WEIGHTS and not host["cloud"] and host["device"]=="cuda","host")
                model=LocalModel(NAME,port,timeout=40,structured=True)
                def inspect():
                    resident=current_model(port,WEIGHTS)
                    ok=(not warnings and host["runner_parallel"]==[cfg["slots"]]
                        and resident["size"]==resident["size_vram"] and proc.poll() is None)
                    log("resident",after=attempts,runner=host["runner_parallel"],stats=resident,
                        valid=ok,capacity_checked=bool(preflight(psutil)))
                    require(ok,"inconsistent service")
                warm=Vote("event",0,(Event(0,"group","warm",1,"本周排班表已归档。"),),history=(({"关注词":""},),))
                reply=asdict(model(warm))
                attempts+=1
                tokens+=usage(reply)
                safe_host={k:host[k] for k in ("model","sha256","slots","context","cloud","device","quantization","version")}
                log("warmup",job=describe(warm),reply=reply,host=safe_host)
                require(reply["finish_reason"]=="stop","warmup did not finish")
                inspect()
                for n,spec in enumerate(cfg["order"]):
                    require(digest(inputs(spec["scene"]))==spec["sha256"] and not warnings,"changed input")
                    events=load_replay(inputs(spec["scene"]))
                    partial={}
                    try:
                        with (folder/f"terminal-{n:02d}.txt").open("xb") as f:
                            trial(events,spec,model,f,partial,cfg["total_with_warmup"]-attempts)
                    except BaseException:
                        log("incomplete",n=n,partial=partial)
                        raise
                    dump(results,dict(n=n,spec=spec,data=partial))
                    calls=partial["attempts"]
                    attempts+=len(calls)
                    tokens+=sum(usage(a.get("reply",{})) for a in calls)
                    require(attempts<=cfg["total_with_warmup"] and all(a["reply"].get("finish_reason")=="stop" for a in calls)
                            and not partial["runtime"]["invalid"], "incomplete model execution")
                    inspect()
                    print(n+1,"of 16",spec["scene"],spec["method"],len(calls),"calls",
                          round(time.monotonic()-clock,1),"s",flush=True)
                log("complete",attempts=attempts,tokens=tokens)
            log("closed",attempts=attempts,tokens=tokens)
        except BaseException as exc:
            log("failed",error=type(exc).__name__,attempts=attempts,tokens=tokens)
            raise
    require(not warnings and lock(cfg["slots"])==cfg,"changed or truncated")
    installed()
    save(folder/"seal.json",{p.name:digest(p) for p in sorted(folder.iterdir())})
    print("sealed",folder.name,attempts,tokens,"including warmup",flush=True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=("check","lock","run"))
    p.add_argument("slots",type=int,choices=(1,2))
    args=p.parse_args()
    cfg=lock(args.slots)
    folder=HERE/"evidence"/f"s{args.slots}"
    if args.mode=="check":
        print(setup())
    elif args.mode=="lock":
        folder.mkdir(parents=True,exist_ok=False)
        save(folder/"lock.json",cfg)
        print("locked",folder.name,digest(folder/"lock.json"))
    else:
        launch(folder,cfg)


if __name__=="__main__":
    main()
