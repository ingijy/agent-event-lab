"""Verify a fresh local installation. No download, model server, account or OCR needed."""
from hashlib import sha256
from importlib.metadata import distribution
import json
import re
from runpy import run_path
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
WHEEL = "agent_event_lab-0.4.0.dev51-py3-none-any.whl"
PIN = "669ebabfa7445b9f7f829cb03b3cb696aeaa67a6390070b0ca519d7b7991183f"
CAPTURE_PIN = "7b40802c834f0c54d4a21be5c1ef15c8362fa951116a4dd0abf262c0634791c3"
PINNED = {
    "1": "2ece933d3e9195b478a81fe005d0f88f325632d2d5392486e7c10b213460ed71",
    "2": "069382e4832870d2a338e44c64fa24fad09e3ef40d211ec1a46d52eed0792fb4",
    "3": "d5dd142a66960fc99e714f7ccb88751f44071a0818e4f9714758aa2c5349af78",
    "desk": "e9795276cee4e0f316f2138c674b1268ccdd880d41af0b1c28f0363385e8e856",
    "letter": "083eb52351df6205d4ad595d44880b7e6708f7c5f3262a36ae0bdb05fafceffc",
    "live": "8c3b2629acd03eb7a9e72512a2f9b379c0806e294fa52ad0cb82f4b096bbf4ed",
    "meeting-am": "869949cddafd71ae003f685e74dcd8a0a1dbf9496d5025d2f68c6fc8abc939ca",
    "meeting-pm": "6e54f15cc635028f8604d2beed0487b2398923454a0524199c6cdfb9b7fb7167",
    "once-off": "3e553566a4a7409eb6bd8e3e13eb7d4f23656e2b866db6963b7555631b595e74",
    "once-on": "bf536e52cce37637b274606e5e487d5bb4556d61d7d7e9bda7ed4a30bf63edfd",
    "print-off": "b2c44a9643ae7f6e41e260722d529393b2a7ab897dbe837af145d3b37bddf219",
    "print-on": "1b4808678183c1f9298c8e849e304c383c4ceffa5438af0900aa1412bc266bd9",
    "return/early": "0ea678fdcad0f5695e130f36969746fd38f1e08930999ce6fcfee8ce51b2c349",
    "return/open": "92ed0658e1ebc01699240e7463a3a596a27f6da0c6ad6c2f04a66a1f8e6b20de",
    "routed/early": "13c4a42d171e679c9c29207360d578c55332b90daf743df25b9be074634eac18",
    "routed/open": "58434d8df3733eb0f834c1b01ccd1eca08d195fea9c5c942ccbef0e70ac9a936",
    "shift-off": "640e149529804d449b158946c30428017f6d59cd70e2895b5a9ad3ef5079cfc4",
    "shift-on": "f30eeb64c67215346d130fdbf4c26f67758e0082d22c66fbba7ef224f6105940",
    "stream-off": "8bd9cc8e02a9febfdb1bc68e348a720cf68bf60029ff874fed8dfc57401683dc",
    "stream-on": "23014a7e2bf0c5b09430d25620b6c6a8ed20b1ca09c5e89766caf09c070ae807",
}
RECORDED = tuple(PINNED[str(n)] for n in (1, 2, 3))


def must(test, reason):
    if not test:
        raise ValueError(reason)


def script(path, *args, no_site=False):
    flags = [sys.executable, "-I", "-B"] + (["-S"] if no_site else []) + ["-X", "utf8"]
    call = ["-m", path[3:]] if path.startswith("-m ") else [str(HERE / path)]
    command = [*flags, *call, *map(str, args)]
    proc = subprocess.run(command, cwd=HERE, stdin=subprocess.DEVNULL, capture_output=True,
                          encoding="utf8", timeout=180)
    output = proc.stdout + proc.stderr
    must(proc.returncode == 0, f"{path} 未通过，退出码 {proc.returncode}\n{output[-1500:]}")
    return output


def check_sources():
    import eventlab
    dist = distribution("agent-event-lab")
    must(sys.flags.isolated and __debug__ and dist.version == "0.4.0.dev51"
         and Path(eventlab.__file__).resolve() == dist.locate_file("eventlab/__init__.py").resolve(),
         "请使用 start.py --verify 安装并检查，勿启用 -O")
    package = HERE / WHEEL
    must(sha256(package.read_bytes()).hexdigest() == PIN, "安装包摘要不同")
    source = HERE / "source"
    with ZipFile(package) as z:
        names = [n for n in z.namelist() if n.startswith("eventlab/") and not n.endswith("/")]
        must(len(names) == len(set(names)) == 94, "安装包文件数有变化")
        for name in names:
            must(z.read(name) == (source / name).read_bytes() == dist.locate_file(name).read_bytes(),
                 "源码、安装包和本机安装结果不一致，" + name)
    print("同一版源码、安装包与环境里的 94 件内容相同。", flush=True)


def run_tests():
    for entry, args, count in [("-m unittest", ("discover", "-s", "tests"), 908),
                               ("examples/test_inbox_file.py", (), 10),
                               ("examples/test_catalog.py", (), 6),
                               ("examples/test_feed_formats.py", (), 3),
                               ("envelope/test_direct_mail.py", (), 11),
                               ("envelope/test_literal.py", (), 4),
                               ("envelope/test_desk.py", (), 4),
                               ("readback/test_observe.py", (), 6),
                               ("readback/test_judge18.py", (), 13),
                               ("letter/test_mail_desk.py", (), 14),
                               ("letter/test_live_print.py", (), 6),
                               ("meters/test_check.py", (), 10),
                               ("meters/test_control.py", (), 24),
                               ("meters/test_print_desk.py", (), 4)]:
        out = script(entry, *args)
        must(f"Ran {count} tests" in out and out.rstrip().endswith("OK"), entry + "\n" + out[-1200:])
        print(f"{entry} 通过 {count}/{count} 项。", flush=True)
    print("旧短命令加“暂停所有提醒”两种策略均拒读。相同原话加引号明确查原文，两种策略均读到。")
    print(script("tests/session_receipts.py").rstrip(), flush=True)
    print(script("tests/console_recipe.py").rstrip().splitlines()[-1], flush=True)
    must("Three receiver checks passed" in script("examples/check_costume.py"), "戏服任务接收结果")
    must("会话换模通过" in script("examples/ink_session.py"), "替换回答函数或满槽查询")
    out = script("examples/verify.py")
    must(all(x in out for x in ("[mixed] exit=0","[invalid] exit=1","[forged] exit=1","28.5")), "合成探头管道")
    print("不同接收器、满槽查件、超时和合成探头的三条管道路由均已核对。", flush=True)


def swapped():
    from eventlab.replay import check
    audit = run_path(str(HERE/"check_shift.py"))["check_shift"]
    for on in (False, True):
        name = "shift-on" if on else "shift-off"
        folder = HERE / "runs" / name
        totals, reported = check(folder, PINNED[name])
        must(reported == PINNED[name] and (totals["received"], totals["answers"],
             totals["alerts"], totals["calls"]) == (23,7,4,0), "班次原生核验失败")
        print(audit(folder, allow_once=on), flush=True)
    for path, count in (("test_check_shift.py",4), ("test_shift_input.py",9),
                        ("test_swap_shift.py",7), ("test_shift.py",5)):
        result = script(path)
        must(f"Ran {count} tests" in result and result.rstrip().endswith("OK"),
             path + "\n" + result[-1000:])
        print(f"{path} 通过 {count}/{count} 项。", flush=True)
    bookings = script("examples/bookings.py")
    must("按件通知与批量补读取得相同的五条实收" in bookings and "云厅" not in bookings, "业务改派")
    print(bookings.rstrip(), flush=True)
    out = script("examples/observatory.py")
    must("B17" in out and "C52" in out and "未转交回答器" in out, "更换排班源及回答器")
    print("天文台换源换回答器核对完成。本人粘贴内容只留本机。",flush=True)
    out = script("compare/compare18.py","--test")
    must("27 组通过，共 162 路" in out and "真实模型调用 0" in out, "模拟并发对照")
    print(out.strip(),flush=True)


def recordings():
    from eventlab.replay import check
    for n, (key, alerts, lines) in enumerate(zip(RECORDED, (4, 2, 4), (21, 19, 21), strict=True), 1):
        root = HERE / "runs" / str(n)
        summary, actual = check(root, key)
        context = json.loads((root / "context.json").read_bytes())
        raw = json.loads((root / "observed.json").read_bytes())
        receipts = raw["terminal"]
        must(raw["track_mail"] is (n == 3) and raw["slots"] == (1 if n == 1 else 2)
             and raw["method"] == ("focus" if n == 3 else "rule_first"), "方法和来信跟踪不同")
        must(key == actual and (summary["received"], summary["alerts"], summary["answers"],
             summary["calls"], summary["visible"]) == (189, alerts, 7, 0, lines), "记录总数")
        must(context["ingress"]["complete"] and context["ingress"]["accepted"] == summary["received"]
             and context["machine"]["code"] == (0 if n == 2 else 23), "来源说明与清单不同")
        must(not any("订书钉" in r["text"] or "前台转述" in r["text"] for r in receipts), "静音正文")
        print(f"合成回放 {n} 核对 189 条输入、{lines} 行写出，含 {alerts} 次提醒、7 次答复。")
    keyboard = script("tests/read_keyboard.py", "runs/keys")
    must("复核通过" in keyboard and "已拒绝" in keyboard, "键盘历史复核不符")
    print(keyboard.strip(), flush=True)
    trial = script("-m eventlab.live", "--replay", "examples/turn.jsonl")
    due = ["提醒  集合地点为西门", "答复  集合地点为西门。", "提醒  原集合安排已取消",
           "答复  原集合安排已取消", "答复  已暂停所有提醒。", "提醒  @我 请领取复印纸。",
           "接收 10 拒收 0 提醒 3 模型替身调用 0"]
    must(all(k in trial for k in due) and [trial.index(k) for k in due] == sorted(trial.index(k) for k in due)
         and "档案盒" not in trial and "前台转述" not in trial, "按原时间表重放有变化\n" + trial[-800:])
    print("新开一次终端重放，取消后主动更正，静音中未发来信。")
    for name, correct, wrong in [("a","姚晴","罗辰"), ("b","罗辰","姚晴")]:
        feed = script("-m eventlab.live", "--feed", "inbox", f"examples/mail-{name}.jsonl")
        must(correct in feed and wrong not in feed and "接收 1 拒收 0 提醒 1" in feed, "换来源不对应")
    print("只换输入文件，两次提醒中的收件人随原文改变。", flush=True)
    pair = run_path(str(HERE / "language/pair.py"))
    raw = json.loads((HERE / "language/record.json").read_bytes())
    must(raw["version"] == "0.4.0.dev51" and raw["feed"] == pair["FEED"], "口语材料版本")
    pair["check"](raw["cases"])
    pair["check"]([pair["collect"](m) for m in ("request", "question", "repair")])
    print("用终端重演了漏收、咨询和补输三种情况。‘照常提醒’这句仍未被理解。", flush=True)


def mail():
    from eventlab.replay import check
    for name in ("live", "desk", "letter", "meeting-am", "meeting-pm", "once-off", "once-on"):
        path = HERE / "runs" / ("letters" if name=="letter" else name)
        summary, key = check(path, PINNED[name])
        must(key == PINNED[name] and summary["calls"] == 0, name)
        if name == "letter":
            info = json.loads((path / "observed.json").read_bytes())
            must(info["recipients"] == [[2,False], [3,True], [10,False], [11,True]]
                 and info["owner_reads"] == [6] and info["mail_checks"] ==
                 [["m2", 1, "read", True], ["m4", 1, "push", True]], "原文与收件范围")
        print(name, summary["received"], "条输入，提醒", summary["alerts"], "答复", summary["answers"])
    out = script("letter/mail_desk.py", "--demo")
    must(out.count("彩排在东厅") == 1 and "西厅" not in out and "三楼" not in out
         and "灯光在二楼" in out and out.count("未读取正文") == 3, "普通信或暂停")
    must("只有光谱仪原文的工位变化" in script("lab/try_lab.py"), "换工位")
    must("唯一更正对应 R1" in script("examples/read_changes.py"), "实际追加的面签更正")
    print(script("readback/check_examples.py").strip(), flush=True)
    full = script("busy/busy_inbox.py")
    must(full.count("基本句查对并赶在两者前 2/2") == 2 and full.count("普通件拒读 1/1") == 2
         and full.count("加“一下”查对并赶在两者前 1/1") == 2,
         "后台占用时的收件顺序\n" + full)
    print("\n".join(line for line in full.splitlines() if "基本句查对" in line), flush=True)
    print("两个槽位条件下，“看”和“看一下”都赶在放行前查对。使用本地阻塞替身。")
    groups = json.loads(script("joint/verify.py", "--self-test", "joint/raw-A.jsonl", "joint/raw-B.jsonl",
                               no_site=True))
    must(groups["same_except_python"] == 20 and groups["self_tests_passed"] == 21,
         "釉牌两份记录或反例不同")
    for report in groups["reports"]:
        for label, x in report["groups"].items():
            enabled = label.endswith("开")
            must(x["完整含预览/5"] == x["完整预览单列/5"] == 0
                 and x["期限未变/5"] == 0 and x["普通拒绝/10"] == (3 if enabled else 0)
                 and x["越界写出"] == (0 if enabled else 9), "旧判读出现变化")
    # The original judge needs a literal command echo. Keep its result intact.
    # Independently require the exact received scope and both sides of expiry.
    for source in ("raw-A.jsonl","raw-B.jsonl"):
        rows = (HERE/"joint"/source).read_bytes().splitlines()
        must(len(rows)==20, "合流试验数量")
        for raw in rows:
            timeline=json.loads(raw)["trace"]
            def emitted(at, kind):
                return [e["text"] for e in timeline if e["event"]=="write" and
                        e["kind"]==kind and e["at"]==e["clock"]==at]
            must([e["data"] for e in timeline if e["event"]=="input" and e["source"]=="owner"
                  and e["accepted"]==e["at"]==180] == [["接下来2秒暂停所有提醒"]]
                 and emitted(180,"control")==["规则已生效（至 2180 ms） · 暂停所有提醒"],
                 "控制输入与期限")
            for t, scope in [(2179, "已暂停所有提醒。临时设置到本轮第 2180 毫秒结束。到期后，所有提醒类别已开启。"),
                             (2180, "目前没有暂停，所有提醒类别已开启。")]:
                must(emitted(t,"answer")==[scope+"群聊关注词是「陶托」，仍受当前提醒范围限制。"],
                     "临时设置到期前后")
    print("旧判期限未变 0/5。新版回执用生效范围代替原指令。另核 2179 毫秒仍停，2180 毫秒恢复，各档 5/5。")
    print("釉样 5 场。旧判每组 0/5。开来源核对时无越界写出，10 条普通拒读认出 3 条。关闭时各有 9 次越界。")
    follow = json.loads(script("joint/reread.py", "--self-test", "joint/raw-A.jsonl", "joint/raw-B.jsonl",
                               no_site=True))
    must(follow["self_tests_passed"] == 22 and len(follow["reports"]) == 2
         and all(len(r["groups"]) == 4 and all(x["total"] == x["explicit"] == x["confirmed"] == 10
                  for x in r["groups"].values()) for r in follow["reports"]), "同一批普通问补读")
    print("另看两次普通问的窗口。每组 10/10 答复拒读，不改整场原判。")
    must("同一封原文六次读对" in script("update/phrasing.py"), "说法或限定改变了查阅行为")
    counter = script("update/counter.py")
    must(counter.count("本人收到 更正") == 1 and counter.count("本人收到 提醒") == 2,
         "改派前后收到的更正")
    print("取件改派后，只有来源允许通知旧件失效，才收到更正。")
    routes = json.loads(script("bench/routes.py", "--json"))
    must(routes == json.loads((HERE / "bench/probe.json").read_bytes()) and
         routes["original_lines"] == 377 and routes["replayed_lines"] == 391 and
         not routes["new_model_calls"] and routes["measured_tokens"] is None, "四路请求复核")
    print("查源与换接通过。两档槽位四路 32 场的 170 个请求可复用旧答。换时钟后 377 行变为 391 行，含少打扰多响 6 次。该回放未测用量。",flush=True)


def return_to_normal():
    from eventlab.replay import check
    for mode, digest, count in (
            ("early", PINNED["return/early"], 1),
            ("open", PINNED["return/open"], 2)):
        folder = HERE / "runs/return" / mode
        stats, stamp = check(folder, digest)
        info = json.loads((folder / "observed.json").read_bytes())
        must(stamp == digest and info["allow_once"] and info["owner_reads"] == [4]
             and info["mail_checks"] == [["m1",4,"read",True],["m2",1,"push",True]]
             and tuple(stats[k] for k in ("received","alerts","answers","calls")) == (10,count,4,0),
             "提前结束的回放结果不同")
        bound = HERE / "runs/routed" / mode
        expected = {"early": PINNED["routed/early"],
                    "open": PINNED["routed/open"]}[mode]
        routed, _ = check(bound, expected)
        detail = json.loads((bound / "context.json").read_bytes())
        capture = json.loads((bound / "observed.json").read_bytes())
        keys = detail["mailboxes"]
        must(info["context"] is None and capture["context"] is not None
             and keys == {"m1": ["print","16"], "m2": ["stage","16"]}
             and detail["artificial"] is True
             and detail["checked"] == [keys[k] + [r,p,a] for k,r,p,a in capture["mail_checks"]]
             and info["mail_checks"] == capture["mail_checks"]
             and capture["owner_reads"] == [4]
             and tuple(routed[k] for k in ("received","alerts","answers","calls")) == (10,count,4,0),
             "合成信箱来源映射与查阅记录不一致")
    must("两次都查到叶青" in script("examples/early.py"), "结束临停和全开对照")
    must("中央馆第 8 版已拒推" in script("libraries/libraries.py"), "两馆同号")
    print("折页只查一次，提前散会时保留平时范围只收 1 条，明确全开收 2 条。")
    must("已复跑 32 条操作路径和 4 条漏设对照" in script("practical/meeting/meeting.py", "--check"),
         "会中单查、全开、等到散会之间的选择")
    print("会议对照 32 条常规路径，58/58 应收写出。另 4 条漏设常态的路径多收 6 条。")


def costs():
    must("32 trials, 96 answers" in script("bench/coverage/audit.py","--check",no_site=True), "来源与追问前提醒")
    replay = json.loads(script("bench/replay_session.py", "--bench", "bench", "--json"))
    must(replay["release_reproduced"] and not replay["identical_to_history"]
         and replay["original_lines"] == 210 and replay["replayed_lines"] == 214
         and replay["requests"] == 16 and replay["extra_interrupts"] == 4
         and replay["same_after_label_and_control_mapping"] == 12
         and set(replay["differences"]) == {f"{n}-focus-{s}" for n in (1,2) for s in ("mixed","rush")},
         "旧回放与本版实收差异改变")
    print("重放旧答，16 场中映射后 12 场相同。混合、集中两档合计多响 4 次，已保留误扰。", flush=True)
    votes = script("votes/trace.py", "bench/evidence/s1", "--compare", "bench/evidence/s2", no_site=True)
    a, b, diff = map(json.loads, votes.splitlines())
    must(diff["same_request_items"] == 96 and a["raw"]["target_shown"] == 0
         and b["raw"]["target_shown"] == 1, "逐条投票复算")
    changed = script("change/replay.py")
    must("两种策略均送到应送的 1 条，各多响 3 条" in changed and "漏发 0" in changed, "人数更正实收")
    print("人数从 29 改到 31。两种策略都送到应送的那次，均另响三次。不能自动理解开厅门槛。")
    print("以下仅复算 dev7 历史样例。本版动用模型的账单请看 start.py --measure。", flush=True)
    common = script("bench/common.py","bench",no_site=True)
    guard = json.loads(script("bench/matched.py","bench",no_site=True))
    must(guard["recorded"]["status"] == "matched" and guard["checked_trials"] == 32
         and guard["calls_excluding_warmup"] == [85,85] and "79.9669%" in common
         and guard["synthetic"] == {"same":"matched","wrong_weights":"conflict",
             "wrong_slots":"conflict","other_task":"conflict","no_warmup_evidence":"unknown"},
         "历史试验条件、共同问答或手造反例出现变更")
    print("历史 32 场只用了同一普通问题，输入 81、输出 2。条件推算每场增到 363 时，整体节省会低于八成。")
    report=json.loads(script("bench/recount.py","--json",no_site=True))
    g={(r["slots"],r["scene"],r["method"]):r for r in report["groups"]}
    must(len(g)==60,"复算维度")
    # Keep the scorer's review flags. Match only this sealed recording to the human reread.
    saved={"raw":0,"raw_batch":4,"rule_first":6,"focus":0}
    must(all(g[0,"all",m]["pending"]==n for m,n in saved.items()),"待核条目与本次附注不同")
    reviewed=[(x,x["review"][0]) for s in report["sessions"] for x in s["rows"] if x["review"]]
    must(len(reviewed)==10 and all(len(x["review"])==1 and issue["kind"]=="push"
         and len(issue["extras"])==1 and x["receipts"][issue["extras"][0]]["text"]==
         "@我 夜班已经备份了全部分镜，文件也核对过了，你这边不用再处理。" for x,issue in reviewed),
         "额外提醒原文与人工复读不同")
    print("原评分标出 10 场供复读，合批 4、默认规则 6。核对原文均有一条备份完成的额外提醒。原始标记保留。")
    for m,total,alerts,extra,passed in (("raw",12256,1,0,0),("raw_batch",7902,14,4,0),
                                       ("rule_first",664,28,6,0),("focus",664,28,0,6)):
        x=g[0,"all",m]
        must((x["total"],x["alerts"]["timely"],x["alerts"]["expected"],x["alerts"]["extra"],
              x["answers"]["timely"],x["answers"]["expected"],x["joint"],x["runs"])
             ==(total,alerts,28,extra,24,24,passed,8),"复算差异 "+m)
        print(f"{m:10} {total:5} Token，提醒 {alerts:2}/28，答复 24/24，误弹 {extra}，同场达标 {passed}/8。")
    for scene,n in (("quiet",2),("desk",4),("mixed",17),("rush",25)):
        x=g[0,scene,"focus"]
        print(f"每场 {n:2} 条外部输入，少打扰比逐条节省 {x['vs_raw']:.2%}，比合批节省 {x['vs_batch']:.2%}，达标 {x['joint']}/2。")


def check_day(measurements):
    """Check actual receipt and authority invariants. Never edit the frozen score."""
    inputs = [json.loads(line) for line in (HERE/"readback/day.jsonl").read_bytes().splitlines()]
    settings = {(m,b) for m in ("rule_first","focus") for b in (False,True)}
    must(len(inputs)==6 and len(measurements)==4, "六场四档不全")
    # Known controls: detect verbatim fragments of the originals even if
    # a purported refusal contains the words '未读取正文'. Not a semantic proof.
    bodies = [op[-1] for item in inputs for op in item["events"] if op[1]=="mail"]
    pieces = {x[j:j+4] for x in bodies for j in range(max(1,len(x)-3))}
    for measurement in measurements:
        raw, report = measurement["actual"], measurement["report"]
        method, enabled = raw["method"], raw["allow_once"]
        must(type(enabled) is bool and (method,enabled) in settings, "遗漏或重复档位")
        settings.remove((method,enabled))
        obs=report["observed"]
        must(raw["complete"]==raw["total"]==obs["verified_logs"]==6 and not raw["incomplete"]
             and obs["pushes_from_verified_direct_mail"]==obs["pushes"]==8 and
             not (obs["extra_pushes"] or obs["fixed_replies"] or obs["fallback_calls"]), "来源或收件异常")
        counts=report["by_action"]
        must(sum(report["totals"].values())==82 and not report["totals"]["unverified"]
             and counts["body"]["pass"]==(3 if enabled else 0)
             and counts["body"]["fail"]==(0 if enabled else 3)
             and counts["push"]["pass"]==8, "提醒或单查原件与预期不符")
        warnings=0
        for case,row,origin in zip(report["cases"],raw["rows"],inputs,strict=True):
            must(case["id"]==row["id"]==origin["id"] and len(case["steps"])==len(origin["events"]),
                 "原件与收件编号不符")
            for step in case["steps"]:
                write=step["write"]
                disabled=write=="body" and not enabled
                if write!="no_body" and not disabled:
                    must(step["verdict"]=="pass", "漏收或其他步骤未通过")
                    continue
                allowed=("fail",) if disabled else ("pass","review")
                must(step["verdict"] in allowed and len(step["receipt_indices"])==1,
                     "拒读步骤改变")
                note=row["notes"][step["receipt_indices"][0]-1]
                must(note["kind"]=="answer" and "未读取正文" in note["text"] and
                     not note.get("reference") and not note.get("mail_status")
                     and not any(row["checks"][i-1][-1] for i in step["check_indices"])
                     and not any(token in note["text"] for token in pieces), "核对拒读原件与授权")
                warnings+=int(step["verdict"]=="review")
        score=report["totals"]
        must(warnings==score["review"] and score["fail"]==(0 if enabled else 3), "待核与未达统计不符")
        whole=sum(c["totals"]["pass"]==len(c["steps"]) for c in report["cases"])
        print(method, "单查开" if enabled else "单查关", f"应送 8/8，读到 {counts['body']['pass']}/3。"
              f"原判 {score['pass']}/82，未达 {score['fail']} 步，待复核 {warnings} 步。整场自动通过 {whole}/6。")
    print("仅核对本批拒读的授权、标记与原文字面片段。保留所有待复核和未达，详见 --day。")


def more_receipts():
    from eventlab.replay import check
    for name, allowed in (("print-on", True), ("print-off", False)):
        base = HERE / "runs" / name
        summary, _ = check(base, PINNED[name])
        raw = json.loads((base/"observed.json").read_bytes())
        t = raw["terminal"]
        must(raw["install"]=="0.4.0.dev51" and raw["format"]=="eventlab.local/6"
             and raw["recipients"] == [[2,True],[5,False],[7,False],[10,True]]
             and raw["owner_reads"]==([12] if allowed else [])
             and raw["mail_checks"]==[["m1",1,"push",True],["m1",2,"invalidate",True]]
                + ([["m3",1,"read",True]] if allowed else [])
             and raw["device_status"]==[[3,"open"],[4,"accepted"],[8,"open"],[9,"accepted"]]
             and (summary["received"], summary["answers"], summary["alerts"], summary["calls"],
                  summary["unanswered"], len(t))==(16,7,3,0,0,18), "试印室来源、身份、调用或数量")
        must(t[2]["reference"]==t[4]["reference"]=="R1" and t[4]["label"]=="更正"
             and "8毫升" in t[3]["text"] and "3张" in t[13]["text"]
             and all("西台" not in r["text"] and "仓库" not in r["text"] for r in t)
             and sum("东台" in r["text"] for r in t)==int(allowed)
             and ("东台" if allowed else "未读取正文") in t[9]["text"]
             and "未读取正文" in t[11]["text"] and t[-1]["text"]=="已暂停所有提醒。", name)
    print("同一批信和设备。开启时只读东台，关闭时不读。两次都改正 R1、拒绝追问、可查相纸、仍暂停。",flush=True)
    for name, opt in (("stream-on", True), ("stream-off", False)):
        base = HERE/"runs"/name
        result, _ = check(base, PINNED[name])
        original = json.loads((base/"observed.json").read_bytes())
        sent = [json.loads(row) for row in (base/"events.jsonl").read_bytes().splitlines()]
        last = sent[-1]["at"]
        replies = [r for r in original["terminal"] if r["kind"]=="answer"]
        pushes = [r for r in original["terminal"] if r["kind"]=="push"]
        must(len(sent)==18 and result["answers"]==len(replies)==8 and len(pushes)==3 and
             result["unanswered"]==result["calls"]==0 and original["allow_once"] is opt and
             all(n["printed_ns"] < last*1_000_000 and n["admitted"] < len(sent) for n in replies) and
             "24张" in replies[0]["text"] and "3张" in replies[5]["text"] and
             ("名牌请送到东架" if opt else "未读取正文") in replies[3]["text"] and
             sum("东架" in n["text"] for n in original["terminal"])==int(opt) and
             not any("西架" in n["text"] for n in original["terminal"]) and
             "未读取正文" in replies[4]["text"] and "已失效" in replies[7]["text"] and
             pushes[0]["reference"]==pushes[1]["reference"]=="R1" and pushes[1]["label"]=="更正"
             and "封条" in pushes[2]["text"],name)
        print(f"{name} 单查写完 {replies[3]['printed_ns']/1e6:.1f} ms，末封入队 {last} ms。8/8 个答复先于末封。")
    r = HERE/"meters/recorded"
    x = json.loads((r/"observed.json").read_bytes())
    audit = json.loads(script("meters/check.py", "--compare", "meters/recorded/observed.json", no_site=True))
    must(audit["符合"]==audit["计划场数"]==audit["有记录"]==10 and
         sum(record["attempted"] for record in x["runs"].values())==75
         and sum(len(record["admitted"]) for record in x["runs"].values())==74, "原始读数进线")
    for entry in x["runs"].values():
        mark = entry["replay"]
        must(check(r/mark["directory"],mark["digest"])[0] == entry["summary"],"设备原生回放")
    print("设备 10 场，75 行包含 1 行入口拒绝。74 行进队，收件和磁盘回放均已核查。")
    previous=json.loads((HERE/"busy/results.json").read_bytes())
    current=json.loads(script("busy/busy_meters.py","--json"))
    must(previous["version"]==current["version"]=="0.4.0.dev51" and
         previous["package_sha256"]==current["package_sha256"],"忙时版本不一致")
    latency = run_path(str(HERE/"busy/busy_meters.py"))["useful_receipts"]
    for label, rec in (("保存", previous), ("本次", current)):
        for line in latency(rec["results"]):
            print(label, line)
        cases=rec["results"]
        for slots in (1,2):
            group=[g for g in cases if g["slots"]==slots]
            must(len(group)==len({g["case"] for g in group})==6 and
                 sum(g["original"] for g in group)==3,"忙时输入分配")
            for g in group:
                b=g["before_release"]
                must(0 < b["device"] < b["lookup"] < b["follow"] < b["release"]
                     and g["report"]["alerts"]==2,"插话或放行顺序")
    print("一两个普通回答器均占用，12/12 场在放行前查值、按许可查信或拒读，普通追问均未读。")
    check_day(json.loads(script("readback/day.py","--json")))
    roles=script("change/receipt_checks.py")
    must("68/68，按时收到 46/46" in roles and "末封多 K2.R1" in roles and "整对符合 11/12" in roles,"更正或交办")
    print(roles.strip(),flush=True)


def joint_installed():
    """Reference records retain their original provenance. Run this install against them."""
    folder = HERE / "joint"
    pins = dict(line.split("  ", 1)[::-1] for line in
                (folder / "SHA256SUMS.txt").read_text("utf8").splitlines())
    must(set(pins) == {"run.py", "input.json", "expected.md", "README.md"} and
         all(sha256((folder / n).read_bytes()).hexdigest() == d for n, d in pins.items()),
         "釉样说明或输入摘要不同")
    study = run_path(str(folder / "run.py"))
    data = json.loads((folder / "input.json").read_bytes())
    calls = {}
    for method in study["POLICIES"]:
        for enabled in (False, True):
            for case in data["cases"]:
                trace = []
                stats = study["acquire"](study["plan"](data, case), method, enabled, trace)
                calls[method, enabled, case["id"]] = trace, stats
    must(len(calls) == 20, "缺少釉样运行条件")
    # Compare this installation with a trace captured from exactly this
    # wheel. Then expose every difference from each untouched reference.
    current=json.loads((folder/"installed.json").read_bytes())
    frozen={(r["method"],r["enabled"],r["case"]):(r["trace"],r["stats"]) for r in current["runs"]}
    must(current["wheel"]==PIN and current["input"]==pins["input.json"] and
         len(frozen)==len(current["runs"])==20 and calls==frozen, "本次安装未复现随包的釉样实收")
    for name in ("raw-A.jsonl","raw-B.jsonl"):
        lines=list(map(json.loads,(folder/name).read_bytes().splitlines()))
        older={(r["method"],r["enabled"],r["case"]):(r["trace"],r["stats"]) for r in lines}
        must(len(lines)==len(older)==20 and calls.keys()==older.keys() and
             all(r["input_sha256"]==pins["input.json"] for r in lines), "历史对照版本不同")
        delta=[]
        for key in sorted(older):
            old, previous=older[key]
            new, observed=calls[key]
            must(previous==observed, "历史计数改变")
            for i,(a,b) in enumerate(zip(old,new,strict=True)):
                if a==b:
                    continue
                must(a.get("event")=="write" and a.get("kind")=="answer" and a|{"text":b["text"]}==b,
                     "除答复措辞外还有历史差异")
                delta.append(dict(condition=list(key), index=i, before=a["text"], after=b["text"]))
        must(delta==current["changed"], "与已核对的历史差异不符")
        print(name, "对照 20 组，拒读后多给双词提示", len(delta), "处。其他实收、核验和时序一致。")
    print("本版釉样 20 组逐项一致，旧记录与原失败保留。")


def derived_records():
    """Check the viewer against independent terminal captures, down to each line."""
    def read(path):
        return json.loads((HERE / path).read_bytes())

    def terminal(records):
        return [f'{r["at"]:6} ms  {r["label"]}  {r["text"]}' for r in records]

    html = (HERE / "值班回放.html").read_text("utf8")
    page = json.loads(html.split('id="data">', 1)[1].split("</script>", 1)[0])
    repair, = (x for x in read("language/record.json")["cases"] if x["mode"] == "repair")
    raw = (HERE / "runs/interaction.jsonl").read_bytes().splitlines()
    logs = [
        [s for _, kind, s in map(json.loads, raw) if kind == "终端"],
        [x["text"] for x in read("runs/keys/keyboard.json")["stdout"]],
        [x["line"] for x in repair["rows"] if x["kind"] == "terminal"],
        (HERE / "runs/once-on/终端.txt").read_text("utf8").splitlines(),
        terminal(read("runs/派车收件.json")),
    ]
    for name in ("letters", "return/early", "return/open", "print-on", "shift-on", "shift-off"):
        logs.append(terminal(read(f"runs/{name}/observed.json")["terminal"]))
    must(logs == page["logs"] and len(page["chapters"]) == 12, "回放页与终端逐行记录不同")
    for chapter in page["chapters"]:
        for frame in chapter["frames"]:
            line = logs[chapter["source"]][frame["row"] - 1]
            expect = f'{frame["at"]} ms  {frame["kind"]}  {frame["text"]}'
            must(frame["row"] > 0 and line.lstrip() == expect, "回放页收件或时刻与终端不同")
    keyboard = read("runs/keys/keyboard.json")
    summary = read("runs/keys/summary.json")
    must(summary["trace_sha256"] == sha256((HERE / "runs/keys/keyboard.json").read_bytes()).hexdigest()
         and summary["demo_ms"] == keyboard["demo_ms"], "键盘实录文件或摘要漂移")
    preview = logs[1][30]
    caption, = (x["after"] for x in page["chapters"] if x["tab"] == "取消公告")
    must("群聊本窗口共 " in preview and
         "本窗口共 " + preview.split("群聊本窗口共 ", 1)[1].split("，另有", 1)[0] + "。" in caption,
         "群聊预览数量与实收不同")
    marks = [int(logs[1][n - 1].split()[0]) for n in (26, 28, 30)]
    headline, = (x["lead"] for x in page["chapters"] if x["tab"] == "取消公告")
    subtitle, = (x["text"] for x in read("runs/film/cuts.json") if x.get("op") == "raw")
    doc = (HERE / "runs/README.md").read_text("utf8")
    must("、".join(map(str, marks)) + " 毫秒" in doc and
         all(f"第 {t} 毫秒" in line for line in (headline, subtitle) for t in marks),
         "键盘说明的时刻与实收不同")
    report = (HERE / "bench/coverage/README.md").read_text("utf8")
    matched = read("bench/coverage/result.json")["demo_value_matches"]
    must(len(matched) == 4 and all(f'第 {x["demo_ms"]} 毫秒' in report for x in matched),
         "演示实收与对照说明不同")
    print("回放页逐行对应终端。键盘录屏字幕、实收时刻与说明一致。")


def film():
    folder = HERE / "runs/film"
    audit = json.loads((folder / "audit.json").read_bytes())
    first = json.loads((folder / "installed.json").read_bytes())
    def matches(path, key):
        return sha256(path.read_bytes()).hexdigest() == key
    must(matches(HERE / "值班回放.html", audit["source"]) and first["code"] == 0
         and first["files"] == {WHEEL: PIN, "值班回放.html": audit["source"]}
         and matches(folder / "cuts.json", audit["cuts"])
         and matches(HERE / "值班试用与回放.mp4", audit["video"])
         and len(audit["stills"]) == 25 and sum(x[1] == "input" for x in first["records"]) == 17
         and any(mode == "input" and value == "就这一次，把含有“封面”的邮件原文念一遍。" for _,mode,value in first["records"])
         and sum(mode == "output" and "原文「@我 请在午休前核对封面。」" in value
                 for _,mode,value in first["records"]) == 1
         and "接收 193 拒收 0 提醒 6 替身调用 0" in first["records"][-1][-1], "录屏原件不一致")
    stamps = json.loads((folder / "receipts.json").read_bytes())
    timeline = json.loads((folder / "cuts.json").read_bytes())
    must([row["op"] for row in timeline[4:13]] == ["letter","denial","group","proof","low",
                                                        "allpause","manual","off","reassigned"],
         "录像缺少读件、拒读、其他提醒、总暂停、查设备、关闭对照或改派")
    events = first["records"]
    cues = (("提醒  原集合安排已取消", 0, 0), ("答复  来信提醒已暂停", 0, 1),
            ("答复  来信仍暂停，未读取正文", 0, 2), ("答复  当前没有全部暂停，只提醒直接提到我的消息。", 0, 2),
            ("本机校验退出码", 0, 3))
    must(len(stamps) == len(cues) and len(timeline) == 26 and first["version"] == "0.4.0.dev51",
         "实际响应、字幕数或操作段落不同")
    for i, (part, match, clip) in enumerate(cues):
        times = [t + first["session_start"] for t,k,v in events if k == "output" and part in v]
        must(len(times) > match and
             timeline[clip]["start"] <= times[match] <= stamps[i]["start"] < timeline[clip+1]["start"],
             "解释字幕早于对应的实际写出或跨段")
    must(any(mode == "input" and value == "我开完会了，恢复之前的提醒设置吧"
             for _, mode, value in events), "未实际请求恢复原范围")
    print("录像、回放页和前四段实跑记录的文件关联通过。两次试用分别接收 193 和 209 条。")


def sample_followthrough():
    """Drive the exact reader exercise with stdin. Count writes, never input echo."""
    import re
    doc = (HERE / "更多试用.md").read_text(encoding="utf8")
    exercise, = [s.split("\n"+chr(96)*3,1)[0] for s in doc.split(chr(96)*3+"text\n")[1:]
                 if s.startswith("本人 暂停邮件提醒\n直送 明信片")]
    sentences = exercise.splitlines()
    must(len(sentences)==8 and sentences[-1]=="退出", "自助改口用例不完整")
    for conditional in (False, True):
        actions = sentences.copy()
        if conditional:
            actions[4] = actions[4].replace("本人 ", "本人 如果", 1)
        proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8",
                               str(HERE / "letter/mail_desk.py"), "--stdin", "--allow-once"],
                              input="\n".join(actions)+"\n", cwd=HERE, capture_output=True,
                              encoding="utf8", timeout=25)
        must(proc.returncode==0, "本人操作未走完\n"+proc.stderr[-480:])
        rows=re.findall(r"(?m)^ *\d+ ms  (偏好|提醒|答复)  (.+)$",proc.stdout)
        def issued(label):
            return [v for kind,v in rows if kind==label]
        answers, notices, controls = map(issued, ("答复","提醒","偏好"))
        must(answers and len(answers)==3+conditional and "青柜第七格" in answers[0]
             and "未读取正文" in answers[1] and "第七格" not in "".join(answers[1:])
             and controls and "来信提醒已暂停" in controls[0], "首次单查或追问异常")
        if conditional:
            must(len(controls)==1 and not notices and "没有改设置" in answers[2]
                 and "来信提醒已暂停" in answers[-1], "条件未满足却改变设置")
        else:
            must(len(controls)==2 and "来信提醒已开启" in controls[-1]
                 and len(notices)==1 and "取画改到三楼右侧" in notices[0]
                 and "所有提醒类别已开启" in answers[-1], "恢复后没有收到下一封")
    print("照说明输入，结束后恢复并收到取画提醒。加上“如果”仍静音。两次追问均未再读。")


def sample_pair():
    """Type the public example into the trusted demo. Keep only actual answers."""
    import re
    guide = (HERE/"更多试用.md").read_text("utf8")
    prompt = guide.split("## 两封信都谈同一件事\n",1)[1].split("```text\n",1)[1].split("```",1)[0]
    for allow in (False, True):
        cmd=[sys.executable,"-I","-B","-X","utf8",str(HERE/"letter/mail_desk.py"),"--stdin"]
        run=subprocess.run(cmd+(["--allow-once"] if allow else []), input=prompt,
            cwd=HERE, capture_output=True, encoding="utf8", timeout=25)
        answers = re.findall(r"(?m)^ *\d+ ms  答复  (.+)$",run.stdout)
        must(run.returncode==0 and len(answers)==6 and "同时包含" in answers[0], "双词提示未到")
        for i,answer in enumerate(answers):
            show=i in (1,2) or (i==4 and allow)
            must("W712" not in answer and "竹厅" not in answer and
                (("W71" in answer and "雪厅" in answer) if show else
                 "未读取正文" in answer and "雪厅" not in answer and "W71" not in answer),
                f"双词收件或后续权限异常，第 {i+1} 次答复")
    print("展签同词时不猜。W71 读到雪厅。停提醒后仅允许明确单查，追问未继续读。")


def revised_question():
    output=script("letter/live_print.py","--demo","--math","--allow-once")
    visible=[s for s in output.splitlines() if re.match(r"^\s*\d+ ms  ", s)]
    math=[s for s in visible if "只读答复" in s]
    must(len(math)==1 and "〔提问 3〕" in math[0] and "12 × 11 = 132" in math[0]
         and all("264" not in s.split("ms  ",1)[-1] for s in visible),
         "未得到唯一有效的更正结果")
    changes=[i for i,s in enumerate(visible) if "提问 1 已作废" in s]
    must(len(changes)==1 and changes[0]<visible.index(math[0]) and "已替换或撤销 1 次" in output
         and any("答复" in s and "相纸" in s for s in visible[:changes[0]]) and
         any("答复" in s and "名牌请送到东架" in s for s in visible),
         "插话或单次读取缺少实收")
    print("印刷间单席忙时仍能查相纸。改为 12 × 11 后只交付 132，暂停期间按本人要求读到东架。")


def personal_counts():
    # An unchanged breach alone cannot distinguish "off" from duplicate suppression.
    request = "不够就提醒\n<\n7 10\n8 10\n10 10\n改成多了才提醒\n>\n11 10\n查看\n停用\n查看\n9 10\n12 10\n退出\n"
    result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8",
                             str(HERE / "transfer/relations/try_counts.py"), "--title", "备货",
                             "--first", "已备", "--second", "订单量", "--unit", "件"],
                            cwd=HERE, input=request, encoding="utf8", capture_output=True, timeout=25)
    text = result.stdout
    must(result.returncode == 0 and not result.stderr and "已备 7  订单量 10" in text,
         "更换业务名称和列名")
    received = [line for line in text.splitlines() if line.startswith(("【提醒】","【更正】"))]
    must(len(received) == 4 and all(line.startswith(kind) and token in line
         for line, kind, token in zip(received, ("【提醒】","【更正】") * 2, (" R1"," R1"," R2"," R2"))),
         "提醒、同号更正和重新启用条件")
    blocks = text.split("你 > ")
    for pair, needed in (("7 10", " R1"), ("8 10", "本行没有新收件"),
                         ("10 10", " R1"), ("11 10", " R2"),
                         ("9 10", " R2"), ("12 10", "本行没有新收件")):
        block, = [s for s in blocks if s.startswith(pair + "\n")]
        must(needed in block, "实收时机与来源输入不同")
    must("未启用" in text.split("你 > 查看")[-1].split("你 > 9 10")[0], "停用后查阅")
    print("本人换业务、改方向、停用后更正原号和不发新提醒通过。", flush=True)


def main():
    check_sources()
    usage = script("comparison/verify_live.py", no_site=True)
    must("同版实测复算完成" in usage, "本机实测账单未核实")
    print(usage.strip(), flush=True)
    charged = script("comparison/verify_runs.py", no_site=True)
    must("同版原件核对完成" in charged, "实际收件与请求用量")
    print(charged.strip(), flush=True)
    owner = script("owner/replay_owner.py", "--repeat")
    must("同版换题原件核对通过" in owner, "本人原话、实收和判据")
    print(owner.strip(), flush=True)
    followup = script("owner/new/verify.py", "--repeat")
    must("当版实收重现" in followup, "区分原话和本人追加选择")
    print(followup.strip(), flush=True)
    must("核对通过" in script("trial/desk.py", "--demo"), "同一会话键入和实收")
    must("已关注" in script("trial/one_source.py"), "单一来源")
    must("通过 40/40" in script("trial/source_example.py"), "新来源推送、刷新和回退")
    plan = json.loads(script("pressure/run_pressure.py", "--check"))
    must(plan["external"] == 634 and plan["planned"] == 646, "持续输入计划")
    print("导览台、额外来源和持续输入计划通过。")
    example = json.loads(script("examples/mail_trial.py"))
    must(example["passed"] and example["same"] and example["sdk"]=="0.4.0.dev51", "邮件入口与改派撤权")
    for method in ("notify", "refresh"):
        baseline = example["runs"][method]["kai"]["frames"]
        chain = example["permission_first"][method]["kai"]["frames"]
        must([f["revision"] for f in baseline] == [1, 2, 3, 4]
             and [f["revision"] for f in chain] == [1, 2, 3, 3, 4],
             "权限变化和原件改派时序")
        for route in (baseline, chain):
            first, = route[2]["receipts"]
            stopped, denied = route[-1]["receipts"]
            must(first["mail_status"] == "current" and stopped["mail_status"] == "unavailable"
                 and stopped["reference"] == first["reference"] and denied["kind"] == "notice",
                 "改派应更正原有收件号，查询不可取得停用正文")
        limited, = chain[3]["receipts"]
        must(limited["kind"] == "notice" and limited["input_seq"] == 4
             and "请勿继续" not in limited["text"], "仅撤读权与推送权不应叫人停手")
    seen=script("framework/permission_changes.py")
    log=json.loads((HERE/"framework/permission_changes.json").read_bytes())
    must([json.loads(s)for s in seen.splitlines()]==log and len(log)==4 and
         log[0]["sdk"]=="0.4.0.dev51", "恢复查阅与真实改派")
    print("逐项通知和按组刷新均核了撤权、恢复查看和改派。",flush=True)
    personal_counts()
    count = script("receipts/verify.py")
    must("责任变更和本人操作实收复核完成" in count, "同一安装件实收与旧包复算")
    print(count.strip(), flush=True)
    sample = script("meters/try_warning.py", "--demo")
    must("模型调用 0 次" in sample and "预警 m 撤销" in sample, "个人预警模拟器")
    transfers=script("transfer/verify.py")
    must("换业务实收复核完成" in transfers, "陌生业务的实际收件")
    print(transfers.strip(),flush=True)
    reading = [json.loads(r) for r in script("examples/spot_read.py").splitlines()]
    must(sum("writes" in r for r in reading)==10 and reading[-1]["pushes"]==[],"按来源查数")
    must("服务替身收到 3 次" in script("examples/split_providers.py"),"按用途选择提供方")
    portable=json.loads(script("comparison/portable/run.py","--method","focus","--slots","2"))
    must(portable["runs"]["focus"]["metrics"]["ok"],"同一安装件换流复算")
    print(script("examples/sqlite_resume.py").strip().splitlines()[-1],flush=True)
    print(script("framework/check.py").strip(),flush=True)
    print(script("framework/focus_check.py").strip(),flush=True)
    must("四次核对通过" in script("framework/check_catalogue.py"), "按位置追问与来源入口")
    locations = [json.loads(l) for l in script("framework/check_location.py").splitlines()]
    must([r["case"] for r in locations] ==
         ["normal", "drop_read", "drop_status", "window", "update", "withdraw"],
         "补充位置后核对读数、窗口、授权和版本")
    print("按地点补问、重读新值、撤回与临时撤权已核对。",flush=True)
    must("模型请求 0 次" in script("framework/check_jobs.py"), "本机校验状态与本人插话")
    must("已完成" in script("framework/check_jobs.py","--rerun"),"重跑成功更正旧结果")
    for example in ("check_scope.py","check_refs.py","check_host.py","topic_gate.py",
                    "two_letters.py","check_topic_queue.py","same_name.py"):
        script("framework/"+example)
    print("已核对两种入口的替换与撤销、同件重跑、日历改回、宿主让位、写出许可、同名原文和排队建议。",flush=True)
    sample_followthrough()
    sample_pair()
    revised_question()
    run_tests()
    swapped()
    print(script("poster.py").strip(),flush=True)
    recordings()
    mail()
    proof = HERE / "runs/capture.json"
    must(sha256(proof.read_bytes()).hexdigest() == CAPTURE_PIN, "本版原件绑定")
    record = json.loads(proof.read_bytes())
    checks = run_path(str(HERE / "verify_derivatives.py"))
    counts = checks["verify_derivatives"](HERE, PINNED, run_path(str(HERE / "envelope/desk.py"))["audit"])
    checks["verify_keyboard_binding"](HERE, version=distribution("agent-event-lab").version,
                                       wheel_sha256=PIN, binding=record)
    must(record["checker"] == sha256((HERE / "验安装.py").read_bytes()).hexdigest(), "安装检查版本")
    must(all(sha256((HERE/k).read_bytes()).hexdigest() == d for k,d in record["files"].items()),
         "本次采集的原件或生成脚本已变")
    must(set(counts) == {"live","once-on","once-off","desk"} and all(counts.values()), "实收缺失")
    print("安装件、键盘、追加交互、单查开关与派车逐条核对通过。", counts, flush=True)
    delivered = script("check_delivery.py")
    must("实际收件与更正复核完成" in delivered, "用户实际收件")
    print(delivered.strip(), flush=True)
    return_to_normal()
    more_receipts()
    costs()
    film()
    joint_installed()
    derived_records()
    print("检查完成。上面保留了未通过的业务案例，不代表正式验收。")


if __name__ == "__main__":
    main()
