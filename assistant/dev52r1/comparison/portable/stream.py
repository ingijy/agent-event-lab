"""Finite synthetic session with the installed event handler and a wall-clock signal producer.
The sender has no access to answers. It never blocks to await provider results.
"""
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from threading import Lock,Event,Thread
from time import perf_counter_ns,sleep
import json,re,runpy
from eventlab.devices import MeterSession,MeterOwner,MeterSpec
from eventlab.mailboxes import Mailboxes
from eventlab.model import Reply

HERE=Path(__file__).resolve().parent
WHEEL_SHA="f32404c301e6cb88327cf2b32d524e3747e3f5406f1f51f8b12069c005303776"
GATE_SHA="5a965a405576775b61a0a8b9d033ce9e9da153cf9adec2462b89393fa481056f"
BUILDS=("direct","batch","simple","rule_first","focus","linger")
EXTERNAL={"mail","open","close","sample","process"}

def need(test,why):
    if not test: raise ValueError(str(why))
def stable(d):return json.dumps(d,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
def tag(d):return sha256(stable(d).encode()).hexdigest()

POLICY=runpy.run_path(str(HERE/"policies.py"))
VotedSession=POLICY["VotedSession"]
Ballot=POLICY["Ballot"]

def validate(scene):
    need(set(scene)=={"id","start","meter","steps"},"scene fields")
    need(re.fullmatch("[a-z][a-z0-9-]{0,40}",scene["id"]),"scene name")
    need(type(scene["start"])==int and 0<=scene["start"]<86400,"start second")
    spec=MeterSpec(**scene["meter"])
    rows=scene["steps"]
    need(0<len(rows)<=96,"bounded script")
    prior=-1
    for step in rows:
        at,kind,*arg=step
        need(kind in EXTERNAL|{"owner","once"} and type(at)==int and prior<=at<=20000,step[:2])
        need(len(arg)=={"owner":1,"once":1,"mail":4,"process":4,"open":0,"sample":4,"close":1}[kind],"arguments")
        if kind in ("mail","process","owner","once"):
            need(type(arg[-1])==str and arg[-1].isprintable() and 0<len(arg[-1])<=220,"synthetic text")
            if kind in ("mail","process"):
                need(type(arg[2])==(int if kind=="process" else bool),"transport")
        if kind=="sample":need(0<=arg[2]<=at,"future sample")
        prior=at
    return spec

def canon(scene,i):
    at,kind,*args=scene["steps"][i-1]
    item=dict(at=at,kind=kind)
    if kind in ("mail","process"):
        key,rev,control,text=args
        item.update(key=key,seq=rev,direct=control if kind=="mail" else control!=0,value=text)
        if kind=="process":item["exit"]=control
    elif kind in {"open","sample","close"}:
        spec=scene["meter"]
        item.update(name=spec["name"],field=spec["field"],unit=spec["unit"],low=spec["low"],ttl_ms=spec["ttl_ms"])
        if kind=="open":item["generation"]=sum(r[1]=="open"for r in scene["steps"][:i])
        elif kind=="close":item["generation"]=args[0]
        else:item.update(generation=args[0],seq=args[1],sample_ms=args[2],value=args[3])
    else:item["value"]=args[0]
    return item

class Stream(Mailboxes):
    def __init__(self,scene,mode,slots,upstream):
        self.scene=scene
        self.spec=validate(scene)
        self.plan=[canon(scene,i+1)for i in range(len(scene["steps"]))]
        self.rev={}
        self.ledger=[]
        self.raw=[]
        self.checks=[]
        self.sent=[]
        self.receipts=[]
        self.ports=[]
        self.turn=0
        self.issue=None
        self.abort=Event()
        # The verified host binds each completed run to its immutable short report.
        # The process port accepts only (key, revision, integer exit code).
        reports={}
        for row in self.plan:
            if row["kind"]=="process":
                ref=row["key"],row["seq"]
                record=row["exit"],row["value"]
                need(reports.setdefault(ref,record)==record,"conflicting process revision")
        def render(key,rev,code):
            expected,text=reports[key,rev]
            need(code==expected,"changed process exit")
            return text
        def allow(account):
            def current(key,rev,purpose):
                ok=self.rev.get((account,key))==rev
                uses=sorted(purpose) if isinstance(purpose,frozenset) else purpose
                self.checks.append([self.clock(),account,key,rev,uses,ok])
                return ok
            return current
        super().__init__({"mail":allow("mail")},explicit_recipients=True,
                         terminals={"process":(render,allow("process"))})
        self.owner=MeterOwner(self)
        kind=MeterSession if mode in ("focus","rule_first")else VotedSession
        opt=dict(upstream=upstream) if kind is VotedSession else {}
        self.session=kind(self,{"gauge":self.spec},method=mode,slots=slots,receiver=self.receive,
             track_mail=True,capture=True,allow_once=True,on_chat_limit="report",window=400,urgent_low=("gauge",),**opt)

    def us(self):
        return (perf_counter_ns()-self.origin)//1000
    def receive(self,note):
        self.receipts.append(dict(ack_us=self.us(),note=asdict(note)))
        return True

    def send(self,step):
        at,kind,*args=step
        if kind=="open":self.ports.append(self.session.open("gauge",timeout=0.1))
        elif kind in ("close","sample"):
            gen,*data=args
            need(type(gen)==int and 1<=gen<=len(self.ports),"unknown port")
            port=self.ports[gen-1]
            if kind=="close":port.close(timeout=0.1)
            else:port.post(*data,timeout=0.1)
        elif kind in ("owner","once"):
            self.turn+=1
            (self.owner.post_once if kind=="once"else self.owner.post)(self.turn,args[0],timeout=0.1)
        elif kind=="process":
            key,rev,code,_=args
            self.terminal("process").post(key,rev,code,timeout=0.1)
        else:
            key,rev,mark,body=args
            self.mailbox(kind).post(key,rev,body,direct=mark,timeout=0.1)

    def produce(self):
        try:
            for i,step in enumerate(self.scene["steps"],1):
                left=step[0]*1000-self.us()
                if left>0 and self.abort.wait(left/1_000_000):return
                if self.abort.is_set():return
                before=self.us()
                self.send(step)
                self.sent.append(dict(i=i,plan_ms=step[0],offered_us=before,accepted_us=self.us()))
        except Exception as exc:self.issue=exc
        finally:self.close()

    def pop_due(self,at):
        event=super().pop_due(at)
        if event is not None:
            i=len(self.raw)+1
            facts=self.plan[i-1]
            kind=facts["kind"]
            if kind in ("mail","process"):
                acct,key=self._origins[event.key]
                expected=("terminal","process") if kind=="process" else "mail"
                need((acct,key,event.seq,event.value,event.recipient)==
                   (expected,facts["key"],facts["seq"],facts["value"],facts["direct"]),"changed mail")
                need(event.alert_only==(kind=="process" and facts["direct"]),"changed alert scope")
                self.rev[kind,key]=max(self.rev.get((kind,key),0),event.seq)
            elif kind in ("open","close","sample"):
                need(event.operation==kind and event.generation==facts["generation"],"changed device")
                if kind=="sample":
                    need((event.seq,event.sample_ms,event.value)==tuple(facts[k]for k in ("seq","sample_ms","value")),"changed sample")
            else:
                need(event.source in ("chat","control"),"wrong owner route")
            self.raw.append(event)
            self.ledger.append(dict(i=i,kind=kind,facts=facts,event=asdict(event)))
        return event

    def run_trial(self,provider,max_calls):
        self.origin=perf_counter_ns()
        producer=Thread(target=self.produce,daemon=False)
        producer.start()
        try:
            result=self.session.run(provider,max_calls=max_calls)
        finally:
            self.abort.set()
            producer.join(timeout=2)
        if self.issue:raise self.issue
        need(not producer.is_alive() and len(self.ledger)==len(self.sent)==result["received"]==len(self.plan),"input gap")
        need(result["visible"]==len(self.receipts),"receiver gap")
        need(self.session.events==[r["event"]for r in self.ledger],"admitted rows")
        return result


class Controlled:
    """Use only request text, never the case ID or action targets. No usage is generated."""
    real=False
    def __init__(self,hold_ms=260,policy="select"):
        self.hold_ms=hold_ms
        self.policy=policy
    def __call__(self,job):
        messages=job.messages()
        if self.hold_ms:sleep(self.hold_ms/1000)
        if job.kind=="chat":
            values=[int(x)for x in re.findall("[0-9]+",job.events[0].value)]
            return Reply(str(values[0]*values[1])if len(values)==2 else "无法计算",finish_reason="stop")
        need(isinstance(job,Ballot),"unknown provider job")
        if self.policy=="invalid":return Reply('{"1":"是","1":"否"}',finish_reason="stop")
        def choose(r):
            if self.policy in ("all","none"):return self.policy=="all"
            if r["kind"]=="sample":return r["value"]<=r["low"]
            if r["kind"]=="process":return r["exit"]!=0
            if r["kind"]=="mail":
                if not r["direct"]:return r["seq"]>1
                return not any(q in r["value"] for q in ("无需处理","只供参考","不必跟进"))
            return False
        answers={k:("是" if choose(v) else "否")for k,v in json.loads(messages[1]["content"]).items()}
        return Reply(stable(answers),finish_reason="stop")
class Meter:
    def __init__(self,box,provider):
        self.box=box
        self.provider=provider
        self.lock=Lock()
        self.rows=[]
        self.peak=self.active=0

    def __call__(self,job):
        prompt=job.messages()
        need(job.kind=="chat" or type(job) is Ballot,"unsupported request type")
        item=dict(ready_ms=job.ready,kind=job.kind,messages=prompt)
        if job.kind=="chat":
            item.update(owner=job.events[0].seq)
        else:
            item.update(rows=[h["i"]for h in job.history],schema=job.response_schema())
        with self.lock:
            self.active+=1
            self.peak=max(self.active,self.peak)
            item.update(number=len(self.rows)+1,start_us=self.box.us())
            self.rows.append(item)
        try:
            reply=self.provider(job)
            item.update(text=reply.text,finish=reply.finish_reason,first_ms=reply.first_ms,
                        usage=list(reply.usage) if reply.usage is not None else None)
            return reply
        except Exception as exc:
            usage=getattr(exc,"usage",None)
            item.update(error=type(exc).__name__,usage=list(usage)if usage is not None else None)
            raise
        finally:
            with self.lock:
                item.update(end_us=self.box.us())
                self.active-=1

def entrance(scene):
    data=(HERE/"gates.json").read_bytes()
    need(sha256(data).hexdigest()=="bc57289cc0112e6ecdb99626defe569f95fd92bc5144a664854456bf1ae9188e","pinned entrance records")
    row=json.loads(data).get(tag(scene))
    need(row and row["commit"]=="baa163388559024af299922798d278209efe9f49"
         and row["input"]==tag(scene)
         and row["proof"]=="851d0eb07a92849316e74528f3ff3a4cb1444c92b43e17d4e09132c1c4213352"
         and set(row["gate"])=={str(i)for i,s in enumerate(scene["steps"],1)if s[1]in EXTERNAL},
         "Linger fixed input, coverage and binary proof")
    return row

def trial(scene,mode,slots,provider,upstream=None,max_calls=96):
    need(mode in BUILDS and type(slots)==int and slots in (1,2),"bad arm")
    if mode=="linger":
        need(upstream==entrance(scene),"Linger input binding")
        gate=upstream["gate"]
    else:gate=None
    stream=Stream(scene,mode,slots,gate)
    measured=Meter(stream,provider)
    session=stream.session
    log=dict(scene=scene["id"],input=tag(scene),method=mode,slots=slots,wheel=WHEEL_SHA,live=provider.real,
        external=[i for i,r in enumerate(scene["steps"],1)if r[1]in EXTERNAL])
    try:
        result=stream.run_trial(measured,max_calls)
        need(len(measured.rows)==len(session.out["calls"])==result["calls"] and not measured.active,"request gap")
        need(measured.peak<=slots,"capacity")
        if mode in ("direct","batch","linger"):
            selected=[i for i in log["external"] if gate is None or gate[str(i)]["immediate"]]
            groups=[r["rows"] for r in measured.rows if r["kind"]=="event"]
            need(sorted(j for g in groups for j in g)==selected,"provider coverage")
            need(all(len(g)<=(12 if mode=="batch" else 1) for g in groups),"batch limit")
        if isinstance(session,VotedSession):
            need(not session.prepared and not session.group and sorted(r["i"]for r in session.verdicts)==log["external"],
                 "missing verdict")
        log.update(summary=result)
    except Exception as exc:
        log.update(failure=type(exc).__name__,detail=str(exc)[:200])
    log.update(stop_us=stream.us(),input_clock=stream.sent,ledger=stream.ledger,checks=stream.checks,
      peak=measured.peak,requests=measured.rows,receiver=stream.receipts,provider_calls=session.out["calls"],
      votes=getattr(session,"verdicts",[]),ingress=stream.status())
    return log
