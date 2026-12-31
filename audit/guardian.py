"""Stable local bootstrap. Never imports a staged release. Approval and rollback are operator-only."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import subprocess
import sys
import time
from contextlib import closing

REMOTE = "repos/ingijy/agent-event-lab"
BRANCH = "coordination-observer"
MODULES = ("audit.py","native.py","measures.py","policy.py","progress.py","boundary.py")
CAP = 180000
STORE_LIMIT = 12
REVIEW_SLOTS = 2
SPEC = "AEL51-native-4"


def expect(test, why):
    if not test:
        raise ValueError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def rev(s):
    expect(isinstance(s,str) and re.fullmatch("[0-9a-f]{40}",s) and s != "0"*40,"invalid revision")
    return s


def unique(seq):
    expect(len(seq)==len(dict(seq)), "duplicate key")
    return dict(seq)


def decode(data):
    return json.loads(data,object_pairs_hook=unique)


def api(path):
    result=subprocess.run(["gh","api","--hostname","github.com",REMOTE+path],input=b"",
                          capture_output=True,timeout=10,env=dict(os.environ,GH_PROMPT_DISABLED="1",GH_NO_UPDATE_NOTIFIER="1"))
    expect(result.returncode==0 and len(result.stdout)<800000,"unavailable")
    return decode(result.stdout)


def source(name, commit, call=api):
    expect(name in (*MODULES,"release.json"),"file")
    url = "/contents/audit/"+name+"?ref="+rev(commit)
    x = call(url)
    expect(x["path"]=="audit/"+name and x["type"]=="file" and x["encoding"]=="base64" and
           0 < x["size"] <= CAP,"unexpected object")
    raw=base64.b64decode("".join(x["content"].split()),validate=True)
    expect(len(raw)==x["size"],"size mismatch")
    return raw


def manifest(blobs):
    expect(set(blobs)==set(MODULES) and all(0<len(b)<=CAP for b in blobs.values()),"unexpected file")
    return (json.dumps(dict(schema=1,protocol=SPEC,python="3.10+",local_api=1,
                            files={k:sha(v) for k,v in blobs.items()}),sort_keys=True,indent=2)+"\n").encode()


def validate(raw):
    expect(len(raw)<4096,"manifest size")
    x=decode(raw)
    expect(type(x) is dict and set(x)=={"schema","protocol","python","local_api","files"}
           and type(x["schema"]) is int and x["schema"]==1 and type(x["local_api"]) is int and x["local_api"]==1
           and x["protocol"]==SPEC and x["python"]=="3.10+" and sys.version_info >= (3,10),"incompatible")
    expect(set(x["files"])==set(MODULES) and all(re.fullmatch(r"[0-9a-f]{64}",v) for v in x["files"].values()),"files")
    return x["files"]


def check(path, expected):
    expect(path.is_dir() and path.resolve()==path,"unsafe path")
    expect({f.name for f in path.iterdir()}=={*MODULES,"release.json"},"incomplete or unexpected module")
    for name in (*MODULES,"release.json"):
        f=path/name
        expect(f.resolve()==f and f.is_file() and f.stat().st_size <= CAP,"not a plain file")
    raw=(path/"release.json").read_bytes()
    expect(sha(raw)==expected,"manifest does not match local approval")
    for name,digest in validate(raw).items():
        expect(sha((path/name).read_bytes())==digest,"file changed")
    return path


def store(folder):
    folder=folder.resolve()
    folder.mkdir(exist_ok=True,parents=True)
    path=folder/"releases.sqlite3"
    expect(path.resolve()==path,"linked database")
    con=sqlite3.connect(path,timeout=.25)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, manifest TEXT, test_digest TEXT);
    CREATE TABLE IF NOT EXISTS switches(n INTEGER PRIMARY KEY, active TEXT, previous TEXT, at INTEGER);
    CREATE TABLE IF NOT EXISTS checks(id INTEGER PRIMARY KEY, at INTEGER,status TEXT,seen TEXT);
    """)
    return con


def active(db):
    return db.execute("SELECT active,previous FROM switches ORDER BY n DESC LIMIT 1").fetchone() or (None,None)


def archive_one(path,backup):
    # An exclusive receipt directory preserves both copies, even across a crash.
    rev(path.name)
    manifest_path=path/"release.json"
    expect(path.resolve()==path and manifest_path.resolve()==manifest_path and
           manifest_path.is_file() and manifest_path.stat().st_size<4096,"unsafe manifest")
    digest=sha(manifest_path.read_bytes())
    check(path,digest)
    receipt=Path(tempfile.mkdtemp(prefix=path.name+"-",dir=backup))
    copy=receipt/"copy"
    copy.mkdir()
    for item in (*MODULES,"release.json"):
        (copy/item).write_bytes((path/item).read_bytes())
    check(copy,digest)
    check(path,digest)
    path.rename(receipt/"original")


def archive_enabled(folder):
    backup=folder.parent/"previous"
    flag=backup/"auto-archive-v1"
    return (folder.name=="versions" and backup.resolve()==backup
            and flag.resolve()==flag and flag.is_file() and flag.stat().st_size==7
            and flag.read_bytes()==b"enabled" and not os.path.lexists(folder.parent/"STOP"))


def at_capacity(folder,db):
    """Keep space for the last discovery and its successor without moving approved code."""
    dirs=[p for p in folder.iterdir() if p.is_dir()]
    if len(dirs)<STORE_LIMIT:
        return False
    if not archive_enabled(folder):
        return True
    approved={key for (key,) in db.execute("SELECT id FROM approvals")}
    # Only a present, ordinary, locally approved directory earns headroom.
    # Orphans and unfinished downloads consume the same slots as pending reviews.
    kept=sum(p.name in approved and p.resolve()==p for p in dirs)
    return len(dirs)-kept>=REVIEW_SLOTS


def reserve(folder,db,tip):
    dirs=[p for p in folder.iterdir() if p.is_dir()]
    backup=folder.parent/"previous"
    if 10<=len(dirs)<=STORE_LIMIT and archive_enabled(folder):
        protected={tip}
        for (key,) in db.execute("""SELECT id FROM approvals UNION SELECT active FROM switches
                                    UNION SELECT previous FROM switches UNION SELECT seen FROM checks"""):
            protected.add(key)
        count=len(dirs)
        for path in sorted(dirs,key=lambda p:p.lstat().st_mtime_ns):
            if count<=9:
                break
            if path.name in protected or not re.fullmatch("[0-9a-f]{40}",path.name):
                continue
            try:
                archive_one(path,backup)
            except (ValueError,TypeError,KeyError,RecursionError,OverflowError):
                continue
            count-=1
    expect(not at_capacity(folder,db),"review pending releases before more downloads")


def discover(folder,db,call=api,refresh=False):
    """At most one discovery per hour at a natural boundary. No automatic authorization."""
    folder=folder.resolve()
    now=int(time.time())
    prior=db.execute("SELECT at,status,seen FROM checks WHERE id=1").fetchone()
    if prior and not refresh and 0<=now-prior[0]<3600:
        return dict(status=prior[1],seen=prior[2],cached=True)
    stamp=now
    tip=None
    result="unavailable"
    try:
        head=call("/branches/"+BRANCH)
        expect(head["name"]==BRANCH,"branch")
        tip=rev(head["commit"]["sha"])
        if active(db)[0]==tip:
            result="current"
        else:
            result="incompatible"
            raw=source("release.json",tip,call)
            files=validate(raw)
            result="invalid"
            current=active(db)[0]
            previous=db.execute("SELECT manifest FROM approvals WHERE id=?",(current,)).fetchone()
            blobs={}
            directory=folder/tip
            if directory.exists():
                check(directory,sha(raw))
            else:
                # Keep remote integrity checks even for a matching manifest.
                for name in MODULES:
                    blobs[name]=source(name,tip,call)
                    expect(sha(blobs[name])==files[name],"wrong object")
            if previous==(sha(raw),):
                check(folder/rev(current),sha(raw))
                result="current"
            else:
                if blobs:
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        if not directory.exists():
                            reserve(folder,db,tip)
                            work=folder/("pending-"+os.urandom(8).hex())
                            work.mkdir()
                            for name,data in blobs.items():
                                (work/name).write_bytes(data)
                            (work/"release.json").write_bytes(raw)
                            check(work,sha(raw))
                            work.rename(directory)
                check(directory,sha(raw))
                result="review_required"
    except (sqlite3.OperationalError,OSError,subprocess.SubprocessError,ValueError,KeyError,TypeError,AttributeError,RecursionError):
        pass
    with db:
        db.execute("""INSERT INTO checks VALUES(1,?,?,?) ON CONFLICT(id) DO UPDATE SET
                   at=excluded.at,status=excluded.status,seen=excluded.seen WHERE checks.at<excluded.at""",(stamp,result,tip))
    return dict(status=result,seen=tip,cached=False)


def switch(folder, db, expected, approval=None):
    """Both the candidate AND evidence of local review must be supplied by a local operator."""
    folder=folder.resolve()
    with db:
        db.execute("BEGIN IMMEDIATE")
        current,last=active(db)
        expect(expected==current,"stale operator decision")
        if approval is not None:
            expect(set(approval)=={"reviewed","commit","manifest","protocol","checks_passed","test_digest"}
                   and approval["reviewed"] is True and approval["checks_passed"] is True
                   and approval["protocol"]==SPEC and re.fullmatch("[0-9a-f]{64}",approval["test_digest"]),"approval")
            tip=rev(approval["commit"])
            expect(tip!=current,"already active")
            check(folder/tip,approval["manifest"])
            db.execute("INSERT OR IGNORE INTO approvals VALUES(?,?,?)",(tip,approval["manifest"],approval["test_digest"]))
        else:
            tip=rev(last)
        expected_hash=db.execute("SELECT manifest FROM approvals WHERE id=?",(tip,)).fetchone()
        expect(expected_hash,"unapproved")
        check(folder/tip,expected_hash[0])
        db.execute("INSERT INTO switches(active,previous,at) VALUES(?,?,?)",(tip,current,int(time.time())))
        db.execute("UPDATE checks SET at=0 WHERE id=1")
    return tip


def selected(folder,db):
    for index,tip in enumerate(active(db)):
        if not tip:
            continue
        try:
            entry=db.execute("SELECT manifest FROM approvals WHERE id=?",(tip,)).fetchone()
            if entry:
                return check(folder.resolve()/rev(tip),entry[0]), bool(index)
        except (OSError, ValueError, TypeError, KeyError):
            pass
    raise ValueError("no intact approved version")


def cli():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("discover","status","approve","rollback","check","stage","preview"))
    p.add_argument("--root",type=Path,required=True,help="local trusted installation, never a repository")
    p.add_argument("--role",choices=("engine","review"))
    p.add_argument("--previous",help="locally verified current revision, or initial")
    p.add_argument("--approval",type=Path)
    p.add_argument("--evidence",type=Path)
    p.add_argument("--refresh",action="store_true")
    a=p.parse_args()
    root=a.root.resolve()
    folder=root/"versions"
    expect(folder==folder.resolve(),"linked store")
    with closing(store(folder)) as db:
        if a.action=="discover":
            print(json.dumps(discover(folder,db,refresh=a.refresh)))
        elif a.action in ("approve","rollback"):
            previous=None if a.previous=="initial" else rev(a.previous)
            approval=None
            if a.action=="approve":
                expect(a.approval and a.evidence and all(f.is_file() and f.resolve().parent==root and not f.is_symlink()
                      for f in (a.approval,a.evidence)),"local operator files required")
                approval=decode(a.approval.read_bytes())
                proof=decode(a.evidence.read_bytes())
                expect(sha(a.evidence.read_bytes())==approval["test_digest"] and proof["passed"] is True
                       and proof["commit"]==approval["commit"] and proof["manifest"]==approval["manifest"],"local test identity")
            print(json.dumps(dict(selected=switch(folder,db,previous,approval))))
        elif a.action=="status":
            selected_path, fallback=selected(folder,db)
            print(json.dumps(dict(active=active(db),selected=selected_path.name,fallback=fallback)))
        else:
            expect(a.role,"role required")
            path,fallback=selected(folder,db)
            if (root/("STOP-"+a.role)).exists() or (root/"STOP").exists():
                print('{"status":"disabled"}')
                return 2
            if a.action=="stage" and not fallback:
                found=discover(folder,db,refresh=a.refresh)
                notice=found["status"]
            else:
                notice="unknown"
            args=[sys.executable,"-I","-B","-S","-X","utf8",str(path/"boundary.py"),str(root),
                  a.action,a.role,notice,"fallback" if fallback else "active"]
            env=dict(os.environ)
            env.pop("AEL51_STAGE",None)
            if a.action=="stage" and not fallback:
                try:
                    env["AEL51_STAGE"]=json.dumps(dict(
                        bootstrap=sha(Path(__file__).read_bytes()),manifest=sha((path/"release.json").read_bytes()),
                        archive=archive_enabled(folder),full=at_capacity(folder,db),
                        selected=path.name,candidate=found["seen"],state=notice))
                except (OSError,ValueError,RuntimeError,sqlite3.OperationalError):
                    pass
            return subprocess.call(args,timeout=85,env=env)
    return 0


if __name__=="__main__":
    try:
        sys.exit(cli())
    except Exception:
        sys.exit("Management unavailable. Keep the last verified decision and any pause.")
