"""Known controls for the receiver-level grader. No new stories or answer files."""
from pathlib import Path
import runpy

def run_control():
 import copy
 box=runpy.run_path(str(Path(__file__).resolve().parent/"observe.py"))
 judge=runpy.run_path(str(Path(__file__).resolve().parent/"judge.py"))["check"]
 j=dict(type="job",id="U78",scope="north",role="B",version=1,open=True,text="核对发票")
 duty=dict(type="roster",holder="me",version=1,role="B",scope="north")
 steps=[j,duty,dict(duty,version=2,holder='other'),duty,dict(duty,version=3),dict(j,version=2,text="清点印章"),dict(j,version=3,open=False)]
 def want(show=(),retire=()):return dict(show=list(show),retire=list(retire))
 doc=[want(),want(["U78"]),want([],["U78"]),want(),want(["U78"]),want(["U78"]),want([],["U78"])]
 one=dict(op="set",source="b",key="job",to="me",text="核对预约时段",invalidate=True)
 two=dict(one,source="a",text="打印听课证")
 off=lambda row:dict(row,to="other",text="临时改派")
 hold,go=dict(op="pause"),dict(op="resume")
 plan=[one,two,hold,off(one),off(two),one,go,two,dict(one,text="交回资料袋"),hold,dict(one,to="closed",text=""),dict(two,to="closed",text=""),go]
 a,b="a.job","b.job"
 spec=[want([b]),want([a]),want(),want(),want(),want(),want([],[a]),want([a]),want([b]),want(),want(),want(),want([],[a,b])]
 results={}
 for kind in ["board","manual","table","assignment","projected","simple"]:
  data,expected=(steps,doc)if kind in ("board","manual","table")else(plan,spec)
  raw=(box["table"](data,kind+".py") if kind in ("table","simple") else box["sdk"](data,kind))
  verdict=judge(data,expected,raw["receipts"],box["TICK"])
  results[kind]=verdict
  if not verdict["counts"]["complete"]: raise AssertionError((kind,verdict["failures"]))
  if kind in ("assignment","projected"):
   assert verdict["counts"]["pushes"]==6
   for fault in ("suppress","duplicate","lost","wrong","control","body","label"):
    seen=copy.deepcopy(raw["receipts"])
    if fault=="duplicate":seen.insert(0,seen[0])
    if fault=="suppress":seen.pop(0)
    if fault=="wrong":next(v for v in seen if v.get('previous'))["previous"]="R88"
    if fault=="lost":next(v for v in seen if v.get("references"))["references"]=["R404"]
    if fault=="control":next(v for v in seen if v.get("input_seq"))["input_seq"]=9
    if fault=="body":next(v for v in seen if v.get("references"))["text"]+=" 交回资料袋"
    if fault=="label":next(v for v in seen if v.get("references"))["text"]+=" R999"
    decision=judge(data,expected,seen,box["TICK"])
    assert not decision["counts"]["complete"],fault
 return results
if __name__=="__main__":
 if not __debug__:raise RuntimeError("Run without -O")
 print({k:v["counts"]["complete"] for k,v in run_control().items()})
