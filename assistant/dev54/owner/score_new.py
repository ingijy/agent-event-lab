"""Evidence scorer, deliberately separate from the live SDK.
The open-ended replies must still be read by a person; full notes are retained.
"""
import json
from hashlib import sha256

ACTIONS=("+?-?",)*6 + ("!+?-", "+!-?")


def score(payload, raw):
    assert sha256(raw).hexdigest()==payload["input"]
    plans = json.loads(raw)
    def grade(t, case, operations):
        assert t["id"]==case["id"]
        steps=[]
        for i,(row,expected,op) in enumerate(zip(t["rows"],case["turns"],operations,strict=True),1):
            assert row["say"]==expected["say"] and row["body"]==expected["body"]
            assert row["after"]==row["at_end"]
            target=[["feed",case["term"]]] if expected["expect"]=="on" else []
            correct=row["after"]==target
            state_changed=row["before"]!=row["after"]
            wrong_change=state_changed and (not correct or op not in ("+","-"))
            pushes=[x["data"]["text"] for x in row["received"] if x["data"]["kind"]=="push"]
            right=[text for text in pushes if expected["body"] in text and case["name"] in text]
            delivery=(len(right)==len(pushes)==int(expected["want"]))
            notes=[x["data"] for x in row["received"] if x["data"]["kind"]!="chat"
                   and x["origin"] and x["origin"][0]=="manual"]
            note=notes[-1] if notes else {}
            reply=note.get("text","")
            # Confirm observable effects, even if the wording differs. A
            # clarification can contain a factual answer about the current set.
            truth="、".join("「"+x[1]+"」" for x in row["after"]) or "无"
            reveals=(case["name"]+" 当前关注为"+truth+"。" in reply or
                     note.get("active")==row["after"] and note.get("label")=="关注设置")
            if op in ("+","-"):
                answered=correct and state_changed and note.get("active")==target
                if not state_changed and correct and "未变" in reply and reveals:
                    answered=True
            elif op=="?":
                answered=reveals and not state_changed
            else:
                # Only a human review of the two options as actually displayed
                # can establish an open response. Record the automatic lower bound.
                answered=False
            steps.append(dict(case=case["id"],turn=i,op=op,yes=bool(row["extra"]),
                 state=correct,delivery=delivery,wanted=expected["want"],shown=len(pushes),miss=bool(expected["want"]and not right),
                 extra=len(pushes)-int(bool(expected["want"] and right)),repeat=max(0,len(right)-1),
                 misplaced=len(pushes)-len(right),answer=bool(answered),wrong_change=wrong_change,
                 ok=bool(answered and correct and delivery and not wrong_change)))
        return steps

    out={}
    for route in ["notify","refresh"]:
        cases=[t for t in payload["traces"] if t["path"]==route]
        individual=[grade(t,plan,op) for t,plan,op in zip(cases,plans,ACTIONS,strict=True)]
        rows=sum(individual,[])
        metrics={k:sum(row[k] for row in rows)for k in ("state","delivery","answer","ok","yes","wanted","shown","miss","extra","misplaced","repeat","wrong_change")}
        metrics.update(full=sum(all(x["ok"] for x in steps)for steps in individual),
            by_action={op:[sum(x["answer"] for x in rows if x["op"]==op), sum(x["op"]==op for x in rows)] for op in "+-?!"})
        out[route]=dict(summary=metrics,rows=rows)
    assert len(payload["traces"])==16
    out["equivalent"]=all(dict(a,path=b["path"])==b for a,b in zip(payload["traces"][:8],payload["traces"][8:]))
    return out
