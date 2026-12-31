"""A small typed host example. No model, file, or network dependency.

The source supplies only two counts and business status. choose a model only
at configuration time. run() is the installed consumer. The separate replay
driver below advances logical time for reproducible receiver checks.
"""
from dataclasses import asdict
from pathlib import Path
from time import perf_counter_ns
import json
import runpy

from eventlab.hub import EventHub, Feed
from eventlab.integrated import IntegratedSession
from eventlab.model import Reply


def note(m):
    return dict(at=m.at, kind=m.kind, label=m.label, text=m.text,
                source=list(m.origin) if getattr(m,"origin",None) else None,
                answer=getattr(m,"answer_to",None), choices=list(getattr(m,"choices",())),
                reference=getattr(m,"reference",None), references=list(getattr(m,"references",())))


def payload(job):
    return dict(kind=job.kind, messages=job.messages(), schema=job.response_schema())


class Clock(EventHub):
    now=0
    def clock(self):
        return self.now


class Desk:
    def __init__(self, title, fields, unit, route, *, real=False, fixed=None):
        self.rows, self.writes, self.calls = {}, [], []
        self.grants={"read","push","invalidate","status"}
        self.elapsed=[]
        self.start=perf_counter_ns()
        self.seq=0
        def permit(person,key,rev,purpose):
            return (person=="u" and self.rows[key]["rev"]==rev and purpose in self.grants)
        def receive(m):
            self.elapsed.append((perf_counter_ns()-self.start)//1000)
            self.writes.append(note(m))
            return True

        watches={}
        if route in ("manual","known"):
            script=Path(__file__).with_name("manual.py" if route=="manual" else "manual_known.py")
            feed,watches["site"]=runpy.run_path(str(script))["build"](self.rows,permit,fixed)
        elif route=="previous":
            # No host transformation. Only use the previous release to assess setup.
            feed=Feed(self.rows.get,permit)
        else:
            from eventlab.conditions import Columns
            pair=Columns(title,*fields,unit)
            feed=Feed(self.rows.get,permit,compare=pair,
                      columns=dict(version="rev",participants="staff",first="a",second="b",
                                   state="step",until="until"),
                      states=dict(open="open",done="done",gone="cancelled",gap="unverified"))
        self.hub=(EventHub if real else Clock)("u",{"site":feed},watches=watches)
        self.app=IntegratedSession(self.hub,work="suggest" if route=="suggest" else "local",
                                   window=10,slots=1,receiver=receive,on_chat_limit="report")

    def drain(self, t):
        if t<self.hub.now:
            raise ValueError("out of order")
        self.hub.now=t
        while (event:=self.hub.pop_due(t)) is not None:
            self.app.arrive(event)
        self.app.flush(t)

    def say(self,t,command):
        self.hub.now=t
        self.seq+=1
        self.app.owner.submit(self.seq,command)
        self.drain(t)

    def update(self, t, key, row, blocked, via):
        self.hub.now=t
        if blocked:
            self.grants.discard("push")
        else:
            self.grants.add("push")
        self.rows[key]=row
        port=self.hub.port("site")
        item,=port.notify(key) if via=="notify" else port.refresh([key])
        self.drain(t)
        self.drain(t+15)
        return [item.status,item.issue]

    def show(self,t,req,capture):
        self.say(t,req)
        job=self.app.take(t) if capture["calls"] else None
        delay=(capture["first_us"]+999)//1000 if capture["first_us"] is not None else 0
        if capture["calls"]:
            c,=capture["calls"]
            if not job or payload(job)!=c["request"]:
                raise ValueError("request changed")
            self.hub.now=t+delay
            self.app.finish(job,t,t+delay,Reply(**c["answer"]))
        self.drain(t+delay)
        return t+delay


def first(title,fields,unit,text,route,model=None):
    """The input deliberately does not include any target or future event."""
    d=Desk(title,fields,unit,route,real=True)
    def send(job):
        c=dict(request=payload(job))
        d.calls.append(c)
        reply=model(job)
        c["answer"]=asdict(reply)
        return reply
    d.start=perf_counter_ns()
    request="对照 site "+text
    d.app.owner.submit(1,request)
    d.hub.close()
    done=d.app.run(send if model is not None else None,max_calls=int(model is not None))
    return dict(request=request,first_us=d.elapsed[0] if d.elapsed else None,
                elapsed_us=(perf_counter_ns()-d.start)//1000,writes=d.writes,calls=d.calls,
                consumed=done["calls"],unanswered=done["unanswered"],usage=d.app.usage())


def demo():
    """The shortest direct example, plus a change of owner. All inputs are synthetic."""
    desk=Desk("图书借阅",["馆藏本数","预约人数"],"本","local")
    desk.say(1,"对照 site 馆藏本数小于预约人数时提醒我")
    for rev,(stock,demand,who) in enumerate([(3,5,"u"),(4,6,"u"),(4,6,"v")],1):
        row=dict(rev=rev,a=stock,b=demand,staff=[who],step="open",until=None)
        desk.update(30*rev,"daily",row,False,"notify")
    for item in desk.writes:
        print(item["at"],item["label"],item["text"])


if __name__=="__main__":
    demo()
