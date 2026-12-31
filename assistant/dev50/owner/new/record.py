"""Replay owner requests on the installed distribution, preserving first receipts."""
from hashlib import sha256
from pathlib import Path
from importlib.metadata import version
import json, runpy, sys

HERE = Path(__file__).resolve().parent

def load(name):
    return runpy.run_path(str(HERE / name))

def direct_mail(path):
    # Run each item in a fresh session. Never pass an oracle to the inbox.
    items = json.loads(path.read_bytes())
    collect = load('duties.py')['current']
    actions = (('focus','focus',False,True), ('rule_first','rule_first',False,True),
               ('copy','focus',True,True), ('denied','focus',False,False))
    return {route: [collect(r["text"], mode, copy_only=cc, read=allow) for r in items]
            for route,mode,cc,allow in actions}

def observe(case_root):
    """Read from local synthetic fixtures. No model and no file writes."""
    assert sys.flags.isolated and sys.flags.dont_write_bytecode and __debug__
    import eventlab
    assert Path(eventlab.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    api=load("controlled.py")
    yield "direct",direct_mail(case_root / "duties.json")
    yield "topics",load("focus_turns.py")["run"](case_root / "plans.json",True)
    for suffix, choose in [("original",False),("selected",True)]:
        yield "single-"+suffix,api["run"](case_root/"samples.json",choose=choose)
        yield "multi-"+suffix,api["collect"](case_root/"cases.json",choose=choose)


def collect(root, folder):
    folder.mkdir(exist_ok=False, parents=True)
    book = {}
    for name, data in observe(root):
        p = folder / (name + ".json")
        with p.open("x", encoding="utf8", newline="\n") as f:
            print(json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":")), file=f)
        book[p.name] = sha256(p.read_bytes()).hexdigest()
    return book
