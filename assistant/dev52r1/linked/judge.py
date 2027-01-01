"""Grade the confirmed receiver, not the source's decision or a hidden queue."""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import argparse
import json
import re

REF = re.compile(r"R[1-9][0-9]*")


def read(path):
    return json.loads(Path(path).read_bytes())


def summary(scenarios, truth, observed):
    if set(observed["runs"]) != {s["id"] for s in scenarios} or set(observed["runs"]) != set(truth):
        raise ValueError("Different scenario IDs")
    result = {}
    counts = Counter()
    for scene in scenarios:
        key = scene["id"]
        row = observed["runs"][key]
        if row["calls"] != 0:
            raise ValueError("This exercise does not authorize model use")
        record = check(scene["steps"], truth[key], row["receipts"], observed["tick_ms"])
        result[key] = record
        counts.update(record["counts"])
    return dict(totals=dict(counts), cases=result)


def check(steps, wanted, receipts, interval):
    """Resolve stable keys only after a user-visible line and a unique original.

    A current line with a previous number is one replacement. Never give it
    credit as a second, body-free retirement. A single body-free line may
    retire several prior numbers. A repeated delivery is observable even if
    a later step eventually makes the last instruction correct.
    """
    if not steps or len(steps) != len(wanted) or type(interval) is not int or interval <= 0:
        raise ValueError("Invalid steps")
    counts = Counter(stories=1, steps=len(steps), ok_steps=0, show=0, retire=0,
                     originals=0, changed=0, controls=0, writes=0, pushes=0,
                     missed=0, missed_retire=0, extra=0, extra_retire=0,
                     repeat=0, wrong_link=0, stale_steps=0, bad_control=0,
                     stale_while_paused=0, stale_without_grant=0, stale_actionable=0)
    failed, stale = [], []
    bucket = defaultdict(list)
    last = 0
    for message in receipts:
        t = message["written"]
        if type(t) is not int or t < last or not 0 <= t < len(steps) * interval:
            raise ValueError("A receipt is out of range or out of order")
        last = t
        bucket[t // interval].append(message)
    used, live, shown, refs, owners, history = set(), {}, {}, {}, {}, set()
    paused = False
    structured = "type" in steps[0]
    for i, (row, need) in enumerate(zip(steps, wanted)):
        if set(need) != {"show", "retire"} or any(type(x) is not list for x in need.values()):
            raise ValueError("Expected show and retire lists for each step")
        why, appeared, retired = [], [], []
        control = row.get("op") in ("pause", "resume")
        if structured:
            if row["type"] == "job":
                key = row["id"]
                if key not in live or row["version"] > live[key]["version"]:
                    live[key] = row
            elif row["type"] == "roster":
                post = (row["scope"], row["role"])
                if post not in owners or row["version"] > owners[post]["version"]:
                    owners[post] = row
            else:
                raise ValueError("Unexpected record")
        elif control:
            paused = row["op"] == "pause"
        else:
            key = row["source"] + "." + row["key"]
            live[key] = row

        def assigned(k):
            item = live[k]
            if not structured:
                return item["to"] == "me"
            post = (item["scope"], item["role"])
            return item["open"] and owners.get(post, {}).get("holder") == "me"

        expected = need["show"]
        withdrawn = need["retire"]
        if not set(expected + withdrawn) <= set(live):
            raise ValueError("Expected key has not appeared yet")
        if len(set(expected + withdrawn)) != len(expected + withdrawn):
            raise ValueError("Multiple requirements for one key in the same step")
        counts.update(show=len(expected), retire=len(withdrawn), controls=int(control))
        for rec in live.values():
            if rec.get("text"):
                history.add(rec["text"])
        confirmed = 0
        new_refs = []
        for message in bucket[i]:
            counts["writes"] += 1
            body = message["text"]
            if message["kind"] != "push" and any(t in body for t in history):
                why.append("body_in_user_control")
            if message["kind"] == "chat":
                if not control:
                    why.append("unexpected_echo")
                continue
            if message["kind"] != "push":
                tag = "暂停" if paused else "开启"
                if (control and message.get("input_seq") == i + 1 and message.get("owner_key") == "manual"
                        and message["kind"] in ("notice", "control") and tag in body):
                    confirmed += 1
                else:
                    why.append("unexpected_answer")
                continue
            counts["pushes"] += 1
            ref = message.get("reference")
            status = message.get("mail_status")
            if ref and status == "current":
                if not REF.fullmatch(ref) or ref in used or ref not in REF.findall(body):
                    why.append("invalid_number")
                    continue
                used.add(ref)
                # Do not consult the expected list to choose an interpretation.
                matches = [k for k, item in live.items() if item["text"] and item["text"] in body]
                if len(matches) != 1:
                    why.append("ambiguous_or_wrong_body")
                    counts["extra"] += 1
                    continue
                k = matches[0]
                appeared.append(k)
                new_refs.append([k, ref])
                counts["originals"] += 1
                previous = message.get("previous")
                old = shown.get(k)
                if old and old[1] == live[k]["text"]:
                    counts["repeat"] += 1
                    why.append("duplicate")
                if old and old[1] != live[k]["text"]:
                    counts["changed"] += 1
                valid_previous = old[0] if old and live[k].get("invalidate", True) else None
                if previous != valid_previous or previous and previous not in REF.findall(body):
                    counts["wrong_link"] += 1
                    why.append("replacement_link")
                if not assigned(k) or paused:
                    why.append("not_currently_assigned_or_paused")
                if old:
                    refs.pop(old[0], None)
                shown[k] = (ref, live[k]["text"])
                refs[ref] = k
            elif status == "unavailable" or message.get("references"):
                retired_refs = message.get("references", [ref])
                if set(retired_refs) != set(REF.findall(body)):
                    why.append("misleading_retirement")
                if any(t in body for t in history):
                    why.append("body_in_correction")
                for old in retired_refs:
                    k = refs.pop(old, None)
                    if k is None or old not in REF.findall(body):
                        why.append("unknown_retirement")
                        counts["extra_retire"] += 1
                        continue
                    if not live[k].get("invalidate", True) or paused:
                        why.append("invalid_retirement")
                    retired.append(k)
                    del shown[k]
            else:
                why.append("unknown_write")
                counts["extra"] += 1
        if confirmed != int(control):
            counts["bad_control"] += 1
            why.append("control")
        for target, actual, lack, extra in ((expected, appeared, "missed", "extra"),
                                            (withdrawn, retired, "missed_retire", "extra_retire")):
            missing = list((Counter(target)-Counter(actual)).elements())
            surplus = list((Counter(actual)-Counter(target)).elements())
            counts[lack] += len(missing)
            counts[extra] += len(surplus)
            why.extend([lack] * len(missing) + [extra] * len(surplus))
        uncertain = [k for k, (_, text) in shown.items() if not assigned(k) or text != live[k]["text"]]
        if uncertain:
            counts["stale_steps"] += 1
            if paused:
                counts["stale_while_paused"] += 1
            elif any(live[k].get("invalidate", True) for k in uncertain):
                counts["stale_actionable"] += 1
            else:
                counts["stale_without_grant"] += 1
            stale.append(dict(step=i+1, paused=paused, still_visible=sorted(uncertain),
                              no_invalidation_right=sorted(k for k in uncertain if not live[k].get("invalidate", True))))
        if why:
            failed.append(dict(step=i+1, reasons=why, wanted=need, seen=new_refs, retire=retired))
        else:
            counts["ok_steps"] += 1
    counts["complete"] = int(not failed)
    counts["without_stale"] = int(not stale)
    return dict(counts=dict(counts), failures=failed, stale=stale)


def judge(inputs, answers, record):
    result = read(record)
    if result["input"] != sha256(Path(inputs).read_bytes()).hexdigest():
        raise ValueError("Receipts belong to a different input")
    return summary(read(inputs), read(answers), result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    for name in ("input", "answers", "record"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(judge(args.input, args.answers, args.record), ensure_ascii=False, indent=2))
