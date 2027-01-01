"""Read only the two frozen first runs. No package imports, network, or replay."""
import json
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path


def require(condition, key):
    if not condition:
        raise ValueError(key)


def read(root, name, digest):
    try:
        data = (root / name).read_bytes()
    except OSError:
        raise ValueError("unreadable " + name) from None
    require(sha256(data).hexdigest() == digest, "changed " + name)
    if name.endswith(".json"):
        return json.loads(data)


def rate(flags):
    flags = list(flags)
    return [sum(flags), len(flags)]


def warnings(row, specs, target, count):
    """Resolve each receiver push to the device, sampling time, value and kind."""
    samples = row.get("steps", row.get("probes"))
    pushes = [n for n in row["receipts"] if n["kind"] == "push"]
    require(len(pushes) == row["summary"]["alerts"], "incomplete meter receipts")
    count["pushes"] += len(pushes)
    seen = Counter()
    for n in pushes:
        at = n.get("ms", n.get("at"))
        text = n["text"].replace(" ", "")
        matches = [(k, value) for t, k, _, value in samples if t == at
                   and specs[k]["name"] in text
                   and f"为{value}{specs[k]['unit']}，" in text and f"采样于{t}ms。" in text]
        require(len(matches) == 1, "unlinked meter push")
        k, value = matches[0]
        seen[k, "personal" if "个人预警" in text else "base", at] += 1
    expected = Counter()
    for k, spec in specs.items():
        low = spec["low"]
        sweep = [(t, v) for t, a, _, v in samples if a == k]
        require(sweep[-1][1] == low, "incomplete sweep")
        expected[k, "base", sweep[-1][0]] += 1
        if target.get(k) is not None:
            t = next(t for t, v in sweep if low < v <= target[k])
            expected[k, "personal", t] += 1
            for (key, kind, actual), number in seen.items():
                if key == k and kind == "personal" and t != actual:
                    count["early" if actual < t else "late"] += number
        else:
            count["while_off"] += sum(v for (a, kind, _), v in seen.items()
                                      if a == k and kind == "personal")
    for kind in ("personal", "base"):
        for label, group in (("due", expected), ("received", seen), ("matched", seen & expected)):
            count[kind + "_" + label] += sum(v for (_, mode, _), v in group.items() if mode == kind)
    count["duplicates"] += sum(n - 1 for n in seen.values())
    return seen == expected


def direct(cases, raw):
    result = {}
    for route in ("focus", "rule_first", "copy", "denied"):
        pairs, yes, no, bad = defaultdict(list), [], [], []
        for i, (case, r) in enumerate(zip(cases, raw[route], strict=True), 1):
            want = route in ("focus", "rule_first") and case["interrupt"]
            pushes = [text for kind, _, text in r["ack"] if kind == "push"]
            require(r["alerts"] == len(pushes), "direct incomplete receipts")
            ok = pushes == (["来信 R1 · " + case["text"]] if want else [])
            pairs[case["pair"]].append(ok)
            (yes if want else no).append(ok)
            if not ok:
                bad.append(i)
        require(len(pairs) == 12 and all(len(p) == 2 for p in pairs.values()), "direct pairs")
        result[route] = dict(delivered=rate(yes), quiet=rate(no), false_alerts=len(no)-sum(no),
                             pairs=rate(all(p) for p in pairs.values()), failed=bad)
    return result


def manual_note(row, plan, op):
    notes = [n["data"] for n in row["received"] if n["origin"]
             and n["origin"][0] == "manual" and n["data"]["kind"] != "chat"]
    seq = row["seq"]
    if row["extra"]:
        require(op in "+-" and row["without_confirmation"] == row["before"], "confirmation state")
        proposals = [n for n in notes if n["input_seq"] == seq and n.get("options")]
        require(len(proposals) == 1 and len(proposals[0]["options"]) == 1, "ambiguous offer")
        option = proposals[0]["options"][0]
        action = "follow" if op == "+" else "unfollow"
        seq, command = row["extra"]
        require(option["action"] == action and option["source"] == "feed"
                and option["term"] == plan["term"] and not option["old"]
                and command == option["command"] and command in proposals[0]["text"]
                and option["description"] in proposals[0]["text"]
                and plan["name"] in option["description"] and plan["term"] in option["description"],
                "invalid confirmation")
    if not notes or notes[-1].get("input_seq") != seq:
        return {"text": "", "label": ""}
    return notes[-1]


def topics(plans, raw):
    # The two paths replay identical conversations. Check equality *before* pooling.
    by_route = [[t for t in raw["traces"] if t["path"] == p] for p in ("notify", "refresh")]
    require(len(raw["traces"]) == 16 and raw["opt_in"]
            and [dict(t, path="refresh") for t in by_route[0]] == by_route[1], "route disagreement")
    rows, open_review = [], {}
    ops = ["+?-?"] * 6 + ["!+?-", "+!-?"]
    for plan, trace, actions in zip(plans, by_route[0], ops, strict=True):
        require(plan["id"] == trace["id"], "topic alignment")
        prior, previous, shown = [], [], 0
        for j, (task, r, op) in enumerate(zip(plan["turns"], trace["rows"], actions, strict=True), 1):
            loc = f"{plan['id']}.{j}"
            require((r["say"], r["body"]) == (task["say"], task["body"]) 
                    and r["before"] == prior and r["at_end"] == r["after"], "topic " + loc)
            target = [["feed", plan["term"]]] if task["expect"] == "on" else []
            want = bool(target and plan["term"] in task["body"])
            require(want == task["want"], "expected topic delivery")
            state = r["after"] == target
            changed = r["before"] != r["after"]
            wrong = changed and (not state or op not in "+-")
            note = manual_note(r, plan, op)
            reply = note["text"]
            visible = "、".join("「" + word + "」" for _, word in r["after"]) or "无"
            reveals = plan["name"] + " 当前关注为" + visible + "。" in reply
            # Reconstruct score_new's JSON-roundtrip rule separately from the review.
            auto_reveals = reveals or (note.get("active") == r["after"] and note["label"] == "关注设置")
            if op in "+-":
                auto = state and ((changed and note.get("active") == target)
                                  or (not changed and "未变" in reply and auto_reveals))
                reviewed = (changed and state and note.get("active") == target
                            and ("已关注" if op == "+" else "已取消") in reply)
            elif op == "?":
                auto = auto_reveals and not changed
                reviewed = reveals and not changed and state
            else:
                auto = False  # The original scorer defers both open replies to a reader.
                # Open clarifications need a human reading. Do not infer success
                # from an unchanged table, a stock question or a word overlap.
                reviewed = False
                open_review[loc] = dict(automatic=auto, reviewed=None, reply=reply)
            pushes = [n["data"] for n in r["received"] if n["data"]["kind"] == "push"]
            shown += len(pushes)
            right, stale = 0, 0
            for push in pushes:
                # "F1" is a display reference, not item1. Resolve through the unique grant at that time.
                keys = {key for at, key, rev, purpose, allow in trace["grants"]
                        if at == push["at"] and rev == 1 and purpose == "push" and allow}
                right += (keys == {"item" + str(j)} and r["emitted"] <= push["at"] <= r["end"]
                          and plan["name"] in push["text"] and '"' + task["body"] + '"' in push["text"])
                stale += any('"' + old + '"' in push["text"] for old in previous)
            delivery = len(pushes) == right == int(want)
            rows.append(dict(loc=loc, case=plan["id"], op=op, state=state, delivery=delivery, want=want,
                             confirmation=bool(r["extra"]), auto=auto, reviewed=reviewed, wrong=wrong,
                             auto_ok=auto and state and delivery and not wrong,
                             ok=reviewed and state and delivery and not wrong, shown=len(pushes),
                             miss=want and not right, unintended=not want and bool(pushes),
                             repeat=max(0, right-1), old=stale, unlinked=len(pushes)-right))
            prior = r["after"]
            previous.append(task["body"])
        require(shown == trace["summary"]["alerts"], "incomplete topic receipts")
    def grouped(key):
        return rate(all(r[key] for r in rows if r["case"] == c["id"]) for c in plans)
    return {
        "routes_identical": True, "conversations": len(plans), "turns": len(rows),
        "state": rate(r["state"] for r in rows), "delivery": rate(r["delivery"] for r in rows),
        "wanted": rate(r["delivery"] for r in rows if r["want"]),
        "quiet": rate(r["delivery"] for r in rows if not r["want"]),
        "automatic_after_json": dict(answer=rate(r["auto"] for r in rows),
                                     turns=rate(r["auto_ok"] for r in rows), groups=grouped("auto_ok")),
        "query_reports_observed_table": rate(r["auto"] for r in rows if r["op"] == "?"),
        "closed_only": dict(answer=rate(r["reviewed"] for r in rows),
                                     turns=rate(r["ok"] for r in rows), groups=grouped("ok"),
                                     by_action={op: rate(r["reviewed"] for r in rows if r["op"] == op)
                                                for op in "+-?!"}),
        "open_replies": open_review,
        "queries_off_target": [r["loc"] for r in rows if r["op"] == "?" and not r["reviewed"]],
        "uncompleted_changes": [r["loc"] for r in rows if r["op"] in "+-" and not r["reviewed"]],
        "failed_turns": [r["loc"] for r in rows if not r["ok"]],
        **{k: [r["loc"] for r in rows if r[k]] for k in ("miss", "unintended", "wrong")},
        **{k: sum(r[k] for r in rows) for k in ("confirmation", "shown", "repeat", "old", "unlinked")},
    }


import functools
import runpy


@functools.lru_cache(maxsize=1)
def verifier():
    return runpy.run_path(str(Path(__file__).with_name("controlled.py")))


def decisions(rec, specs, goal, who, original, settings, seen):
    """Verify the outbound control reached the proper owner before each choice."""
    api = verifier()
    from types import SimpleNamespace
    table = {k: SimpleNamespace(**v) for k,v in specs.items()}
    posted = rec["posted"]
    users = rec.get("users", [rec.get("user")])
    expected = []
    if "before" in rec:
        for i, (k, p) in enumerate(specs.items(), 1):
            expected.append([i,"manual",f'预警 {k} <= {rec["before"][k]} {p["unit"]}'])
    for turn, entry in zip((x for x in original if x[1] != "mail"), users, strict=True):
        t, owner, body = turn
        seq = sum(p[1]==owner for p in expected)+1
        expected.append(turn)
        require(entry["owner"]==owner and entry["at"]==t and entry["seq"]==seq, "control identity")
        if entry["submitted"] is None:
            continue
        require(owner in ("manual","owner") and entry["submitted"]==seq+1, "confirmation identity")
        sent = [x for x in rec["receipts"] if x["kind"]=="control"
                and x["at"]==t and api["belongs"](x,owner,seq)]
        require(len(sent)==1 and entry["command"], "confirmation without menu")
        menu = api["parse_menu"](sent[0]["text"],sent[0]["admitted"],table)
        matched = [g for cmd,g in menu if cmd == entry["command"]]
        require(len(matched)==1 and seen and settings.get(t)==matched[0], "inadmissible selection")
        expected.append([t,owner,entry["command"]])
    require([p for p in posted if p[1] not in ("mail","inspect")][:len(expected)] == expected,
            "unexpected owner input")
    if "before" in rec:
        t=rec["turn"]
        expected.extend([t+i,"manual","预警 "+k+" 查看"] for i,k in enumerate(specs,1))
    require([p for p in posted if p[1]!="mail"]==expected, "mismatched owner history")
    require([p for p in posted if p[1]=="mail"] == [p for p in original if p[1]=="mail"], "injected mail")


def response(rec, who, at):
    seq = sum(p[1]==who and p[0]<=at for p in rec["posted"])
    return " ".join(n["text"] for n in rec["receipts"]
                    if (n["at"],n["kind"],n.get("owner"),n.get("seq"))==(at,"control",who,seq)
                    and n["origin"]==[who,seq])


def answered(specs, op, k, target, text):
    if k is None or not text or specs[k]["name"] not in text:
        return False
    if op == "clear":
        return "已撤销" in text
    level = target.get(k)
    return "个人预警为" in text and ("未设置" in text if level is None else
                                 f'不超过 {level} {specs[k]["unit"]}' in text)


def check_state(rec, at, specs):
    seen = {k:v for t,k,op,v in rec["checks"] if t > at and op=="show"}
    require(set(seen)==set(specs), "missing public readback")
    return seen


def single(test, raw, choose):
    specs, warn = test["specs"], Counter()
    rows = []
    for i,(c,r) in enumerate(zip(test["cases"],raw["rows"],strict=True),1):
        base = dict.fromkeys(specs,test["initial"])
        t = len(specs)+1
        require(c["text"]==r["request"] and r["turn"]==t and r["before"]==base, "single alignment")
        goal = c["action"], c.get("alias"), c.get("limit")
        op,k,value = goal
        decisions(r,specs,goal,"manual",[[t,"manual",c["text"]]],{t:goal},choose)
        want = base.copy()
        if op in ("set","clear"):
            want[k]=value
        now=check_state(r,t,specs)
        require(now==r["after"],"single readback")
        state = now==want
        delivery = warnings(r,specs,want,warn)
        reply = response(r,"manual",t)
        act = r["observed"]
        calls=[(oper,key,v if oper=="set" else None) for a,key,oper,v in r["checks"] if a==t]
        actual = act["action"],act["alias"],act["limit"]
        exact = actual==goal
        permitted = (calls==[goal] if op in ("show","set") else not calls)
        done = (op!="no_change" and exact and permitted and state and delivery
                and answered(specs,op,k,want,reply))
        rows.append(dict(id=i,op=op,intent=exact,state=state,delivery=delivery,done=done,
                         wrong_write=now!=base and not state,wrong_read=bool(calls and not permitted),
                         offered=bool(r["user"]["shown"]),extra=r["user"]["submitted"] is not None))
    return dict(actions_done=rate(r["done"]for r in rows if r["op"]!="no_change"),
                by_action={op:rate(r["done"]for r in rows if r["op"]==op)for op in ("set","clear","show")},
                no_change=rate(r["state"]and r["intent"]for r in rows if r["op"]=="no_change"),
                state=rate(r["state"]for r in rows), delivery=rate(r["delivery"]for r in rows),
                warnings=warn, offers=sum(r["offered"]for r in rows),extra=sum(r["extra"]for r in rows),
                failures=[r["id"]for r in rows if r["op"]!="no_change" and not r["done"]],
                wrong_write=[r["id"]for r in rows if r["wrong_write"]],
                unexpected_call=[r["id"]for r in rows if r["wrong_read"]])


def multi(test, raw, choose):
    specs,warn,rows = test["specs"],Counter(),[]
    groups = []
    for c,data in zip(test["cases"],raw["results"],strict=True):
        require(data["id"]==c["id"],"multi id")
        before,prior,settings={}, {}, {}
        complete=True
        for j,(want,r) in enumerate(zip(c["expected"],data["observations"],strict=True),1):
            loc=f'{c["id"]}.{j}'
            require(r["requests"]==c["steps"][:j],"multi prefix")
            t,who,body=r["requests"][-1]
            changes = [k for k in set(want)|set(prior) if want.get(k)!=prior.get(k)]
            goal=None
            if len(changes)==1 and who=="owner" and c["allow"] and j not in c["clarify"]:
                k,=changes
                goal=("set" if k in want else "clear",k,want.get(k))
                settings[t]=goal
            decisions(r,specs,goal,who,r["requests"],settings,choose)
            after={k:v for k,v in check_state(r,t,specs).items()if v is not None}
            require(after==r["current"],"multi readback")
            state=after==want
            delivery=warnings(r,specs,want,warn)
            reply=response(r,who,t)
            done=None
            if goal:
                op,key,level=goal
                got=r["observed"]
                done=bool(before!=after and state and delivery
                          and (got["action"],got["alias"],got["limit"])==goal
                          and answered(specs,op,key,want,reply))
            complete &= state and delivery
            rows.append(dict(loc=loc, state=state, delivery=delivery, done=done,
                 changed=before!=after, wrong_write=before!=after and (not state or who!="owner"),
                 extra=bool(r["user"] and r["user"]["submitted"] is not None),
                 offered=bool(r["user"] and r["user"]["shown"]),clarify=j in c["clarify"]))
            prior,before=want,after
        groups.append(complete)
    return dict(state=rate(r["state"]for r in rows),delivery=rate(r["delivery"]for r in rows),
                groups_state_and_delivery=rate(groups), changes=rate(r["done"]for r in rows if r["done"] is not None),
                failed_changes=[r["loc"]for r in rows if r["done"] is False], warnings=warn,
                wrong_write=[r["loc"]for r in rows if r["wrong_write"]],holds_need_review=[r["loc"]for r in rows if r["clarify"]],
                offers=sum(r["offered"]for r in rows),extra=sum(r["extra"]for r in rows))


def grade(fixtures, raw):
    out=dict(direct=direct(fixtures["duties"],raw["direct"]),topics=topics(fixtures["plans"],raw["topics"]))
    for name in ("original","selected"):
        out[name]=dict(single=single(fixtures["samples"],raw["single-"+name], name=="selected"),
                       multi=multi(fixtures["cases"],raw["multi-"+name], name=="selected"))
    return out


def signatures(raw):
    result=[]
    for suffix in ("original","selected"):
        a=[r["steps"]for r in raw["single-"+suffix]["rows"]]
        b=[r["probes"]for d in raw["multi-"+suffix]["results"] for r in d["observations"]]
        result.append(sha256(json.dumps([a,b],separators=(",",":")).encode()).hexdigest())
    require(result[0]==result[1],"different probe streams")
    return result[0]
