"""Offline owner controls. Only the simulated person sees a target after the first answer."""
import json
from pathlib import Path
import runpy
from hashlib import sha256

HOME = Path(__file__).resolve().parent
PINS = {"controlled.py":"b48f92f17ef46aff8ffd5c1635b51d50decc0cf348630306753dba8857f5b0b7","controls.py":"c8bbe0f4fc4b50db0cd61a4327083a5d3deb65aa8a1ca122fca4ce14f35e81d7","check_receipts.py":"cb8dc93b00f4b3c4b8333521c664b5b9f3effe0835bbfa55dcf645e2a5bcc248"}

def api():
    for n,d in PINS.items():
        q=HOME/n
        if q.resolve()!=q or sha256(q.read_bytes()).hexdigest()!=d:
            raise ValueError(n)
    return runpy.run_path(str(HOME/'controlled.py')),runpy.run_path(str(HOME/'check_receipts.py'))

def capture(source, allow):
    raw=api()[0]["run"](source,choose=allow)
    return json.loads(json.dumps(raw,ensure_ascii=False,allow_nan=False))

def grade(source, raw, allow):
    check=api()[1]["single"]
    data=source.read_bytes()
    test=json.loads(data)
    if (raw["input"]!=sha256(data).hexdigest() or len(test["cases"])!=24
            or raw["count"]!=len(test["cases"]) or any(q["summary"]["calls"] for q in raw["rows"])):
        raise ValueError("input or cost mismatch")
    p=check(test,raw,allow)
    if not allow and p["extra"]:
        raise ValueError("unexpected choice")
    return p

def recover(source, observed, allow):
    actual=grade(source,observed,allow)
    if actual!=grade(source,capture(source,allow),allow):
        raise ValueError("different outcome")
    return actual
