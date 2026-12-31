"""dev50 四路本机比较。省略 --dest 只查计划，封存原答不继承费用或速度。"""
import argparse
from collections import defaultdict, deque
from contextlib import redirect_stdout
from dataclasses import asdict
from hashlib import sha256
import importlib.metadata as md
import json
from pathlib import Path
import re
import sys
import threading
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import recount as audit
from eventlab.session import Session, check_script
from eventlab.model import LocalModel, Reply
from eventlab.runtime import dispatch, ReplayInput
from eventlab.sources import load_replay
from compare_raw import RawConsole

PINS={1:"4f764c3dcaef3cc087bead72d26ab9855f7011dc33dbdce57836e125992e7357",
      2:"870322bb1207590650c7491c3fdaab71caff9a139efe3823158ba614a448bfe4"}
require=audit.require
VERSION="0.4.0.dev50"
FORMAT="dev50-terminal-1"
PRODUCT=("rule_first","focus")
LABELS={v:k for k,v in audit.KINDS.items()}
LABELS["只读答复"]="answer"
PAUSE_INPUT="先别给我发任何提醒了"
PAUSE_ECHO="规则已生效 · 暂停所有提醒"


def dump(f, obj):
    b=(json.dumps(obj, ensure_ascii=False, separators=(",",":"), allow_nan=False)+"\n").encode()
    require(f.write(b) == len(b), "short write")
    f.flush()


def save(path, obj):
    with path.open("xb") as f:
        dump(f, obj)


class Terminal:
    """Actual Console writes, byte-for-byte; timestamp only AFTER the file flush."""
    def __init__(self, origin, f, accept, out):
        self.origin, self.f, self.accept, self.out = origin, f, accept, out
        self.pending = ""

    def write(self, text):
        self.pending += text
        return len(text)

    def flush(self):
        if not self.pending:
            return
        line, self.pending = self.pending, ""
        b = line.encode()
        require(self.f.write(b) == len(b), "short terminal write")
        self.f.flush()
        end = time.perf_counter_ns() - self.origin
        match = re.fullmatch(r" *(\d+) ms  (\S+)  (.*)\n", line)
        require(match is not None, "unknown terminal output")
        at, label, text = match.groups()
        require(label in LABELS, f"超出本比较的终端标签 {label!r}，不丢弃行继续比较")
        self.out.append(dict(kind=LABELS[label], label=label, at_ms=int(at), prefix=len(self.accept), done_ns=end,
                             done_ms=end/1_000_000, text=text))


def _dev7_controls(stream, lines):
    """Copy one exact, confirmed control echo for the old validators. Never edit the input."""
    rows, changes = [], []
    for n, line in enumerate(lines, 1):
        p = line["prefix"]
        if line["kind"] == "control":
            require(type(p) is int and 0 < p <= len(stream) and stream[p-1]["source"] == "control",
                    f"第 {n} 行偏好回执与输入错位")
            if stream[p-1]["value"] == PAUSE_INPUT:
                require(line.get("label") == "偏好" and line["text"] == PAUSE_ECHO,
                        f"第 {n} 行应为全局暂停的生效回执")
                old = "规则已生效 · " + PAUSE_INPUT
                header = f"{line['at_ms']:6} ms  偏好  "
                changes.append(dict(line=n, input_line=p, event=stream[p-1].copy(),
                                    actual=header+line["text"]+"\n", witness=header+old+"\n"))
                line = dict(line, text=old)
        rows.append(line)
    return rows, changes


def score_received(scene, stream, goals, data, visible):
    """Use the same strict copy for chronology.check, which requires a verbatim echo."""
    require(visible == [r for r in data["terminal"] if r["kind"] not in ("question", "calendar")],
            "评分收件与终端不一致")
    rows, _ = _dev7_controls(stream, data["terminal"])
    receipts = [r for r in rows if r["kind"] not in ("question", "calendar")]
    return audit.score(scene, stream, goals, data, receipts)


def verify_terminal(method, stream, data, raw):
    """Validate actual bytes, then producer output, then a separate view for dev7 witness."""
    require(data.get("format")==FORMAT and data.get("version")==VERSION
            and method in audit.METHODS and data["runtime"]["method"]==method, "非本版或方法不符")
    lines=data["terminal"]
    answers=[i for i,r in enumerate(lines) if r["kind"]=="answer"]
    questions=[i for i,r in enumerate(lines) if r["kind"]=="question"]
    require(len(answers)==len(questions)==3 and answers[1]<questions[2]<answers[2], "末问并未单独完成")
    changed=answers[2] if method in PRODUCT else None
    frames=raw.split(b"\n")
    require(frames[-1:]==[b""] and len(frames)==len(lines)+1, "实收行数或结尾不符")
    legacy=[]
    for i,(line,frame) in enumerate(zip(lines,frames[:-1],strict=True)):
        kind=line["kind"]
        require(kind in audit.KINDS, "未知行不能投影")
        old=audit.KINDS[kind]
        label="只读答复" if i==changed else old
        require(line.get("label")==label and line["text"].isprintable(), f"第 {i+1} 行标签或正文不符")
        prefix=f"{line['at_ms']:6} ms  ".encode()
        body=("  "+line["text"]).encode()
        require(prefix+label.encode()+body==frame, f"第 {i+1} 行原字节不符")
        legacy.append(prefix+old.encode()+body+b"\n")
    view=b"".join(legacy)
    require(audit.sha(view)==data["emitted_sha256"], "投影与框架写出前的逐行时刻、标签或正文不符")
    direct=[c for c in data["runtime"]["calls"] if c["kind"]=="chat"]
    require(len(direct)==1 and direct[0]["end"]==lines[answers[2]]["at_ms"], "末问答复与调用完成时刻不符")
    # Protect producer output before adapting the one canonical dev50 pause echo.
    # The score and the return value stay tied to the original, unedited stream.
    visible=audit.visible(data,view,stream)
    rows,changes=_dev7_controls(stream,lines)
    witness_frames=legacy.copy()
    for item in changes:
        i=item["line"]-1
        require(legacy[i]==item["actual"].encode(), "偏好回执原字节不符")
        witness_frames[i]=item["witness"].encode()
    witness_view=b"".join(witness_frames)
    cross=audit.witness.check_trial(stream,dict(data,terminal=rows),witness_view)
    require(cross["previews"]==sum(r["kind"]=="preview" for r in visible), "预览记录不一致")
    proof=dict(raw_sha256=audit.sha(raw), audit_sha256=audit.sha(view),
               witness_sha256=audit.sha(witness_view), control_changes=changes,
               projected_line=None if changed is None else changed+1)
    return visible, cross, proof


def describe(job):
    return dict(kind=job.kind, ready=job.ready, events=[asdict(e) for e in job.events],
                messages=job.messages(), schema=job.response_schema() if job.kind=="event" else None)


def trial(events, spec, model, store, partial, allowance):
    slots, method = spec["slots"], spec["method"]
    require(method in audit.METHODS, "未知比较方法")
    channel = ReplayInput(events)
    engine = (RawConsole(slots=slots, batched=method=="raw_batch") if method in ("raw","raw_batch")
              else Session(channel, method=method, slots=slots))
    original, original_emit = engine.arrive, engine.emit
    accepted, shown, calls, emitted = [], [], [], []
    partial.update(format=FORMAT,version=VERSION,accepted_ns=accepted, terminal=shown, attempts=calls)
    guard = threading.Lock()
    active=0
    peak=0

    def receive(event):
        tick = time.perf_counter_ns() - channel.origin
        require(events[len(accepted)] is event, "out-of-order arrival")
        accepted.append(tick)
        original(event)

    def emit(at, kind, label, text):
        # Capture the producer's line before Session adds the read-only label.
        # A suppressed stale-calendar notice is not a delivery.
        before=len(shown)
        original_emit(at, kind, label, text)
        if len(shown)==before and kind=="screen" and method in PRODUCT:
            return
        require(len(shown)==before+1, "单次写出未对应一行")
        emitted.append((at,label,text))

    def ask(job):
        nonlocal active, peak
        snap = describe(job)
        with guard:
            active += 1
            peak = max(peak,active)
            record = dict(job=snap, start_ns=time.perf_counter_ns()-channel.origin)
            calls.append(record)
        try:
            response=model(job)
            record["reply"] = asdict(response)
            return response
        except Exception as err:
            record.update(error=type(err).__name__, partial_usage=getattr(err,"usage",None))
            raise
        finally:
            with guard:
                record["end_ns"] = time.perf_counter_ns() - channel.origin
                active -= 1

    engine.arrive = receive
    engine.emit = emit
    output = Terminal(channel.origin, store, accepted, shown)
    with redirect_stdout(output):
        # All methods start after construction and observation setup. dispatch
        # alone binds the Session to this very same input, exactly once.
        output.origin = channel.origin = time.perf_counter_ns()
        run = dispatch(channel, ask, engine, max_calls=min(70,allowance))
        output.flush()
    partial.update(elapsed_ns=time.perf_counter_ns()-channel.origin,peak=peak,
                   runtime={k:run[k] for k in ("method","slots","calls","dropped","invalid","max_pending")})
    partial["emitted_sha256"]=audit.sha("".join(
        f"{at:6} ms  {label}  {text}\n" for at,label,text in emitted).encode())
    require(not active and peak<=slots and len(accepted)==len(events) and not channel.live(), "delivery")
    if method in PRODUCT:
        require(engine.admitted==len(events) and not (engine.held or engine.reads or engine._questions)
                and engine.summary()["visible"]==len(shown), "会话尚有未确认的读写")
    require(len(run["calls"])==len(calls) and run["method"]==method, "attempts")
    return partial


def signature(job):
    # ready is the scheduler's actual dispatch tick. It is never sent to the model.
    # Keep the full ordered inputs (including issued, at and seq), both messages,
    # and the structured output contract. Validate timing in the original recount.
    require(set(job)=={"kind","ready","events","messages","schema"},"请求结构改变")
    return json.dumps({k:v for k,v in job.items() if k!="ready"},
                      ensure_ascii=False,sort_keys=True,separators=(",",":"))


class FromRecording:
    """Repeat actual replies, conditional on matching the entire request. No speed or cost claims."""
    def __init__(self, data):
        self.pool=defaultdict(deque)
        self.lock=threading.Lock()
        for record in data["attempts"]:
            self.pool[signature(record["job"])].append(record["reply"])

    def __call__(self,job):
        with self.lock:
            bucket=self.pool[signature(describe(job))]
            require(bucket,"请求内容或合批与原记录不同，封存答复不可复用")
            reply=bucket.popleft()
        return Reply(text=reply["text"],finish_reason=reply["finish_reason"])

    def done(self):
        require(not any(self.pool.values()),"请求集合改变，封存答复不可完整复用")


def locked(slots):
    base=HERE/"evidence"/f"s{slots}"
    require(audit.sha(audit.read(base,"seal.json"))==PINS[slots],"原始封存摘要不一致")
    audit.recount(slots)
    return base


def original(slots,case):
    base=locked(slots)
    data=audit.read(base,"trials.jsonl")
    seal=audit.read(base,"seal.json")
    require(audit.sha(seal)==PINS[slots] and audit.obj(seal)["trials.jsonl"]==audit.sha(data),"原始请求摘要变化")
    return [x for x in audit.unpack(data) if x["spec"]["scene"]==case]


def new_run(args):
    import eventlab
    dist=md.distribution("agent-event-lab")
    require(dist.version==VERSION and Path(eventlab.__file__).resolve()==dist.locate_file("eventlab/__init__.py").resolve()
            and Path(eventlab.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()),"请切换到已安装 dev50 的解释器")
    if args.input:
        require(not str(args.input).replace("\\","/").startswith("//") and args.goals,
                "新题需手工核对的本机 --input 及 --goals")
        require(not args.dest or args.model, "新题无封存答复。只查计划请省略 --dest，实际运行需明确选择本机模型")
        require(not str(args.goals).replace("\\","/").startswith("//"),"需要本机依据")
        locked(args.slots)
        path=args.input
        target=args.goals
        case="user"
        original_rows=None
        order=list(audit.METHODS)
    else:
        case=args.case
        original_rows=original(args.slots,case)
        order=[x["spec"]["method"] for x in original_rows]
        path=HERE/"examples"/(case+".jsonl")
        target=path.with_suffix(".goals.json")
    require(path.stat().st_size<=1024*1024 and target.stat().st_size<=1024*1024,"文件过长")
    data=path.read_bytes()
    events=check_script(load_replay(path))
    require(path.read_bytes()==data,"读入期间回放发生变化")
    goal=target.read_bytes()
    require(1<=len(events)<=65 and len([e for e in events if e.source=="chat"])==3,"仅限三问且至多 65 行")
    stream=audit.unpack(data)
    require([asdict(e) for e in events]==[dict(r,issued=r.get("issued",r["at"])) for r in stream],"输入不一致")
    goals=audit.obj(goal)
    audit.deliveries._validate(stream,goals,[])
    import guard_answers
    answer_check = "single_direct_global_product"
    try:
        guard_answers.check(stream, goals)
    except guard_answers.Unsupported as exc:
        answer_check = "not_checked"
        print("三问预期未核，需另查依据。", str(exc), flush=True)
    except guard_answers.Conflict as exc:
        raise ValueError("三问预期与输入矛盾，请复核。" + str(exc)) from None
    require(1<=args.port<=65535,"端口超范围")
    require(not str(args.dest).replace("\\","/").startswith("//"),"请使用本地目录")
    require(set(order)==set(audit.METHODS) and len(order)==4,"比较顺序不完整")
    budget=4*len(events)
    if original_rows:
        require(all(x["spec"]["sha256"]==sha256(data).hexdigest() for x in original_rows),"样例与封存摘要不同")
    plan=dict(version=dist.version,format=FORMAT,case=case,order=order,slots=args.slots,
              mode="loopback" if args.model else "plan_only" if args.input else "frozen_reply_only",model=args.model or None,
              port=args.port if args.model else None,input_sha256=sha256(data).hexdigest(),
              goals_sha256=sha256(goal).hexdigest(),answer_check=answer_check,max_calls=budget)
    print("只读输入检查通过",plan,flush=True)
    if not args.dest:
        return
    target=args.dest
    target.mkdir(exist_ok=False)
    save(target/"plan.json",plan)
    for name,b in (("stream.jsonl",data),("goals.json",goal)):
        with (target/name).open("xb") as f:
            f.write(b)
    report=[]
    for n,method in enumerate(order):
        # Methods see the same events and do not receive goals or other methods' decisions.
        if args.model:
            model=LocalModel(args.model,args.port,timeout=40,structured=True)
        else:
            model=FromRecording(original_rows[n]["data"])
        spec=dict(scene=case,method=method,slots=args.slots,sha256=plan["input_sha256"])
        partial={}
        screen=target/(method+".txt")
        with screen.open("xb") as f:
            try:
                trial(events,spec,model,f,partial,len(events))
            finally:
                save(target/(method+".json"),dict(spec=spec,data=partial))
        require(not partial["runtime"]["invalid"],"服务或返回值无效，本轮不能比较")
        row=audit.obj((target/(method+".json")).read_bytes())["data"]
        visible,cross,proof=verify_terminal(method,stream,row,screen.read_bytes())
        if not args.model:
            model.done()
            require(all(a["reply"]["usage"] is None and a["reply"]["first_ms"] is None for a in row["attempts"])
                    and all(c["usage"] is None for c in row["runtime"]["calls"]), "原答不可继承用量或首字延迟")
            report.append(dict(method=method,writes=len(visible),reused_requests=len(row["attempts"]),terminal=proof))
        else:
            bill=audit.audit_trials.audit(stream,spec,row)
            judgment=score_received(case,stream,goals,row,visible)
            report.append(dict(method=method,**bill,**judgment,additional=cross,terminal=proof))
        print(method,len(row["attempts"]),"次请求已记录",len(visible),"次可比写出",flush=True)
    if args.model:
        totals={x["method"]:x["total"] for x in report}
        for item in report:
            item.update(vs_raw=1-item["total"]/totals["raw"],vs_batch=1-item["total"]/totals["raw_batch"],
                        joint=item["complete"] and item["total"]*5<=totals["raw"])
            print(item["method"], item["total"],"Token",item["alerts"]["timely"],"项及时，联合判据",item["joint"])
    else:
        print("沿用记录中相同请求的原回答，只检查通路。时延与调度可能改变，不能用来计算新效果或费用。")
    save(target/"results.json",dict(plan=plan,report=report))


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    g=p.add_mutually_exclusive_group()
    g.add_argument("--case",choices=audit.SCENES,default="desk")
    g.add_argument("--input",type=Path,help="可信的自编合成三问回放，内含本人开关")
    p.add_argument("--goals",type=Path)
    p.add_argument("--dest",type=Path,help="未占用的新输出目录。省略时只查计划")
    p.add_argument("--slots",type=int,choices=(1,2),default=1)
    p.add_argument("--model",help="明确选择已在本机运行的服务。省略时示例仅复用封存答复，新题仅查计划")
    p.add_argument("--port",type=int,default=11434)
    args=p.parse_args()
    if args.goals and not args.input:p.error("默认示例的评分依据已固定")
    if args.model is not None and not args.model.strip():p.error("本机模型名为空")
    try:
        new_run(args)
    except (OSError,TimeoutError,AssertionError,RuntimeError,ValueError,KeyError,TypeError) as exc:
        sys.exit(f"本轮未完成，不得据此计分。{exc}")


if __name__=="__main__":
    main()
