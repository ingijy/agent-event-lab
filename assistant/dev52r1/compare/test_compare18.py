"""Receiver assertions applied only after each complete comparison. Run compare18.py --test."""
from copy import deepcopy
from hashlib import sha256
import json


def require(ok, message):
    if not ok:
        raise ValueError(message)


def select(r, kind):
    return [q for q in r["requests"] if q["kind"] == kind]


def pushes(r):
    return [[i, w["at"]] for i, w in zip(r["write_rows"], r["writes"]) if w["kind"] == "push"]


def payload(r):
    return {v["i"]: v for q in select(r, "event") for v in json.loads(q["messages"][1]["content"]).values()}


def audit(r):
    inputs, qs = r["inputs"], r["requests"]
    allowed = {"sample", "mail", "process"} | ({"open", "close"} if r["connections"] else set())
    events = [x["i"] for x in inputs if x["kind"] in allowed] if r["method"] != "focus" else []
    require([i for q in select(r, "event") for i in q["rows"]] == events, "raw signal loss")
    require(sorted(r["completion_order"]) == list(range(1, len(qs)+1)), "missing completion")
    for q in qs:
        for stage, at in (("start_prefix", q["start"]), ("finish_prefix", q["end"])):
            require(q[stage] == sum(x["event"]["at"] <= at for x in inputs), "wrong prefix")
        require(q["ready"] <= q["start"] < q["end"] and max(q["rows"]) <= q["start_prefix"], "future")
        require(all(p["end"] <= q["start"] for p in qs[:q["id"]-1] if p["slot"] == q["slot"]), "overlap")
        if q["kind"] == "event":
            require(not any(p["kind"] == "chat" and p["ready"] <= q["start"]
                            for p in qs[q["id"]:]), "queued chat bypassed")
        for n in q["receipts"]:
            require(r["write_rows"][n-1] in q["rows"] and r["writes"][n-1]["at"] == q["end"], "reply link")
    for i, item in payload(r).items():
        require(item["event"] == inputs[i-1]["event"] and item.get("direct") is inputs[i-1].get("direct"),
                "lost raw observation / recipient")
        require(not {"status", "code", "checks", "owner_port", "receipt"}.intersection(item), "host leakage")
        for prior in item.get("prior", ()):
            require(prior["i"] < i and prior["event"] == inputs[prior["i"]-1]["event"], "prior leakage")
        if item.get("connection"):
            require(any(x["event"] == item["connection"] for x in inputs[:i-1]), "future connection")
    for signal in r["signals"]:
        i, qid = signal["i"], signal["request"]
        if qid:
            require(i in qs[qid-1]["rows"], "wrong request")
        require(signal["receipts"] == [n for n, row in enumerate(r["write_rows"], 1) if row == i],
                "wrong receipt")


def brief(r):
    def written(kind):
        return [w for w in r["writes"] if w["kind"] == kind]
    return dict(requests=len(r["requests"]), voted=len(r["verdicts"]),
                push=[[w["at"], w["label"], w["text"]] for w in written("push")],
                answers=[[w["at"], w["text"]] for w in written("answer")], checks=r["checks"])


def ask(r):
    return [[q["ready"], q["start"], q["end"]] for q in select(r, "chat")]


def table(runs):
    return [dict(slots=r["slots"], method=r["method"], requests=len(r["requests"]),
                 content_bytes=r["content_bytes"], slot_ms=r["slot_ms"], chat=ask(r), pushes=pushes(r)) for r in runs]


def verify(api):
    base = api.scene_from(api.HERE / "desk.json")
    plan, processes = [], []

    def compare(scene=None, **options):
        six = api.compare(scene, **options)
        for r in six:
            audit(r)
            processes.append(len(r["process_status"]))
        plan.append(len(six))
        return six

    def make(*steps):
        return dict(meter=base["meter"], steps=steps)

    def mail(t, key, direct=True, text="请核对交接。", seq=1):
        return [t, "mail", key, seq, direct, text]

    runs, links = compare(), compare(connections=True)
    require([len(r["requests"]) for r in runs] == [13, 3, 1]*2, "main request counts")
    require([len(r["requests"]) for r in links] == [17, 4, 1]*2, "connection accounting")
    require([pushes(r) for r in runs] == [
        [[9,165], [15,445], [22,700]], [[9,445], [15,845]], [[9,55], [15,615], [22,660]],
        [[9,85], [15,445], [22,670]], [[9,445], [15,845]], [[9,55], [15,615], [22,660]],
    ], "delivery or gate timing")
    for r in runs:
        require([v for _, v in r["device_status"]] ==
                "open accepted accepted duplicate close closed open stale expired accepted accepted close".split(),
                "device inventory changed")
        require([q["rows"] for q in select(r, "chat")] == [[13]], "local requests sent as chat")
        if r["method"] == "batch":
            require([q["rows"] for q in select(r, "event")] == [[3,4,8,9,10,11], [15,17,19,20,21,22]],
                    "400 ms boundary")
            require(r["verdicts"][-1]["result"] == "expired_at_write", "expired push")
    require([ask(r) for r in runs[::3]] == [[[95,105,135]], [[95,110,140]]], "chat timing")
    for r in runs:
        answers = brief(r)["answers"]
        require("东侧蓝箱" in answers[0][1] and "未读取正文" in answers[1][1], "single read")
        require(r["process_status"] == [[9, "queued"]], "calibration not admitted")
        proof = r["inputs"][8]
        require(proof["event"] == dict(source="process", key="proof-b", at=55, seq=1, code=23)
                and "direct" not in proof, "proof projected onto mail")
        require(all(len(c) == 6 and c[1] == "desk" for c in r["checks"]), "non-mail permission")
        if r["method"] != "focus":
            items = payload(r)
            require(items[9]["event"] == proof["event"] and items[9]["settings"] == ["暂停邮件提醒"]
                    and items[15]["settings"] == ["恢复邮件提醒"], "independent mail setting")
            require(items[15]["prior"] == [r["inputs"][2]], "reassignment history")
    for policy in ("no", "invalid"):
        for r in compare(policy=policy):
            if r["method"] != "focus":
                require(not pushes(r) and r["invalid_votes"] == (12 if policy == "invalid" else 0),
                        "invalid or declined ballot delivered")
    swap = deepcopy(base)
    for step in swap["steps"][2:4]:
        step[4] = not step[4]
    for r in compare(swap):
        require("西侧灰箱" in brief(r)["answers"][0][1] and 15 not in r["write_rows"], "wrong recipient")
    for r in compare(access=[[0,"a","read",False]]):
        require("未读取正文" in brief(r)["answers"][0][1] and all(i in (9,22) for i, _ in pushes(r)), "host denial")
    for r in compare(ordinary=True):
        require("未读取正文" in brief(r)["answers"][0][1], "ordinary text granted access")
    success = deepcopy(base)
    success["steps"][8][2] = True
    for r in compare(success):
        require(9 not in r["write_rows"] and r["process_status"] == [[9,"passed"]], "positive proof interrupted")
    future = deepcopy(base)
    future["steps"][14][-1] = "新内容不可回填第一个请求。"
    for orig, changed in zip(runs, compare(future)):
        def early(r):
            return [q["messages"] for q in r["requests"] if q["start"] < 415]
        require(early(orig) == early(changed), "changed prefix")
        if orig["method"] != "focus":
            a, b = payload(orig), payload(changed)
            require([i for i in a if a[i] != b[i]] == [15], "batch or prior leakage")

    # Between admission and YES: restrict and re-open only mail, or every source.
    def interrupt(off, on):
        return compare(make([0,"open"], [1,"sample",1,1,1,10], [2,"process",False],
                            [3,"owner",off], [4,"owner",on]))
    mail_pause = interrupt("暂停邮件提醒", "恢复邮件提醒")
    global_pause = interrupt("/停", "/开")
    require([pushes(r) for r in mail_pause] == [
        [[2,31],[3,61]], [[3,431]], [[3,2],[2,31]],
        [[2,31],[3,32]], [[3,431]], [[3,2],[2,31]],
    ], "mail control leaked across sources")
    for r in global_pause:
        require(pushes(r) == ([[3,2]] if r["method"] == "focus" else []), "reused pre-pause grant")
    for r in compare(make([0,"process",False], [3,"process",False])):
        require(r["process_status"] == [[1,"queued"], [2,"duplicate"]] and
                [i for i,_ in pushes(r)] == [1], "duplicate proof vote")
    for r in compare(make(mail(0,"a"), [1,"owner","暂停邮件提醒"], [2,"owner","恢复邮件提醒"])):
        require(not pushes(r), "retained mail grant")
    high = make([0,"open"], [1,"sample",1,1,1,74])
    high["meter"] = dict(base["meter"], ttl_ms=1_000)
    require([pushes(r) for r in compare(high)] == [[[2,31]], [[2,431]], []]*2,
            "product prefiltered a legitimate baseline vote")
    require(not any(pushes(r) for r in compare(high, policy="simple")), "simple vote discarded")
    for r in compare(make(mail(0,"a"), mail(1,"b")), access=[[0,"a","push",False]]):
        require([i for i,_ in pushes(r)] == [2], "push authorization leaked")
    for r in compare(make(mail(0,"a"), mail(16,"a",True,"请改地点。",2),
                          mail(20,"a",True,"请核对交接。",3))):
        require([i for i,_ in pushes(r)] == [3], "ABA reused a first-version vote")
    low = compare(make([0,"open"], [1,"sample",1,1,1,10]))
    require([pushes(r) for r in low] == [[[2,31]], [], [[2,31]]]*2, "two-line expiry")
    q = [50, "owner", "九加二是多少？"]
    letters = [mail(t,k) for t,k in zip((0,1,40,41),"abcd")]
    delay = compare(make(*letters, q))
    require([ask(r) for r in delay[::3]] == [[[50,60,90]], [[50,70,100]]], "extra slot delay")
    for i in range(4):
        smaller = compare(make(*(letters[:i]+letters[i+1:]), q))
        require(ask(smaller[3])[0][2] <= ask(smaller[0])[0][2], "unnecessary input")
    race = compare(make(mail(0,"a"), [1,"owner",q[2]], mail(2,"b")), chat_ms=7)[3]
    require(race["completion_order"] == [2,1,3] and pushes(race) == [[1,30], [3,38]], "mixed replies")
    for r in compare(make(mail(0,"a"), mail(30,"a",False,"改派",2))):
        require(not pushes(r), "tie completion beat a withdrawal")
    for r in compare(make(mail(0,"a"), mail(500,"a",True,"同版冲突"))):
        require(r["write_rows"] == [1,2] and r["writes"][-1]["label"] == "更正", "conflict attribution")
    busy = compare(make(*[mail(0, f"k{i}", i==0, "鸣笛结束，请查收。" if i==0 else "普通件") for i in range(24)],
                        [10,"owner","查来信 鸣笛"], [20,"owner",q[2]], mail(30,"new")), service=500)
    for r in busy:
        require(brief(r)["answers"][0][0] == 10 and "鸣笛" in brief(r)["answers"][0][1], "blocked local read")
        if r["method"] != "focus":
            require(ask(r) == [[20,500,1000]], "foreground priority")
    require([pushes(r) for r in busy[1::3]] == [[[27,2000]], [[27,1000]]], "full windows")
    # Malformed replies cannot authorize any prefix, even if one member says yes.
    from eventlab.devices import DeviceEvent
    rows = [payload(runs[0])[i] for i in (8,10)]
    form = api.Ballot("event", 450, tuple(DeviceEvent(**r["event"]) for r in rows),
                      history=tuple(rows))
    for body, reason in (('{"1":"是","1":"是","2":"否"}', "stop"),
                         ('{"1":"是","2":"是"}', "length"),
                         ('{"1":"是"}', "stop"), ('{"1":"是","2":true}', "stop")):
        try:
            form.decisions(api.Reply(body, finish_reason=reason))
        except ValueError:
            continue
        raise ValueError("bad ballot accepted")
    return dict(loaded=runs[0]["loaded"], real_model_calls=0, tokens=None, malformed_rejected=4,
                comparisons=len(plan), traces=sum(plan), process_calls=sum(processes),
                original=table(runs), with_links=table(links), low=table(low), delayed_chat=table(delay),
                mail_pause=table(mail_pause), global_pause=table(global_pause),
                busy_batch=table(busy[1::3]), reverse_completion=race["completion_order"],
                source_sha256=runs[0]["source_sha256"],
                files={f.name: sha256(f.read_bytes()).hexdigest() for f in
                       (api.HERE / f for f in ("desk.json","compare18.py","ballot18.py","test_compare18.py"))})


if __name__ == "__main__":
    raise SystemExit("请运行 compare18.py --test")
