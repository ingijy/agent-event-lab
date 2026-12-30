"""Run the two fixed sets separately from the redistributable teaching control."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import time

from eventlab.cli import fingerprint
from eventlab.model import LocalModel
from eventlab.runtime import drive
from .corpus import inputs
from .host import session
from .mixed import ARMS, Mixed, stream
from .record import Meter, write_line
from .run_guard import point
from .run_joint import outputs
from .run_live import Trace
from .run_roles import warm

SOURCE = {
    "example": ("experiments/example.json", "74471e4e3d0f8c91052b8204344ff595f42f6747718dcd0138ecdb7e353463bb"),
    "06": ("../role-check/inputs.json", "ad0b69b3b7b7d0abc6d6ec8e836d1b4e358a3225a068b27dd136cc7f9336a362"),
    "10": ("../transfer-2/inputs.json", "4656935abdddd211f51a56ede08529611e8bcfa8cb586dffa5e98fcc1c9c734e"),
}
LIMIT = {"example": 180, "development": 1261}


def prepare(mode, root):
    if mode not in LIMIT:
        raise ValueError("unknown dataset scope")
    sources = {}
    for name in (("example",) if mode == "example" else ("06", "10")):
        rel, digest = SOURCE[name]
        corpus, actual = inputs(root / rel)
        if digest != actual:
            raise ValueError("mixed input changed")
        sources[name] = corpus
    return sources


def schedule(sources):
    for name, corpus in sources.items():
        for i, sample in enumerate(corpus):
            events = stream(sample["messages"])
            for j, role in enumerate(sample["profiles"]):
                case = i*2 + j
                order = ARMS[case:] + ARMS[:case]
                for arm in (order[::-1] if name == "10" else order):
                    yield name, case, arm, role, events


def capture(provider, role, events, arm, allowance, *, subject=None, chunks=False):
    meter = Meter(provider, chunks=chunks)
    engine = Trace(Mixed(arm, role) if subject is None else subject)
    error = None
    try:
        drive(events, meter, engine, max_calls=allowance)
        if engine.arrivals != events or engine.unstarted:
            raise ValueError("unprocessed source")
    except Exception as exc:
        error = type(exc).__name__
    return dict(stream_sha256=fingerprint(events), timeline=engine.timeline,
                error=error, run=outputs(engine), **meter.evidence())


def run(mode, path, root, *, codec=False, split=False, factors=False, chunks=False):
    import psutil

    if path.exists():
        raise FileExistsError(path)
    if mode != "example" and Path(__file__).resolve().parents[1] in path.resolve().parents:
        raise ValueError("keep unpublished logs outside this worktree")
    sources = prepare(mode, root)
    if sum((codec, split, factors, chunks)) > 1:
        raise ValueError("separate experiments")
    if chunks:
        from .factors import Factor, CHUNK_LIMITS, chunks as paired_batches
        tasks, budget, factory, protocol = paired_batches(sources), CHUNK_LIMITS[mode], Factor, "chunks"
    elif factors:
        from .factors import Factor, LIMITS, schedule as factor_schedule
        tasks, budget, factory, protocol = factor_schedule(sources), LIMITS[mode], Factor, "factors"
    elif split:
        from .split import Split, LIMITS, schedule as split_schedule
        tasks, budget, factory, protocol = split_schedule(sources), LIMITS[mode], Split, "split"
    elif codec:
        from .codec import EncodingTrial, LIMITS, schedule as codec_schedule
        tasks, budget, factory, protocol = codec_schedule(sources), LIMITS[mode], EncodingTrial, "codec"
    else:
        tasks, budget = ((*task, "vote") for task in schedule(sources)), LIMIT[mode]
        factory, protocol = None, "vote"
    name = "llama3.1:8b"
    with session(name) as (port, host, proc, warnings):
        provider = LocalModel(name, port, timeout=45, structured=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            start = time.perf_counter()
            write_line(f, kind="host", host=host, started=datetime.now(timezone.utc).isoformat(),
                       mode=mode, inputs={k: SOURCE[k][1] for k in sources}, temperature=0,
                       schema=True, max_tokens=256, protocol=protocol)
            try:
                psutil.cpu_percent()
                warm(provider, f, "index")
                calls = 1
                for data, case, arm, role, events, encoding in tasks:
                    meta = dict(dataset=data, case=case, arm=arm)
                    if codec:
                        meta["encoding"] = encoding
                    elif split:
                        meta["split"] = encoding
                    elif factors:
                        meta["factor"] = encoding
                    elif chunks:
                        encoding, repeat = encoding
                        meta.update(factor=encoding, repeat=repeat)
                    before = point(port, host, proc, warnings)
                    write_line(f, kind="sample", **meta, **before)
                    if not before["valid"]:
                        raise RuntimeError("resource guard")
                    subject = factory(arm, role, encoding) if factory else None
                    result = capture(provider, role, events, arm, min(len(events), budget-calls), subject=subject,
                                     chunks=chunks)
                    calls += len(result["attempts"])
                    write_line(f, kind="trial", **meta, **result)
                    if (result["error"] or result["run"]["invalid"] or warnings
                            or any(not a.get("usage") or a["finish_reason"] != "stop"
                                   or a["usage"][0] >= host["context"] for a in result["attempts"])):
                        raise RuntimeError("failed, incomplete, truncated or over budget")
                    print(data, case, arm, encoding, "attempts", calls, "elapsed", round(time.perf_counter()-start), flush=True)
                write_line(f, kind="complete", calls=calls, warnings=warnings, runner_parallel=host["runner_parallel"],
                           elapsed=round(time.perf_counter()-start, 3))
            except Exception as exc:
                write_line(f, kind="abort", error=type(exc).__name__, warnings=warnings)
                raise


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=LIMIT)
    p.add_argument("out", type=Path)
    study = p.add_mutually_exclusive_group()
    study.add_argument("--codec", action="store_true", help="run the separate vote/boolean comparison")
    study.add_argument("--split", action="store_true", help="run the separate size and release comparison")
    study.add_argument("--factors", action="store_true", help="hold structured delivery fixed")
    study.add_argument("--chunks", action="store_true", help="observe provisional B/D response fragments")
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = p.parse_args()
    run(args.mode, args.out, args.root, codec=args.codec, split=args.split, factors=args.factors, chunks=args.chunks)
