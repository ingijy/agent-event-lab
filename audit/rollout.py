"""Read-only owner check of approved private stage exports. No remote access or session reads."""
from pathlib import Path
import argparse
import json
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit
import progress as p


def check(doc,role,target,ready=None,since=None,*,bootstrap=None,manifest=None,routine=None,core=None):
    d=doc["data"]
    c=d["coverage"]
    m=d["management"]
    valid=(not any(c[k] for k in ("missing","detached","partial","bad_usage","unparsed",
                                  "counter_gaps","unconfirmed_parent"))
           and c["thread_match"]==c["with_usage"] and c["with_usage"]+c["no_detail"]==c["indexed"])
    audit.require(valid and p.iso(d["as_of"]) and p.iso(d["from"])<=p.iso(d["as_of"]),"coverage")
    out=p.rollout(d,role,target,ready=ready,since=since)
    out.update(as_of=p.iso(d["as_of"]),observed=p.version(d["collector"]),
               discovery=p.option(m["observer_release"],p.CHECKS))
    # A running predecessor may have seen a candidate. Do not promote discovery to selection.
    row=m.get("maintenance")
    if row and (not since or p.iso(d["as_of"])>=p.iso(since)):
        row=p.validated_maintenance(row,d["collector"])
        out["capacity"]="full" if row["full"] else "available"
        out["archive_enabled"]=row["archive"]
        if bootstrap:
            out["bootstrap"]="matched" if bootstrap==row["bootstrap"] else "different"
        if row["candidate"]==target:
            out["candidate"]=row["state"]
        if manifest:
            out["running_manifest"]="matched" if manifest==row["manifest"] else "different"
    # Execution, evidence of showing a reference and the rule on a ticket are distinct.
    if out["program"]=="matched":
        pin=p.version(ready) or p.version((m.get("coordination_review") or {}).get("ready"))
        if pin and (m.get("tickets") or {}).get("last_pin")==pin:
            out["last_ticket"]="pin_matches"
        if out["cycle"]!="unknown" and any(
                row.get("collector")==target and p.iso(m["role_check_at"])<=p.iso(row["at"])<=out["as_of"]
                for row in m.get("reference_output",[])):
            out["reference"]="displayed"
        checked=p.iso(m.get("role_check_at"))
        if out["cycle"]!="unknown":
            item=m.get("routine") or {}
            if (routine and p.version(routine)==item.get("revision") and checked==p.iso(item.get("shown"))
                    and item.get("mode") in p.policy.FOCUS):
                out["shown_focus"]=item["mode"]
            w=m.get("behavior")
            if w and checked==p.iso(w["start"]) and checked<p.iso(w["through"])<=out["as_of"]:
                out["after_check"]=p.observed_work(dict(behavior=w),checked)
        hook=m.get("restore_output")
        if core and hook and p.restore_output(hook,role)["core"]==core:
            at=p.native.stamp(hook["at"]*1000)
            if max(p.iso(d["from"]),p.iso(since) or p.iso(d["from"]))<=at<=out["as_of"]:
                out["restore_emitted_at"]=at
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target",help="full program revision under review")
    parser.add_argument("--ready",help="full preference revision to compare")
    parser.add_argument("--since",help="earliest accepted check time with UTC offset")
    for name in ("bootstrap","manifest","core","routine"):
        parser.add_argument("--"+name,help="expected digest, or full coordination revision for routine")
    for role in ("engine","review"):
        parser.add_argument("--"+role,type=Path,help="explicitly authorized role.metrics.json")
    args=parser.parse_args()
    if not (args.engine or args.review):
        parser.error("select an approved export")
    results={}
    for role,path in (("engine",args.engine),("review",args.review)):
        if path is None:
            continue
        try:
            audit.require(path.name==role+".metrics.json" and not path.is_symlink() and path.is_file(),"scope")
            with path.open("rb") as stream:
                raw=stream.read(p.MAX_BYTES+1)
            audit.require(len(raw)<=p.MAX_BYTES,"size")
            results[role]=check(audit.decode(raw),role,args.target,args.ready,args.since,bootstrap=args.bootstrap,
                                manifest=args.manifest,core=args.core,routine=args.routine)
        except (OSError,TypeError,KeyError,IndexError,ValueError,AttributeError,RecursionError,OverflowError):
            results[role]={"program":"unverifiable"}
    print(json.dumps(results,indent=2,sort_keys=True))
    return int(any(r["program"]=="unverifiable" for r in results.values()))


if __name__=="__main__":
    sys.exit(main())
