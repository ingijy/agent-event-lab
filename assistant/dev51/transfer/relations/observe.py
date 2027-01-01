"""Deterministic real consumer / in-memory receiver. No provider contacts in replay."""
from pathlib import Path
from hashlib import sha256
import runpy

HERE=Path(__file__).resolve().parent
def load(name):
    return runpy.run_path(str(HERE/name))

def stream(d,via,t,stages):
    rows=[]
    for i in range(3):
        k=str(i)
        rev=0
        for j,stage in enumerate(stages):
            t+=50
            begin=len(d.writes)
            if stage=="expiry":
                d.hub.now=t
                d.hub.advance()
                d.drain(t)
                d.drain(t+15)
                result=["timer",""]
            else:
                rev+=1
                missing=stage=="uncertain"
                data=dict(rev=rev,a=None if missing else i,b=None if missing else 1,
                          step=dict(closed="done",cancelled="gone",uncertain="gap",
                                    resolved="done").get(stage,"open"),
                          staff=["v"] if stage=="reassigned" else ["u"],
                          until=t+50 if stage=="expiring" else t if stage=="timed_out" else None)
                result=d.update(t,k,data,stage=="no_push",via)
            rows.append(dict(at=t,key=k,stage=stage,receipt=result,writes=d.writes[begin:]))
    return t,rows

def eventrun(d,grade,via,t,ctx,want,observed,manual):
    # Ordinary work notifications are independent from a monitoring alert.
    begin=len(d.writes)
    d.say(t+25,"暂停事项提醒")
    pause=d.writes[begin:]
    t,rows=stream(d,via,t+25,grade["STEPS"])
    begin=len(d.writes)
    d.say(t+25,"恢复全部事项提醒")
    resume=d.writes[begin:]
    other=(len(pause)==len(resume)==1 and pause[0]["kind"]==resume[0]["kind"]=="notice"
           and pause[0]["label"]==resume[0]["label"]=="事项设置"
           and "已暂停" in pause[0]["text"] and "开启" in resume[0]["text"])
    report=grade["score_stream"](rows,want)
    # A separate owner action after the trial. Host-fixed comparison has no such keyboard rule.
    off=None
    if not manual:
        begin=len(d.writes)
        d.say(t+60,"停用对照 site")
        answer=d.writes[begin:]
        begin=len(d.writes)
        for i in range(3):
            data=dict(rev=1,a=i,b=1,staff=["u"],step="open",until=None)
            d.update(t+100+40*i,"stop"+str(i),data,False,via)
        writes=d.writes[begin:]
        off=dict(ack=answer,writes=writes,
                 ok=(not writes and len(answer)==1 and answer[0]["kind"]=="control"
                     and "已停用" in answer[0]["text"]))
    return dict(steps=rows,pause=pause,resume=resume,other=other,off=off,score=report)

def replay(ctx,text,capture,variant,person,via,want):
    api=load("client.py")
    grade=load("judge.py")
    manual=variant in ("manual","known")
    route=variant if manual else "local" if variant=="local" else "suggest"
    d=api["Desk"](*ctx,route,fixed=want if manual else None)
    if manual:
        if want is None: raise ValueError("no target for developer")
        t,first,visible,command,reply,readback,observed=10,[],True,None,[],[],want
    else:
        if capture["request"]!="对照 site "+text:
            raise ValueError("request")
        t=d.show(1,capture["request"],capture)
        first=list(d.writes)
        visible=(grade["without_times"](first)==grade["without_times"](capture["writes"]))
        command=grade["qualify"](ctx,want,capture,first,person)
        if command:
            d.say(t+20,command)
        reply=d.writes[len(first):]
        begin=len(d.writes)
        d.say(t+50,"查看对照 site")
        readback=d.writes[begin:]
        observed=grade["enabled"](ctx,readback)
        if not visible: command=None
    expected=(observed==want)
    if not manual:
        proper=(len(readback)==1 and readback[0]["kind"]=="answer" and readback[0]["label"]=="当前对照")
        expected=expected and proper and (grade["enabled"](ctx,reply or first)==want if want is not None
                                        else "未启用" in readback[0]["text"] and not reply)
    result=eventrun(d,grade,via,t+75,ctx,want,observed,manual)
    after=len(d.app.out["calls"])
    before=0 if manual else len(capture["calls"])
    ok=bool(expected and visible and result["score"]["aligned"] and after==before and result["other"]
            and (manual or result["off"]["ok"]))
    return dict(initial=first,visible=visible,command=command,reply=reply,readback=readback,
                selected=observed,correct=expected,extra_calls=after-before,ok=ok,**result)
