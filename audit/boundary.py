"""Only called by the locally approved bootstrap at an existing, authorized boundary."""
from contextlib import closing
import json
import os
from pathlib import Path
import sys
import sqlite3
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import audit
import measures
import native
import policy
import progress


def update(folder, role, cfg):
    require = audit.require
    home=Path(os.environ.get("CODEX_HOME",Path.home()/".codex")).resolve(strict=True)
    require(set(cfg["roots"])=={role}, "role-specific scope only")
    view=folder/"observed.json"
    with closing(native.initialize(folder/"index.sqlite3")) as db:
        info,nodes=native.scan(home,cfg,db)
        require(not any(info[k] for k in ("partial","detached","missing")), "incomplete read")
        # The view is compact and fully recomputable. Always rebuild at a material stage,
        # including after interrupted export. Unchanged streams are never parsed twice.
        db.execute("BEGIN IMMEDIATE")
        try:
            result=measures.summarize(db,nodes,native.ms(cfg["since"]))
            require(set(result["lanes"])=={role},"incorrect scope")
            result["coverage"]={k:info[k] for k in ("missing","partial","detached")}
            native.save(view,result)
            db.commit()
        except Exception:
            db.rollback()
            raise
    return result


def report(folder,view,role,release,profile,notice):
    if role=="engine" and "bundle" in profile:
        package=progress.current_product(Path(profile["bundle"]),profile["layout"],folder/"product-cache.json")
    else:
        package=None
    pending=[]
    ledger=progress.read_tickets(Path(profile["ledger"]),role,pending) if "ledger" in profile else None
    prefs=folder/"preferences.json"
    preference=audit.decode(prefs.read_bytes()) if prefs.is_file() else None
    if preference and preference.get("release")!=release:
        preference=None
    kwargs=dict(product=package,ledger=ledger,program=notice,preference=preference)
    # Only a local reconstruction aid. Nothing in this file authorizes work.
    local=dict(role=role,observer=release,ledger=ledger,pending=pending if ledger else None,
               current_package=package,last_turn=view["lanes"][role]["agents"][0]["turns"][-1:] or None,
               status="hold",recheck=["authority","pause","budget","goal","candidate","criteria","inflight",
               "sequence","pending_vs_artifacts","pinned_rules","prior_receipts"])
    local["local_returns"] = view["lanes"][role].get("local_returns")
    local["read_order"] = ["version_and_changes","selected_fields","exceptions","visual_if_needed"]
    native.save(folder/"handover.json",local)
    return progress.compact(view,role,release,**kwargs),kwargs


def execute(root,action,role,notice,fallback):
    audit.require(role in native.LANES and action in ("check","preview","stage"),"action")
    folder=root/role
    audit.require(folder.is_dir() and folder.resolve()==folder and not (root/"STOP").exists() and
                  not (root/("STOP-"+role)).exists(),"stopped")
    # Lock BEFORE any local role read, including the ticket and package snapshot.
    with closing(sqlite3.connect(folder/"writer.sqlite3",timeout=.1)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        return observe(root,folder,action,role,notice,fallback)


def observe(root,folder,action,role,notice,fallback):
    audit.require(not (root/"STOP").exists() and not (root/("STOP-"+role)).exists(),"stopped")
    profile=audit.decode((folder/"local.json").read_bytes())
    audit.require(profile["role"]==role and set(profile["scope"]["roots"])=={role},"role")
    release=HERE.name
    if action=="check":
        prefs=folder/"preferences.json"
        try:
            item=policy.Reader(folder/"rules",role).inspect()
        except policy.ERRORS:
            previous=audit.decode(prefs.read_bytes()) if prefs.is_file() else {}
            last=previous.get("ready") if previous.get("role")==role else None
            item=dict(role=role,status="keep_previous",program_status="local_error",
                      ready=last if audit.version(last) else None)
            native.save(prefs,dict(release=release,**item))
            print(json.dumps(dict(role=role,status="local_error",collector=release)))
            return 2
        native.save(prefs,dict(release=release,**item))
        print(json.dumps(dict(item,collector=release)))
        return int(item["status"]=="keep_previous")
    if fallback and action=="stage":
        raise ValueError("fallback is read only")
    status={"current":"unchanged","review_required":"review_required","invalid":"keep_previous",
            "incompatible":"keep_previous","unavailable":"keep_previous"}.get(notice,"unknown")
    view=update(folder,role,profile["scope"])
    data,kwargs=report(folder,view,role,release,profile,status)
    if action=="preview":
        native.save(folder/"preview.json",data)
        print(json.dumps({"status":"local_only","release":release,"role":role,"calls":data["development"]["calls"]}))
        return 0
    return deliver(root,folder,role,view,release,data,kwargs,status)


def deliver(root,folder,role,view,release,data,kwargs,status):
    # Stable signature excludes collection/sending time. No model or regular timer.
    state=folder/"delivery.json"
    before=audit.decode(state.read_bytes()) if state.exists() else {}
    audit.require(not before or (before["role"]==role and before["status"] in ("verified","unchanged","pending")),
                  "wrong delivery record")
    signature=audit.fingerprint(data)
    if before.get("data_hash")==signature and before.get("status") in ("verified","unchanged"):
        print(json.dumps(dict(status="cached",role=role,collector=release)))
        return 0
    client=progress.Client(audit.decode((root/"target.json").read_bytes()))
    if (before.get("status")=="pending" and before.get("data_hash")==signature
            and 0 <= int(time.time())-before["attempted"] < 900):
        print('{"status":"pending"}')
        return 1
    if before.get("status")=="pending":
        if before.get("document_hash"):
            before=progress.recover(client,role,before) or {}
            if before:
                native.save(state,before)
        elif "confirmed" in before:
            before=before["confirmed"] or {}
        else:
            raise ValueError("review old pending record without an intent")
        if before.get("data_hash")==signature:
            print(json.dumps(dict(status=before["status"],role=role,collector=release)))
            return 0
    prior=before.get("data_hash")
    record=dict(attempted=int(time.time()),role=role,data_hash=signature,status="pending",previous_hash=prior,
                confirmed=before or None)
    def checkpoint(**fields):
        record.update(fields)
        native.save(state,record)
        audit.require(not (root/"STOP").exists() and not (root/("STOP-"+role)).exists(),"stopped")
    native.save(state,record)
    audit.require(not (root/"STOP").exists() and not (root/("STOP-"+role)).exists(),"stopped")
    result=progress.publish(client,view,role,release,previous_hash=prior,previous_blob=before.get("blob"),
                            checkpoint=checkpoint,**kwargs)
    # Fixed-size latest receipt. Never nest a history of prior attempts.
    native.save(state,dict(role=role,data_hash=signature,previous_hash=prior,attempted=record["attempted"],
                           reads=client.reads,writes=client.writes,**result))
    print(json.dumps(dict(status=result["status"],program=status,role=role,collector=release)))
    return 0


if __name__=="__main__":
    try:
        root,action,role,notice,status=sys.argv[1:]
        sys.exit(execute(Path(root).resolve(strict=True),action,role,notice,status=="fallback"))
    except Exception:
        sys.exit("Observation skipped. Preserve the original delivery and any pause.")
