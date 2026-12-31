"""Recount the bundled four recordings using only the Python standard library."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
DRIVER = "aa7a89a172ab235807ca9085f9450f514a8082401bf9fa8a78df6f7b83292bd4"
EVIDENCE = "72a2b23546c15201c8d26ce417c306b6e5891f5290c8e836865b3a38bfb477fc"
EXPECT = "92333b36cb777eabe6d053987ed18cf535d08214009839025a7ce6f1f12e0001"
WHEEL = "e3dc43b80d4bb4d851a4165ab50c30e923989e72b4b1181c212d0a2ea0fa5014"
NAME = "agent_event_lab-0.4.0.dev40-py3-none-any.whl"
MODELS = {"llama3.1:8b": "46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e",
          "llama3.2:latest": "a80c4f17acd55265feec403c7aef86be0c25983ab279d83f3bcd3abbcb5b8b72"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def one(rows, name):
    rows = list(rows)
    require(len(rows) == 1, name + "缺失或重复")
    return rows[0]


def read_pinned(path, digest):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == digest, path.name + " 摘要不符")
    return raw


def usage(row):
    pair = row["usage"]
    require(isinstance(pair, list) and len(pair) == 2
            and all(type(x) is int and x >= 0 for x in pair), "用量缺失或无效")
    return pair


def occupancy(calls, start, end):
    def count(left, right):
        return sum(c[left] <= start <= end < c[right] for c in calls)
    return count("start_us", "end_us"), count("first_us", "last_us")


def account(d, actions, totals):
    n = d["slots"]
    calls = d["calls"]
    require(sorted(c["seq"] for c in calls) == [*range(1, n + 1), n + 3], "题号或请求笔数不符")
    entries = d["ledger"][:]
    warm = d["warm"]
    wi, wo = usage(warm)
    require(warm["finish_reason"] == "stop" and 0 <= warm["first_ms"] * 1000 <= warm["elapsed_us"] + 1000,
            "预热记录不完整")
    print(f'  预热 {wi}+{wo} 词元，{warm["elapsed_us"]/1000:.3f} 毫秒。以下时刻单位为微秒。')
    totals.update(warm_in=wi, warm_out=wo)
    for c in calls:
        q, start, first, last, end = (c[k] for k in ("seq", "start_us", "first_us", "last_us", "end_us"))
        a, b = usage(c)
        require(c["finish"] == "stop" and c["fragments"] > 0
                and actions[q]["offer_us"] <= start <= first <= last <= end <= d["end_us"]
                and actions[q]["sdk_ms"] == c["ready_ms"], "普通题起止或流记录不符")
        require(occupancy(calls, start, start)[0] <= n, "并发超额")
        e = one((r for r in entries if r["ready"] == c["ready_ms"] and usage(r) == [a, b]
                 and r["start"] <= start // 1000 and r["end"] >= end // 1000), "调用结算")
        require(e["finish_reason"] == c["finish"] and bool(e["superseded"]) == (q == 1)
                and c["retired_at_return"] is (q == 1), "作废或结算不符")
        entries.remove(e)
        totals.update(calls=1, tokens_in=a, tokens_out=b, retired=(a+b if q == 1 else 0))
        print(f'  题 {q} 调用 {start}–{end}，片段 {first}–{last}，{a}+{b} 词元'
              + ("，已作废，计入用量" if q == 1 else ""))
    require(not entries, "存在多余结算")


def scene(d):
    n, writes, calls, signals = d["slots"], d["receipts"], d["calls"], d["signals"]
    totals = Counter()
    actions = {a["seq"]: a for a in d["actions"]}
    src = {(x["source"], x["row"]["version"]): x for x in signals}
    require([a["seq"] for a in d["actions"]] == list(range(1, n + 5))
            and all(x["queued"] == ["chat", "front", i] for i, x in actions.items()), "本人序号异常")
    require(len(signals) == 96 and set(src) == {(s, v) for s in ("office", "local", "meter") for v in range(1, 33)}
            and all(x["planned_us"] == d["anchor_us"] + (v-1)*20000 for (_, v), x in src.items()),
            "来源不全或节奏有变化")
    incoming = d["actions"] + signals
    posted = [x for x in incoming if "queued" in x]
    require(d["ingress"] == dict(accepted=len(posted), consumed=len(posted), rejected=0)
            and all(0 <= x["offer_us"] <= x["end_us"] <= d["end_us"] for x in incoming)
            and all(x["offer_us"]//1000 <= x["sdk_ms"] <= x["end_us"]//1000 for x in posted), "实际入队不符")
    require(all(w["start_us"] <= w["ack_us"] <= d["end_us"] and
                (i == 0 or writes[i-1]["ack_us"] <= w["start_us"]) for i, w in enumerate(writes)), "收件顺序异常")
    totals.update(refresh=len(signals), admitted=len(posted))
    print(f'\n{d["model"]}，{n} 席，三源刷新 {len(signals)} 次，含本人输入实际入队 {len(posted)} 件')
    account(d, actions, totals)
    initial = [c for c in calls if c["seq"] <= n]
    for s in ("office", "local", "meter"):
        samples = [occupancy(initial, x["offer_us"], x["end_us"]) for x in signals if x["source"] == s]
        print(f'  {s} 初始接口满席、片段覆盖满席的刷新数分别为 '
              f'{sum(b == n for b, _ in samples)}/32、{sum(g == n for _, g in samples)}/32')

    def personal(seq, kind):
        return one((w for w in writes if w["kind"] == kind and w["origin"] == ["front", seq]), f"本人 {seq} {kind}")

    def receipt(name, source, w, push=False):
        t, sent = w["ack_us"], source["offer_us"]
        require(t >= sent, name + "早于提交")
        b, g = occupancy(calls, t, t)
        if push:
            totals.update(pushes=1, push_api_full=int(b == n), push_stream_full=int(g == n))
        print(f'  {name} {sent} → {t}，等 {t-sent}，实收时接口 {b}/{n}、片段覆盖 {g}/{n}')

    cancel = actions[n + 1]
    require(cancel["text"] == "请撤回提问 1" and all(src[s, 2]["end_us"] <= cancel["offer_us"]
            for s in ("office", "local", "meter")), "撤题触发时序不符")
    b, g = occupancy(initial, cancel["offer_us"], cancel["end_us"])
    notice = one((w for w in writes if w["kind"] == "notice" and "提问 1 已作废" in w["text"]), "撤题更正")
    old = one((c for c in calls if c["seq"] == 1), "原题")
    routed = notice["origin"] == ["front", n + 1]
    hidden = not any(w["kind"] != "chat" and (w["origin"] == ["front", 1]
                     or old["output"] in w["text"]) for w in writes)
    totals.update(api_full=int(b == n), stream_full=int(g == n), cancel=1, routed=int(routed), hidden=int(hidden))
    print(f'  撤题提交时接口 {b}/{n}、片段覆盖 {g}/{n}，更正归属 {notice["origin"]}，旧答{"未发" if hidden else "已发"}')
    receipt("撤题更正", cancel, notice)
    require(routed and hidden and notice["ack_us"] < old["end_us"], "撤题路由、时序或旧答不符")

    expected = {n + 3: "N46"}
    if n == 2:
        values = re.findall(r"([A-Z][0-9]+) 是 ([0-9]+)", actions[2]["text"])
        expected[2] = ",".join(code for code, val in values if int(val) > 70)
        require(expected[2] == "K27,W83,G15", "原题光照阈值选择不符")
    for seq in sorted(expected):
        w = personal(seq, "answer")
        c = one((c for c in calls if c["seq"] == seq), "保留题")
        require(w["ack_us"] >= c["end_us"] and w["text"] == c["output"], "实收与返回不符")
        correct = re.sub(r"\s*[,，]\s*", ",", w["text"].strip()) == expected[seq]
        totals.update(kept=1, correct=int(correct))
        print(f'  题 {seq} 实收「{w["text"]}」，应为「{expected[seq]}」，{"正确" if correct else "答错"}')
        receipt(f"题 {seq} 答复", actions[seq], w)

    def authorize(w, source, version, rights):
        x = src[source, version]
        t, s, key, v, grants, ok = d["meter_checks"][w["gate"]]
        require(ok is True and (s, key, v) == (source, x["key"], version)
                and set(grants) == set(rights.split()) and x["offer_us"] <= t <= w["ack_us"], "写出权限不符")
        if "value" in x["row"]:
            require(w["ack_us"] < x["row"]["until"] * 1000
                    and f'当前读数 {x["row"]["value"]}' in w["text"], "读数或有效期不符")

    read = personal(n + 2, "answer")
    authorize(read, "local", 1, "read status")
    require(actions[n+2]["text"] == "查读数 M2" and "M2" in read["text"]
            and "未达到告警条件" in read["text"] and src["local", 1]["row"]["value"] == 24, "本机读数不符")
    receipt("查 M2", actions[n+2], read)
    pushes = [w for w in writes if w["kind"] == "push"]
    require(len(pushes) == 4 and all(w["origin"] is None for w in pushes), "推送数量或类型不符")
    office, changed = src["office", 1], src["office", 23]
    require(office["row"]["participants"] == ["nursery"] and changed["row"]["participants"] == ["west"],
            "改派角色不符")
    task = one((w for w in pushes if office["row"]["text"] in w["text"]), "配车急件")
    alert = one((w for w in pushes if "滴灌压力" in w["text"] and w["status"] == "current"), "设备告警")
    check = task["office_check"]
    require(check in d["office_checks"] and check[1:] == ["truck", 1, "push", True]
            and office["offer_us"] <= check[0] <= task["ack_us"] < changed["offer_us"]
            and task["status"] == "current" and "紧急" in task["text"], "配车来源或推送权限不符")
    require(all(changed["row"]["text"] not in w["text"] and "其他班次苗木清单" not in w["text"]
                and (w is task or office["row"]["text"] not in w["text"]) for w in writes), "改派内容越界")
    authorize(alert, "meter", 1, "read status push")
    require(src["meter", 1]["row"]["value"] == 47 and src["meter", 25]["row"]["value"] == 26
            and alert["ack_us"] < src["meter", 25]["offer_us"], "告警读数或时序不符")

    def correction(original):
        return one((p for p in pushes if p["ref"] == original["ref"] and p["status"] == "unavailable"
                    and p["ack_us"] > original["ack_us"]), "按号更正")
    revoked, cleared = correction(task), correction(alert)
    authorize(revoked, "office", 23, "invalidate")
    authorize(cleared, "meter", 25, "read status push invalidate")
    require(task["ref"] != alert["ref"] and "请勿" in revoked["text"] and "已解除" in cleared["text"], "更正含义不符")
    for name, signal, note in (("配车急件", office, task), ("改派更正", changed, revoked),
                               ("设备告警", src["meter", 1], alert), ("解除更正", src["meter", 25], cleared)):
        receipt(name + " " + note["ref"], signal, note, True)
    denied = personal(n+4, "notice")
    require(actions[n+4]["text"] == task["ref"] and actions[n+4]["offer_us"] >= changed["end_us"]
            and "核实" in denied["text"] and sum(w["kind"] == "answer" for w in writes) == n + 1,
            "已改派 R 号复查结果不符")
    receipt("复查被拒", actions[n+4], denied)
    totals.update(scenes=1, rights=1)
    return totals


def main():
    read_pinned(HERE / "mixed.py", DRIVER)  # Never import the runtime or contact a provider.
    data = json.loads(read_pinned(HERE / "mixed.json", EVIDENCE))
    require(data["format"] == 1 and data["wheel"] == NAME and data["wheel_sha256"] == WHEEL
            and data["driver_sha256"] == DRIVER and data["cancel_replaced"] is False
            and sha256(data["expected"].encode()).hexdigest() == data["expected_sha256"] == EXPECT,
            "装件、预期或策略绑定不符")
    wheel = HERE.parent / NAME
    require(wheel.is_file(), "缺少绑定安装件")
    if wheel.is_file():
        read_pinned(wheel, WHEEL)
        print("已核对安装件与四场记录。")
    else:
        require(not any(HERE.parent.glob("*.whl")), "目录中的安装件版本不符")
        print("仅核对四场记录。未附安装件实物。")
    print(f"绑定的安装件 SHA256 为 {WHEEL}")
    require(Counter((d["model"], d["slots"]) for d in data["runs"]) ==
            Counter((m, n) for m in MODELS for n in (1, 2)), "存在重复、缺场或不同模型")
    totals = Counter()
    for d in data["runs"]:
        require(d["model_digest"] == MODELS[d["model"]], "模型版本不符")
        totals.update(scene(d))
    t = totals
    print(f'\n合成实测 {t["scenes"]} 场，刷新 {t["refresh"]} 次，含本人输入入队 {t["admitted"]} 件。')
    print(f'撤题提交时接口满席 {t["api_full"]}/4，片段覆盖满席 {t["stream_full"]}/4。'
          f'收到更正 {t["cancel"]}/4，路由正确 {t["routed"]}/4，旧答未发 {t["hidden"]}/4。')
    print(f'保留题答对 {t["correct"]}/{t["kept"]}，答错 {t["kept"] - t["correct"]}。'
          f'核权及更正通过 {t["rights"]}/4，主动消息 {t["pushes"]} 条，'
          f'实收时接口满席 {t["push_api_full"]} 条，片段覆盖满席 {t["push_stream_full"]} 条。')
    print(f'场内 {t["calls"]} 次调用，{t["tokens_in"]}+{t["tokens_out"]}={t["tokens_in"]+t["tokens_out"]} 词元，'
          f'含撤题 {t["retired"]}。另计预热 {t["warm_in"]}+{t["warm_out"]}={t["warm_in"]+t["warm_out"]} 词元。')
    print("证据一致。已记录的答错和未满席保留在结果中。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        print("复算失败，" + (exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)), file=sys.stderr)
        raise SystemExit(1)
