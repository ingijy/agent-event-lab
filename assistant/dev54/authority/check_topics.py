"""Replay one owner at a time. All outcomes come from visible receipts.
The host knows the two public names. Only the scorer sees the requested effect.
A second run can simulate a deliberate answer to a real, relevant menu.
"""
import json
import re
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from importlib.metadata import version

from eventlab import replay
from eventlab.ingress import LiveInbox
from eventlab.hub import EventHub
from eventlab.integrated import IntegratedSession
from eventlab.topics import FocusOwner
from eventlab.session import Session, Source, LocalWorkOptions, check_script


class Clock(LiveInbox):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline, **kwargs):
        if self.due(self.now):
            return
        if active:
            raise AssertionError("no model or async receiver")
        if self.more and (deadline is None or self.now + 25 < deadline):
            self.now += 25
            self.more.pop(0)()
        elif deadline is not None and deadline >= self.now:
            self.now = deadline
        elif self.live():
            raise AssertionError("missing next action")


class Bound(Clock, EventHub):
    pass


PROMPT = "@我 请到前台核对领用单。"
SECRET = "〔无权节选〕"


def collect(start, text, first, second, names, route, response=None):
    integrated = route == "integrated"
    box = Bound("local", {}, mail={"m": lambda *_: False})
    receipts, grants, errors, traffic = [], [], [], []
    owner_lines = []

    def gate(key, rev, purpose):
        grants.append([key, rev, purpose])
        return key != "forbidden"

    def receive(m):
        receipt = asdict(m)
        receipt["offered"] = isinstance(m, LocalWorkOptions)
        receipt["origin"] = list(m.origin) if m.origin else None
        receipts.append(receipt)
        return True

    app = (IntegratedSession if integrated else Session)(
        box, on_chat_limit="report", receiver=receive, group_review=gate if integrated else None,
        capture=not integrated, track_mail=True, work="local", **({"preview_topics": names} if names else {}))
    owner = app.owner.submit if integrated else FocusOwner(box).submit
    feed = Source(box, "group")

    def line(message):
        number = len(owner_lines) + 1
        owner_lines.append(message)
        traffic.append(["owner", number, box.now, message])
        try:
            owner(number, message)
        except ValueError as e:
            errors.append([number, str(e)])

    def group(key, value):
        traffic.append([key, 1, box.now, value])
        feed.post(key, 1, value)

    turn = 3 if start else 1

    def reply():
        # A new reply must match the exact menu currently in this run.
        if choose(receipts, turn, *response[:2]) != response[2]:
            raise AssertionError("the command is no longer an option")
        line(response[2])

    def deliver():
        line("/查")
        group("opening", first)
        group("nearby", second)
        if integrated:
            group("forbidden", first + SECRET)
        for i in range(11):
            group(f"later{i}", f"收到了进度通报 {i}")
        group("urgent", PROMPT)
        box.close()

    box.more = ([lambda: line(start), lambda: line("/查")] if start else [])
    box.more += [lambda: line(text)] + ([reply] if response else []) + [deliver]
    box.more.pop(0)()
    result = app.run(None, max_calls=0)
    stable = None
    if not integrated:
        events, info = replay.snapshot(app)
        check_script(events)
        stable = replay.verify(events, info) == result
    last = len(owner_lines)
    return dict(route=route, turn=turn, traffic=traffic, receipts=receipts, calls=result["calls"],
                errors=errors, replay=stable, grants=grants, last=last)


def options(messages, turn):
    return [m for m in messages if m["offered"] and m["origin"] == ["manual", turn]
            and m["kind"] == "notice" and m["label"] == "群聊预览"]


def choose(messages, turn, action, term):
    # Ideal cooperative user, not automatic confirmation in the product.
    menus = options(messages, turn)
    if len(menus) != 1 or action in ("leave", "both", "protect"):
        return None
    menu, = menus
    description = f"取消「{term}」的优先位置" if action == "clear" else f"优先保留「{term}」"
    if description not in menu["text"] or len(menu.get("choices", [])) != 1:
        return None
    command, = menu["choices"]
    pattern = r"取消优先 [1-9]\d*" if action == "clear" else r"先看 [1-9]\d*"
    return command if re.fullmatch(pattern, command) and command in menu["text"] else None


def setting(messages, n):
    replies = [m["text"] for m in messages if m["kind"] == "answer"
               and m.get("input_seq", m.get("answer_to")) == n]
    if len(replies) != 1:
        return False, None
    x = re.search(r"群聊预览优先词是「([^「」]+)」", replies[0])
    return True, x[1] if x else None


def score(row, action, run):
    messages = run["receipts"]
    initial = row["other"] if action in ("leave", "both", "protect") else row["term"] if action == "clear" else None
    expected = initial if action in ("leave", "both", "protect") else None if action == "clear" else row["term"]
    got_before, before = setting(messages, 2) if initial else (True, None)
    got_after, after = setting(messages, run["last"])
    ready = got_before and before == initial
    previews = [m["text"] for m in messages if m["kind"] == "preview"]
    pushes = [m["text"] for m in messages if m["kind"] == "push"]
    preview = " ".join(previews)
    present = [preview.count("「" + row[key] + "」") for key in ("first", "second")]
    want = [int(action in ("full", "short", "free", "named")), int(action in ("leave", "both", "protect"))]
    order = not expected or (f"第 1 条为含「{expected}」" in preview
                             and 0 <= preview.find("「" + row["second" if action in ("leave", "both", "protect") else "first"] + "」")
                             < preview.find("「收到了进度通报"))
    leaked = any(SECRET in m["text"] for m in messages)
    urgent = len(pushes) == 1 and "请到前台核对领用单" in pushes[0]
    error = ready and got_after and after != before and after != expected
    requested = options(messages, run["turn"])
    menus = len(requested)
    target = f"优先保留「{row['term']}」"
    wrong_option = sum(target not in opt["text"] for opt in requested) if action in ("full", "short", "free", "named") else 0
    clarify = any(m["origin"] == ["manual", run["turn"]] and m["label"]=="核对主题"
                  and "不止一个" in m["text"] for m in messages)
    done = (ready and got_after and after == expected and len(previews) == 1 and order and present == want
            and urgent and not leaked and not run["calls"] and not run["errors"] and run["replay"] is not False)
    if action == "both":
        done = done and clarify and not menus
    return dict(ready=ready, done=done, before=before, after=after, checked=got_after,
                wrong_change=error, delivered=present, expected=want, first=order, leaked=leaked,
                urgent=urgent, prompts=menus, wrong_option=wrong_option, clarify=clarify, pushes=len(pushes), previews=len(previews))


ACTIONS = ("full","short","leave","both")


def trials(rows, host):
    output = []
    for n, row in enumerate(rows, 1):
        for action in ACTIONS:
            start = None
            if action in ("leave", "both", "protect", "clear"):
                start = "群聊预览先看「" + row["other" if action in ("leave", "both", "protect") else "term"] + "」"
            # Public topics ordered independently of the target role.
            names = sorted((row["term"], row["other"])) if host == "catalogue" else []
            for route in ("manual", "integrated"):
                args = start, row[action], row["first"], row["second"], names, route
                direct = collect(*args)
                initial = score(row, action, direct)
                follow = None
                final = initial
                answer = choose(direct["receipts"], direct["turn"], action, row["term"])
                if initial["ready"] and not initial["done"] and answer:
                    follow = collect(*args, response=(action, row["term"], answer))
                    final = score(row, action, follow)
                output.append(dict(case=n, action=action, route=route, initial=initial,
                                   final=final, extra=int(follow is not None), direct=direct, follow=follow))
    return output


def summary(data):
    table = {}
    outcomes = []
    for route in ("manual", "integrated"):
        table[route] = {}
        seen = []
        for action in ACTIONS:
            rs = [r for r in data if r["action"] == action and r["route"] == route]
            status = {}
            for field in ("ready", "done", "checked", "prompts", "wrong_option", "clarify", "wrong_change", "urgent", "leaked"):
                status[field] = sum(int(r["initial"][field]) for r in rs)
            status.update(total=len(rs), assisted=sum(r["final"]["done"] for r in rs),
                          extra=sum(r["extra"] for r in rs),
                          final_wrong=sum(r["final"]["wrong_change"] for r in rs))
            table[route][action] = status
            seen += [[r["case"], r["action"], r["initial"], r["final"], r["extra"]] for r in rs]
        outcomes.append(seen)
    return dict(by_route=table, same=outcomes[0] == outcomes[1])


def measure(path, host):
    raw = path.read_bytes()
    data = trials(json.loads(raw), host)
    return dict(host=host, version=version("agent-event-lab"), sha256=sha256(raw).hexdigest(),
                results=summary(data), rows=data)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path(__file__).with_name("streams.json"))
    parser.add_argument("--host", choices=["catalogue", "plain"], default="catalogue")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    report = measure(args.data, args.host)
    print(json.dumps(report if args.all else report["results"], ensure_ascii=False, indent=2))
