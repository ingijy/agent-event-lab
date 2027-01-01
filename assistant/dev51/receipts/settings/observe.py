"""Host adapter for the same receipt test, without changing the SDK or its scorer."""
from pathlib import Path
from hashlib import sha256
from functools import partial
import json
import runpy
import sys

D = Path(__file__).resolve().parent
def h(p): return sha256(p.read_bytes()).hexdigest()
def read(p): return json.loads(p.read_bytes())

ctl = runpy.run_path(str(D/"controlled.py"))
grade = runpy.run_path(str(D/"check_receipts.py"))["single"]


def observe(path, choose, more):
    api = ctl["driver"]("controls.py", D)
    if more:
        api["MeterSession"] = partial(api["MeterSession"], warning_choices=True)
    doc = read(path)
    specs = {k: api["MeterSpec"](**p) for k,p in doc["specs"].items()}
    rows = []
    for c in doc["cases"]:
        goal = ctl["single_goal"](c)
        row = ctl["single_trial"](api, specs, doc["initial"], c["text"], goal if choose else None)
        row["target"] = {k:c.get(k) for k in ("action","alias","limit")}
        row["result"] = api["judge"](row,c)
        row["exact_action"] = row["observed"] == row["target"]
        row["operation_verified"] = (row["exact_action"] and row["result"]["ok"] if goal else None)
        rows.append(row)
    return json.loads(json.dumps(dict(input=h(path), rows=rows, choose=choose, warning_choices=more)))


def analyze(source,report):
    data=read(source)
    assert h(source)==report["input"] and len(data["cases"])==len(report["rows"])==24
    assert not any(row["summary"]["calls"]for row in report["rows"])
    gradebook=grade(data,report,report["choose"])
    details=[]
    spec=ctl['driver']('controls.py',D)['MeterSpec']
    specs={k:spec(**p)for k,p in data['specs'].items()}
    for i,(row,case)in enumerate(zip(report["rows"],data["cases"],strict=True),1):
        assert row["request"]==case["text"]
        goal=ctl["single_goal"](case)
        visible=[r for r in row["receipts"]if r["kind"]=="control" and ctl["belongs"](r,"manual",row["turn"]) and r["text"].startswith(ctl["HEAD"])]
        menu=ctl["parse_menu"](visible[0]["text"],visible[0]["admitted"],specs)if len(visible)==1 else []
        assert len(menu)==row["user"]["options"]
        details.append(dict(id=i,kind=case["action"],offer=len(menu),
            wrong_offer=bool(menu and goal not in [a[1]for a in menu]),first_ok=bool(menu and menu[0][1]==goal),
            done=bool(row["operation_verified"]),extra=int(row["user"]["submitted"]is not None),
            chars=len(row["user"]["command"]or "")))
    assert gradebook["actions_done"][0]==sum(a["done"]for a in details)
    wrong=[a["id"]for a in details if a["wrong_offer"]]
    return dict(**gradebook,wrong_offers=wrong,offered_rows=sum(a["offer"]for a in details),
                more_chars=sum(a["chars"]for a in details),details=details)
