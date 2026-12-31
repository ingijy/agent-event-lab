"""Installed-package exerciser. No scoring logic and no access to the source tree."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
from importlib import metadata
import json
from pathlib import Path
import runpy
import sys
from time import sleep

from eventlab import replay

HERE=Path(__file__).resolve().parent
def load(path):return json.loads(path.read_bytes())
def sig(path):return sha256(path.read_bytes()).hexdigest()
def save(path,value):
    with path.open("x",encoding="utf-8",newline="\n") as out:
        json.dump(value,out,ensure_ascii=False,indent=1,allow_nan=False)
        out.write("\n")
    return sig(path)
def utc():return datetime.now(timezone.utc).isoformat()

def run(person, mode, slots, dest, events, cfg):
    dest.mkdir()
    tables={name:{}for name in cfg["feeds"]}
    rights=("read","push","invalidate","status")
    grants={name:{p:rights for p in ("xin","wu")}for name in tables}
    notes,offers=[],[]
    def receive(message):
        notes.append(dict(written=box.clock(),note=asdict(message)))
        return True
    connect=runpy.run_path(str(HERE/"bridge.py"))["connect"]
    box,owner,app=connect(person,tables,cfg,grants,receive,slots)
    seq=0
    with ThreadPoolExecutor(1)as pool:
        future=pool.submit(app.run,None,max_calls=0)
        try:
            for i,e in enumerate(events,1):
                sleep(max(0,e["at"]-box.clock())/1000)
                offer=dict(row=i,at=box.clock())
                if "owner"in e:
                    seq+=1
                    owner.work(seq,e["owner"])
                elif "revoke"in e:
                    grants[e["revoke"]][e["user"]]=tuple(e["retain"])
                elif "restore"in e:
                    grants[e["restore"]][e["user"]]=rights
                else:
                    name,key=e["origin"],e["key"]
                    if "value"in e:tables[name][key]=e["value"]
                    feed=box.port(name)
                    ack=feed.notify(key) if mode=="notify" else feed.refresh([key])
                    offer["intake"]=[asdict(item)for item in ack]
                offer["admitted"]=box.clock()
                offers.append(offer)
            sleep(max(0,2090-box.clock())/1000)
        finally:box.close()
        summary=future.result(7)
    record=dict(person=person,mode=mode,slots=slots,notes=notes,offered=offers,
                issues=[asdict(r)for r in box.issues()],summary=summary)
    raw=save(dest/"receipts.json",record)
    ordered,info=replay.snapshot(app)
    assert replay.verify(ordered,info)==summary
    detail={"input":sig(HERE/"changes.jsonl"),"config":sig(HERE/"config.json"),"bridge":sig(HERE/"bridge.py"),
            "profile":person,"slots":slots,"mode":mode}
    replay.save(app,dest/"recording",detail=detail)
    return dict(key=dest.name,raw=raw,receipt_count=len(notes),reviewed=sig(dest/"recording/observed.json"))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    folder=parser.parse_args().output.resolve()
    assert __debug__ and sys.flags.isolated and sys.dont_write_bytecode
    version=metadata.version("agent-event-lab")
    assert version==replay.VERSION=="0.4.0.dev50"
    assert Path(replay.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    folder.mkdir()
    scripts={p:sig(HERE/p)for p in ["bridge.py","config.json","changes.jsonl","exercise.py"]}
    first=save(folder/"start.json",dict(at=utc(),scripts=scripts,version=version))
    events=[json.loads(l)for l in (HERE/"changes.jsonl").read_text(encoding="utf8").splitlines()]
    cfg=load(HERE/"config.json")
    rows=[]
    for cap in (1,2):
        for mode in ("notify","refresh"):
            for who in ("xin","wu"):
                sub=folder/f"{who}-{mode}-{cap}"
                try:
                    rec=run(who,mode,cap,sub,events,cfg)
                except Exception as exc:
                    rec=dict(key=sub.name,error=type(exc).__name__,why=str(exc)[:260])
                rows.append(rec)
                print(rec["key"],rec.get("error","ok"),rec.get("why",""),flush=True)
    assert all(sig(HERE/p)==v for p,v in scripts.items())
    print(save(folder/"end.json",dict(at=utc(),start=first,profiles=rows)))
    if any("error"in r for r in rows):raise SystemExit(1)
if __name__=="__main__":main()
