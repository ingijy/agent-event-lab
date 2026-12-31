"""Pair transfer. A real, isolated SDK session per direct. The receiver gets no pair label."""
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from contextlib import redirect_stdout
from io import StringIO
from eventlab import replay
from eventlab.session import Session
from eventlab.mailboxes import Mailboxes
import json, runpy, sys

HERE = Path(__file__).resolve().parent
PINS = {
    "dev48": ("836aef50b93fe6f7d082b777e4bb53ba53fdffb324291e5907d8718afe7ad86d",
              "3b331ffe1491d080e7f35066c882d4642d3d65490077f54ac3d8607b77e3f1d9"),
    "dev49": ("f99d3a5f5c377fd6302f1b42f23411a2cad4f892be6737c90c9e80e6a7653f3f",
              "317e038e1ce4c10d4f9c56a136508b8ae4b6f71a7cbc8fb1db6ecc72190dc604"),
}
DATA = {"pairs.json": "f1a9ecbf88ab7ddefcbb7ad1c3b4640f5daabe4ef459e4c4dd669bfcb4bb202a",
        "criteria.md": "cba25ef40a08152d64d5918edf01a558acce5eb0d81c6849dd4730380422d191"}
ROUTES = {"focus": ("focus", False, True), "rule_first": ("rule_first", False, True),
          "copy": ("focus", True, True), "denied": ("focus", False, False)}


def check(b, message):
    if not b:
        raise ValueError(message)


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def verify_install(directory, tag):
    checker_hash, wheel = PINS[tag]
    p = directory / "验安装.py"
    check(digest(p) == checker_hash, "verify installed distribution with the expected checker")
    api = runpy.run_path(str(p))
    check(api["WHEEL_SHA"] == wheel and api["VERSION"] == "0.4.0." + tag, "checker binding")
    with redirect_stdout(StringIO()):
        api["verify_install"]()
    check(version("agent-event-lab") == api["VERSION"], "installed version")


def read():
    check(all(digest(HERE / name) == d for name, d in DATA.items()), "fixture mismatch")
    rows = json.loads((HERE / "pairs.json").read_bytes())
    check(type(rows) is list and len(rows) == 32, "pair count")
    for r in rows:
        check(isinstance(r["source"], str) and r["source"].strip(), "source")
        check(type(r["must"]) is int and r["must"] in (0, 1), "pair label")
        check(type(r["messages"]) is list and len(r["messages"]) == 2, "pair messages")
        a, b = r["messages"]
        check(a != b and all(isinstance(t, str) and t.strip() for t in (a, b)), "pair content")
    return rows


class Flow(Mailboxes):
    def __init__(self, readable=True):
        super().__init__({"feed":lambda *a: readable},explicit_recipients=True)
        self.t=0
        self.plan=[]
    def clock(self):
        return self.t
    def pause(self, active, deadline):
        assert not active
        if self.due(self.t):
            return
        if self.plan and (deadline is None or self.plan[0][0]<=deadline):
            self.t,action=self.plan.pop(0)
            action()
        elif deadline is not None:
            self.t=max(self.t,deadline)
        else:
            self.close()

def current(text, method, copy_only=False, read=True):
    q=Flow(read)
    user=[]
    def receive(message):
        user.append([message.kind,message.at,message.text])
        return True
    app=Session(q,method,receiver=receive,capture=True,track_mail=True,window=3)
    q.plan=[(40,lambda:q.mailbox("feed").post("r",1,text,direct=True,copy_only=copy_only))]
    d=app.run(None,max_calls=0)
    check(d["calls"]==0 and replay.verify(*replay.snapshot(app))==d, "playback")
    return dict(ack=user,alerts=d["alerts"],received=d["received"],calls=d["calls"])



def compute(rows, route, outcomes):
    check(len(outcomes) == 2*len(rows), "receipt count")
    needed = route in ("focus", "rule_first")
    missing, extras, wrong, failed, all_rows = [], [], [], [], []
    complete = n_need = got = n_quiet = errors = late = 0
    for i, row in enumerate(rows):
        ok = True
        for j, text in enumerate(row["messages"]):
            num = 2*i+j
            rec = outcomes[num]
            ident = [i+1, j+1]
            need = needed and j == row["must"]
            ack = rec["ack"]
            check(rec["calls"] == 0 and rec["received"] == 1, "ingress/accounting")
            check(rec["alerts"] == sum(a[0] == "push" for a in ack), "receipt accounting")
            good = [a for a in ack if a[0] == "push" and text in a[2]]
            if ack and len(good) != len(ack):
                wrong.append(ident)
            if need:
                n_need += 1
                if good:
                    got += 1
                    if good[0][1] > 1040:
                        late += 1
                else:
                    missing.append(ident)
                if len(ack) != 1 or not good:
                    ok = False
            else:
                n_quiet += 1
                if ack:
                    ok = False
                    errors += 1
            extra = len(ack) - int(bool(need and good))
            extras.extend([ident] * extra)
            all_rows.append(dict(pair=i+1, side=j+1, need=need, writes=len(ack),
                                 matched=bool(good), extra=extra))
        if ok:
            complete += 1
        else:
            failed.append(i+1)
    return dict(pairs=len(rows), exact=complete, missed=len(missing), needs=n_need, got=got,
                quiet=n_quiet, disturbed=errors, extras=len(extras), wrong_content=wrong,
                late_virtual_1s=late, failed=failed, missed_on=missing, extra_on=extras,
                explicit_owner_turns=0, by_message=all_rows)


def collect(tag, directory):
    verify_install(directory, tag)
    rows = read()
    messages = [text for row in rows for text in row["messages"]]
    routes = {}
    for route, (method, cc, allow) in ROUTES.items():
        raw = [current(t, method, cc, allow) for t in messages]
        routes[route] = dict(receipts=raw, metrics=compute(rows, route, raw))
    return dict(version="0.4.0."+tag, wheel=PINS[tag][1], inputs=DATA,
                protocol=digest(Path(__file__)), routes=routes)


def audit(path, tag):
    rows = read()
    obj = json.loads(path.read_bytes())
    check(obj["inputs"] == DATA and obj["wheel"] == PINS[tag][1] and
          obj["version"] == "0.4.0." + tag and obj["protocol"] == digest(Path(__file__)), "binding")
    check(set(obj["routes"]) == set(ROUTES), "routes")
    for name, r in obj["routes"].items():
        check(compute(rows, name, r["receipts"]) == r["metrics"], "recount " + name)
    return obj


def compact(result):
    fields = ("got", "needs", "disturbed", "quiet", "exact", "pairs", "missed", "extras")
    return {name: {key: r["metrics"][key] for key in fields} for name, r in result["routes"].items()}


if __name__ == "__main__":
    check(sys.flags.isolated and sys.flags.dont_write_bytecode and __debug__, "use python -I -B")
    if len(sys.argv) == 1:
        for tag in PINS:
            print(tag, json.dumps(compact(audit(HERE / (tag + ".json"), tag))))
    else:
        check(len(sys.argv) == 4 and sys.argv[1] in PINS, "probe.py dev48|dev49 kit output.json")
        tag, kit, target = sys.argv[1], Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve()
        check(not target.exists() and target.parent == HERE and target.suffix == ".json", "output")
        first = collect(tag, kit)
        with target.open("x", encoding="utf8", newline="\n") as f:
            f.write(json.dumps(first, ensure_ascii=False, allow_nan=False, indent=2)+"\n")
        check(first == audit(target, tag), "write")
        print(tag, json.dumps(compact(first)))
