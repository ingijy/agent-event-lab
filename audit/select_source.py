"""Optional local exporter for the original delivery process. No network or workspace discovery."""
from pathlib import Path
import argparse
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit
import boundary as b
import native


def choose(folder,role,names,*,release=None):
    """Only filenames deliberately selected by this role in its trusted selected/ area."""
    audit.require(role in native.LANES and folder.name==role and folder.resolve(strict=True)==folder,"folder")
    destination=folder/"selection.json"
    if not names:
        audit.require(release is None,"empty release")
        return native.save(destination,dict(schema=1,role=role,keep=False))
    audit.require(not (folder/"../STOP").exists() and not (folder.parent/("STOP-"+role)).exists(),"stopped")
    cfg=audit.decode(b.small(folder/"local.json"))
    audit.require(cfg["role"]==role and set(cfg["scope"]["roots"])=={role} and cfg.get("source_archive"),"role")
    audit.require(type(names) is list and len(names)<=2000 and len(set(names))==len(names),"inventory")
    files={}
    remaining=24*1024*1024
    for name in names:
        p=folder/"selected"/b.selection_name(name)
        audit.require(p.is_file() and p.resolve(strict=True)==p and p.stat().st_nlink==1
                      and p.stat().st_size<=remaining,"plain selected file")
        with p.open("rb") as f:
            raw=f.read(remaining+1)
        remaining-=len(raw)
        audit.require(remaining>=0,"size")
        b.inspect_selected(name,raw)
        files[name]=b.digest(raw)
    doc=dict(schema=1,role=role,keep=True,files=files)
    if release is not None:
        audit.require(role=="engine" and cfg.get("publish_results") is True and release["approved"] is True
                and set(release)=={"approved","archive","version","files"} and release["files"]
                and all(files[k]==v for k,v in release["files"].items()),"unapproved release")
        doc["release"]=release
    audit.require(len(audit.canonical(doc).encode())<512*1024,"inventory size")
    return native.save(destination,doc)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--role",choices=native.LANES,required=True)
    p.add_argument("--approved-release",action="store_true")
    select=p.add_mutually_exclusive_group(required=True)
    select.add_argument("--keep",nargs="+")
    select.add_argument("--skip",action="store_true")
    args=p.parse_args()
    folder=args.root.resolve(strict=True)/args.role
    try:
        release=audit.decode(b.small(folder/"approved-release.json",512*1024)) if args.approved_release else None
        choose(folder,args.role,args.keep,release=release)
        print("selected locally" if args.keep else "skipped")
    except Exception:
        sys.exit("Selection not changed. Check local scope and existing selection.")
