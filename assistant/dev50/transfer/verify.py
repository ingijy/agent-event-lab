"""Recheck visible results from the installed SDK in a separate process.

Hardware model calls remain offline. All quoted words and rows are synthetic.
"""
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
import json, runpy, subprocess, sys

HERE=Path(__file__).resolve().parent
KIT=HERE.parent
WHEEL="75adfcde6ccfdd4f7315ea5b270a208425225e1552a40ba594d3d1975991211d"

def need(value,label):
    if not value: raise ValueError(label)

def digest(p):
    need(p.resolve()==p and p.is_file(),"path")
    return sha256(p.read_bytes()).hexdigest()

def read(n):
    return json.loads((HERE/n).read_bytes())

def run(name,args=(),body=""):
    r=subprocess.run([sys.executable,"-I","-B","-X","utf8",str(HERE/name),*args],
                     cwd=HERE,input=body.encode(),capture_output=True,timeout=150)
    need(not r.returncode and not r.stderr,(name,r.returncode,r.stderr.decode("utf8","replace")[-360:]))
    return r.stdout.decode("utf8").replace("\r\n","\n")

def check_rights():
    cases=[]
    for v in (49,50):
        book=read(f"access/dev{v}.json")
        row=read(f"access/dev{v}-evidence.json")
        need(row["raw"]==digest(HERE/f"access/dev{v}.json") and row["rc"]==0 and
             row["code"]==digest(HERE/"access/newcomer.py") and
             row["wheel"]==("317e038e1ce4c10d4f9c56a136508b8ae4b6f71a7cbc8fb1db6ecc72190dc604" if v==49 else WHEEL),"version")
        need(book["sdk"]==f"0.4.0.dev{v}" and len(book["cases"])==book["total"]==16,"count")
        for case in book["cases"]:
            need(case["checks"]["private"] and case["checks"]["two_originals"] and
                 not case["errors"] and case["summary"]["calls"]==0,"unexpected authority")
            if case["ok"]:
                need(all(case["checks"].values()) and sorted(case["expected_refs"])==sorted(case["correction_refs"]),
                     "incomplete or wrong recipient")
        passed=sum(c["ok"] for c in book["cases"])
        need(passed==book["passed"],"passed")
        cases.append(passed)
    need(cases==[4,16],"historical control and repair")
    need(json.loads(run("access/newcomer.py"))==book,"changed receipt or readback")
    print("权利恢复与改派，旧版 4/16，本版 16/16。两条入口各 8 场。")

def check_device():
    p=HERE/"controls"
    a=runpy.run_path(str(p/"devices.py"))
    file=p/"samples.json"
    for k,d in a["PINS"].items():need(digest(p/k)==d,"driver")
    for v in (49,50):
        d=p/f"dev{v}"
        book=read(d/"manifest.json")
        need(book["version"]==f"0.4.0.dev{v}" and book["inputs"]["samples.json"]==digest(file)
             and book["wheel"]==("317e038e1ce4c10d4f9c56a136508b8ae4b6f71a7cbc8fb1db6ecc72190dc604" if v==49 else WHEEL),"device edition")
        for name,choose in (("original",False),("selected",True)):
            data=read(d/(name+".json"))
            need(digest(d/(name+".json"))==book["files"][name+".json"] and
                 data["sdk_version"]==book["version"],"capture")
            points=a["grade"](file,data,choose)
            need(points==read(d/(name+".score.json")),"device score")
            if v==50:
                need(data==a["capture"](file,choose),"device replay")
            print(f"皂液机 dev{v} · {name} · 办成 {points['actions_done'][0]}/12，补 {points['extra']} 句，"
                  f"应停仍响 {points['warnings'].get('while_off',0)} 次。")

def check_terminal():
    p=read("desk.json")
    need(p["wheel"]==WHEEL and p["script"]==digest(HERE/"relations/try_counts.py"),"keyboard")
    for k,d in p["runs"].items():
        result=run("relations/try_counts.py",d["args"],d["stdin"])
        need(result==d["text"] and not d["code"] and not d["stderr"],k)
        need(result.count("【提醒】")==result.count("【更正】")>0 and
             "已停用" in result and "【提醒】" not in result.split("已停用")[-1],"order")
    host=read("choir/first.json")
    proof=read("choir/start.json")
    need(proof["version"]==WHEEL and proof["digest"]==digest(HERE/"choir/first.json")
         and proof["code"]==digest(HERE/"choir/client.py"),"choir")
    need(not host["errors"] and len(host["writes"])==9 and [q["count"] for q in host["steps"]]==
         [1,1,0,1,1,1,1,0,1,0,1,1],"first")
    print("已按四组标准输入重演本人操作。合唱团的实时首次接入只复核原件。")

def main():
    need(__debug__ and sys.flags.isolated and sys.dont_write_bytecode,"Use -I -B -X utf8")
    need(version("agent-event-lab")=="0.4.0.dev50","installed SDK")
    runpy.run_path(str(KIT/"验安装.py"))["verify_install"]()
    check_rights()
    check_device()
    check_terminal()
    s=run("relations/replay.py")
    need("Recorded answers replayed" in s,"fact delivery")
    print(s.strip())
    print("换业务实收复核完成。首答已固定，复演不调用模型。")

if __name__=="__main__":
    main()
