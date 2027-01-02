"""An installed, local harness. Replace its JSON facts without writing Python.

This is a trusted synthetic demonstration. The application owns its policy
and its single keyboard. Only the keyboard can invoke OwnerInput.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import RLock
from importlib.metadata import version
import json
from pathlib import Path
import re
import sys

from eventlab import replay
from eventlab.hub import EventHub, Feed, Watch
from eventlab.model import LocalModel
from eventlab.session import ReplyMessage
from eventlab.topics import FocusOwner, FocusSession

BASE = Path(__file__).resolve().parent
HELP = """当前只试用合成记录，未连接个人账号。每次启动都是新会话。
输入 查看待办、上一条 或屏幕上的 R 号。用 查待办 关键词 找一项，也可以按自己的习惯问。
输入 查来信 关键词（如 查来信 灯箱）或 回查来信 R1 核对有权查阅的直送来信和知会副本。
输入 监测设置 查看公开设置，输入 条件 M1 按当前权限单查条件。输入 下一批 送入下一批原始记录。输入 只提醒急事、撤销事项设置 或 事项设置 调整提醒。
输入 关注 来源「原词」 或 取消关注 来源「原词」。输入 查看关注、关注设置、撤销关注操作 或已收到的 F 号。
提议只在当前入口下一句有效，限一分钟。按原提示选词、采用、追加或替换。确认前请核对实际作用。
可直接说 接下来5分钟暂停邮件提醒，或用 /查 核对期限。暂停邮件后普通查信也会暂停。
输入 /停、/开、/查 管理全局范围。输入 帮助 重读提示，退出 结束。
只有键盘可以代表本人操作。不要把外部消息或私人信息传入标准输入。"""


def unique(pairs):
    value=dict(pairs)
    if len(value)!=len(pairs):
        raise ValueError("数据里有重复字段")
    return value


def _check_readings(data, present):
    """Only a finite file can prove a key never appears. Never infer or rewrite it."""
    if "readings" not in data:
        return
    from eventlab.reading_intent import _parts
    points, names = {}, {}
    if not isinstance(data["readings"], list):
        raise ValueError("--data readings 请用数组，每项依次填写来源、件号、公开名称")
    for i, entry in enumerate(data["readings"]):
        path = f"--data readings[{i}]"
        if not isinstance(entry, list) or len(entry) != 3:
            raise ValueError(f"{path} 请用三项数组，依次填写来源、件号、公开名称")
        source, key, caption = entry
        if not isinstance(source, str) or source not in data["feeds"] or source not in data["watches"]:
            raise ValueError(f"{path}[0] 请在 feeds 和 watches 登记完全相同的来源")
        keys = present.get(source, set())
        if key is None and len(keys) > 1:
            raise ValueError(f"{path}[1] 该来源有多个件号，请将 null 改为指定行的 key")
        if not keys or key is not None and (not isinstance(key, str) or key not in keys):
            raise ValueError(f"{path}[1] 找不到对应记录。请逐字核对 batches[*][*] 的 source 和 key，或补入该行")
        ref = source, next(iter(keys)) if key is None else key
        if ref in points:
            raise ValueError(f"{path} 与 readings[{points[ref]}] 指向同一测点，请只保留一项")
        if (not isinstance(caption, str) or not 1 <= len(caption) <= 128 or not caption.isprintable()
                or caption != caption.strip() or re.fullmatch(r"[Mm]?[1-9][0-9]*", caption)):
            raise ValueError(f"{path}[2] 请填 1 到 128 字的单行公开名称，去掉首尾空格并避开测点编号")
        # Use the owner's parser only to reject collisions, never to resolve a key.
        label = _parts(caption)
        if label in names:
            raise ValueError(f"{path}[2] 与 readings[{names[label]}][2] 的名称和单位无法区分，请加地点或设备名")
        points[ref], names[label] = i, i


def _duty_name(data):
    if "duties" not in data:
        return None
    name = data["duties"]
    if (not isinstance(name, str) or not re.fullmatch("[a-z0-9_-]{1,64}", name)
            or name in data["feeds"] or name in data["watches"]):
        raise ValueError("duties 请用独立的来源代号，不能和 feeds、watches 重名")
    return name


def _duty_row(event, where):
    """These two envelopes belong to the trusted fixture, never to a remote sender."""
    if not isinstance(event, dict) or not ({"job", "roster"} & event.keys()):
        return None
    if len(event) != 1:
        raise ValueError(f"{where} 每条只放 job 或 roster，不能混入其他输入")
    kind, row = next(iter(event.items()))
    fields = {"scope", "role", "version"} | ({"key", "text", "state"} if kind == "job" else {"holder"})
    if not isinstance(row, dict) or set(row) != fields:
        raise ValueError(f"{where}.{kind} 请只填写 " + "、".join(sorted(fields)))
    if type(row["version"]) is not int or not 0 < row["version"] < 2**63:
        raise ValueError(f"{where}.{kind}.version 请用正整数")
    for field in ("scope", "role", "holder"):
        if field == "holder" and row.get(field) is None:
            continue
        value = row[field]
        if (not isinstance(value, str) or not 1 <= len(value) <= 128
                or not value.isprintable() or value != value.strip()):
            raise ValueError(f"{where}.{kind}.{field} 请用 1 到 128 字的单行名称，去掉首尾空格")
    if kind == "job":
        text = row["text"]
        if not isinstance(row["key"], str) or not re.fullmatch("[a-z0-9_-]{1,64}", row["key"]):
            raise ValueError(f"{where}.job.key 限 1 到 64 个小写字母、数字、下划线或短横线")
        if row["state"] not in ("open", "done", "cancelled", "unverified"):
            raise ValueError(f"{where}.job.state 请用 open、done、cancelled 或 unverified")
        if (not isinstance(text, str) or len(text) > 2000 or text and not text.isprintable()
                or row["state"] == "open" and not text.strip()):
            raise ValueError(f"{where}.job.text 请用至多 2000 字的单行正文，开放事项不能为空")
    return kind, row


def load(path):
    if not path.is_file() or path.stat().st_size>1_000_000:
        raise ValueError("请选择至多 1 MB 的本机合成 JSON 文件")
    data=json.loads(path.read_text("utf-8-sig"),object_pairs_hook=unique)
    if not isinstance(data,dict) or set(data)-{"labels","device_watches","readings","duties"}!={"person","feeds","watches","lead_ms","batches"}:
        raise ValueError("请按 sample.json 的结构提供合成数据")
    if not isinstance(data["feeds"],dict) or not isinstance(data["watches"],dict):
        raise ValueError("feeds 和 watches 需要使用对象")
    duty_name = _duty_name(data)
    batches=data["batches"]
    if not isinstance(batches,list) or not batches or len(batches)>100:
        raise ValueError("合成记录须有 1 到 100 批")
    present = {}
    for i, batch in enumerate(batches):
        if not isinstance(batch,list) or not 1<=len(batch)<=64:
            raise ValueError("每批 1 到 64 条")
        keys=set()
        for j, row in enumerate(batch):
            path_hint = f"--data batches[{i}][{j}]"
            if _duty_row(row, path_hint):
                if duty_name is None:
                    raise ValueError(f"{path_hint} 请先在顶层 duties 指定独立的岗位来源代号")
                continue
            if not isinstance(row,dict) or set(row)!={"source","key","row"} or not isinstance(row["row"],dict):
                raise ValueError(f"{path_hint} 请只提供 source、key 与 row 对象，不能代替本人输入")
            pair=row["source"],row["key"]
            if not all(isinstance(v, str) and re.fullmatch("[a-z0-9_-]{1,64}", v) for v in pair):
                raise ValueError(f"{path_hint} 请为 source 和 key 使用 1 到 64 个小写字母、数字、下划线或短横线")
            if pair[0] not in data["feeds"]:
                raise ValueError(f"{path_hint}.source 请先在 feeds 登记同名来源")
            if pair in keys:
                raise ValueError(f"{path_hint} 同批 source 和 key 重复。请合并重复行，或将后续版本移到下一批")
            keys.add(pair)
            present.setdefault(pair[0], set()).add(pair[1])
    _check_readings(data, present)
    return data


class Tables(dict):
    """The synthetic host controls writes and holds the same lock at hand-off."""
    def __init__(self, names):
        super().__init__((n, {}) for n in names)
        self.lock = RLock()
        self.disputed = set()

    def update_row(self, name, key, row, column):
        with self.lock:
            old = self[name].get(key)
            if old and old != row and old.get(column) == row.get(column):
                self.disputed.add((name, key, row.get(column)))
            self[name][key] = row

    @contextmanager
    def gate(self, access):
        with self.lock:
            feed = self.hub.feeds[access.source]
            try:
                current = feed.read(access.key)
                valid = (access.person == self.hub.person and current.version == access.version
                         and (access.source, access.key, access.version) not in self.disputed
                         and all(feed.permit(access.person, access.key, access.version, purpose) is True
                                 for purpose in access.purposes))
            except (ValueError, TypeError, KeyError):
                valid = False
            yield valid


def connect(data, *, public_rules=()):
    tables=Tables(data["feeds"])
    feeds={}
    for name,fields in data["feeds"].items():
        if not isinstance(fields,dict) or not set(fields)<={"columns","states"}:
            raise ValueError("这里只接受字段和状态映射")
        # The synthetic reader can use all four purposes. A real application
        # must bind its own current identity, snapshot and per-record rights.
        def permit(who,key,rev,purpose):
            return who==data["person"] and purpose in {"read","push","invalidate","status"}
        feeds[name]=Feed(tables[name].get,permit,**fields)
    duty_name = _duty_name(data)
    if duty_name is not None:
        from eventlab.duties import DutyBoard
        # Synthetic host policy only. No grant, identity or purpose comes from a row.
        def allow(who, basis, purpose):
            return who == data["person"] and purpose in {"read", "push", "invalidate"}
        board = DutyBoard(allow)
        feeds[duty_name] = board.feed
    watches={name:Watch(**fields) for name,fields in data["watches"].items()}
    hub=EventHub(data["person"],feeds,lead_ms=data["lead_ms"],watches=watches,
                 device_watches=data.get("device_watches",()), public_rules=public_rules)
    tables.hub=hub
    if duty_name is not None:
        board.bind(hub, duty_name)
        tables.job, tables.roster = board.job, board.roster
    return hub,tables


def feed(hub,tables,batch,route):
    """Ordinary feeds signal keys by route. Each board update announces its own affected jobs."""
    changed={}
    for event in batch:
        duty = _duty_row(event, "本批记录")
        if duty:
            if not hasattr(tables, "job"):
                raise ValueError("请先在 duties 登记岗位来源")
            kind, row = duty
            if kind == "job":
                tables.job(**row)
            else:
                tables.roster(**row)
            continue
        name,key=event["source"],event["key"]
        column=hub.feeds[name].columns.get("version","version")
        tables.update_row(name,key,event["row"],column)
        changed.setdefault(name,[]).append(key)
    for name,keys in changed.items():
        port=hub.port(name)
        if route=="refresh":
            port.refresh(keys)
        else:
            for key in keys:
                port.notify(key)
    return hub.issues()


def warnings(data):
    """Only schema hints for this synthetic host, never infer a new grant."""
    missing, keys = set(), {}
    for batch in data["batches"]:
        for event in batch:
            if "job" in event or "roster" in event:
                continue
            src = event["source"]
            if "copies" in event["row"] and "copies" not in data["feeds"][src].get("columns", {}):
                missing.add(src)
            if src in data["watches"]:
                keys.setdefault(src,set()).add(event["key"])
    if missing:
        print("发现未映射的知会列，本次不据此授权。请在对应来源的 columns 同时登记 participants、copies 及其余所用字段。",flush=True)
    bound = {(src,key) for src,key,_ in data.get("readings",[]) if key is not None}
    if any(len(pool)>1 and any((src,k) not in bound for k in pool) for src,pool in keys.items()):
        print("一个来源含多个测点。请在 readings 登记来源、件号与公开名称，未登记的件不显示专名。",flush=True)


def question_text(path, model):
    print(f"文件正文会回显并作为一个问题发给本机模型 {model.name!r}（127.0.0.1:{model.port}）。"
          "只用合成文字。键盘逐行执行，请勿直接粘贴多行。", flush=True)
    if path.drive.startswith("\\\\") or not path.is_file():
        raise ValueError("--question-file 需要一个普通文件")
    with path.open("rb") as stream:
        raw = stream.read(8001)
    if len(raw) > 8000:
        raise ValueError("--question-file 至多 8000 字节，正文至多 1998 字")
    try:
        return raw.decode("utf-8-sig")  # Keep CRLF and bare CR for the owner validator.
    except UnicodeDecodeError:
        raise ValueError("--question-file 请使用 UTF-8") from None


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--data",type=Path,default=BASE/"sample.json")
    parser.add_argument("--route",choices=("notify","refresh"),default="notify")
    parser.add_argument("--public-rule", action="append", default=[], metavar="SOURCE",
                        help="明确允许该监测源随提醒和设置公开阈值，多个来源请重复指定。默认不公开。")
    parser.add_argument("--allow-once",action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--question-file", type=Path,
                        help="启动时将一个 UTF-8 合成文本文件作为提问 1 发给 --model。首行写问题，正文共至多 1998 字。")
    parser.add_argument("--port",type=int,default=11434)
    parser.add_argument("--slots",type=int,choices=(1,2),default=1)
    parser.add_argument("--conversation",action="store_true",help="本次普通对话允许带入同一入口的近期问题")
    parser.add_argument("--review-pending",action="store_true",help="只有一道提问未答，紧接的插话不明确时先暂存这一题")
    args=parser.parse_args()
    if args.question_file is not None and not args.model:
        parser.error("--question-file 需要 --model")
    if args.review_pending and not args.model:
        parser.error("--review-pending 需要 --model")
    if args.conversation and not args.model:
        parser.error("--conversation 需要 --model")
    if (version("agent-event-lab")!=replay.VERSION or replay.VERSION!="0.4.0.dev54" or
            not Path(replay.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())):
        raise RuntimeError("请用随包独立安装环境运行")
    data=load(args.data)
    if set(args.public_rule) - data["watches"].keys():
        parser.error("--public-rule 只接受该配置中已登记的监测源")
    box,tables=connect(data, public_rules=args.public_rule)
    mode="suggest" if args.model else "local"
    def receive(message):
        line=message.linked_line() if isinstance(message,ReplyMessage) else message.line()
        print(line,end="",flush=True)
        return True
    app=FocusSession(box,receiver=receive,track_mail=True,work=mode,window=65,urgent_on_ready=True,
                source_labels=data.get("labels"),topic_gate=tables.gate,
                status_sources=tuple(box.feeds),review_pending=args.review_pending,
                readings=data.get("readings",[(name,None,w.caption) for name,w in box.watches.items()]),
                slots=args.slots,conversation=args.conversation,allow_once=args.allow_once,on_chat_limit="report")
    owner=FocusOwner(box)
    model=LocalModel(args.model,args.port,structured=True) if args.model else None
    def help_text():
        print(HELP,flush=True)
        if app.readings.captions:
            print("输入 查读数 选择测点，也能直接问当前读数。未声明有效期时仅表示最近上报。暂停邮件时监测仍可用。/停 会暂停全部提醒和读数。",flush=True)
        if app.topic_names.ids:
            present = "、".join(f"{v} ({k})" if k!=v else k for k,v in app.topic_names.display.items())
            print("可关注来信的来源为 "+present+"。关注不代表由你经办。",flush=True)
        if args.allow_once:
            print("本次允许主动单查。全局暂停时可输入 只查一次来信 关键词。",flush=True)
        if model:
            print("未识别的本人问法由本机模型建议操作。“问 ”开头可直接提问。共用 20 次额度。",flush=True)
            print("键盘逐行执行。多行请在启动时用 --question-file 指定一份 UTF-8 合成文本。",flush=True)
        else:
            print("当前不调用模型。陌生问法由你选择操作。",flush=True)
        if model:
            print("还在生成时，输入 暂存提问 题号 单独拦住这一份。用 保留提问 题号 放行，/撤 题号 撤回。",flush=True)
            print("用 /改 题号 完整新问题 替换。查看暂存提问 可找回待确认号。暂存不会取消已发请求。",flush=True)
        if args.review_pending:
            print("插话先核对已开启。紧接单个待答问题的不明插话会暂存这题。另问新题请用“问 ”开头。",flush=True)
        if args.conversation:
            print("普通对话关联已开启。只在本人键盘试用合成输入。每个普通问题前加 问 和空格。",flush=True)
            print("输入 改答 题号 修改内容 调整旧答复，题号见那条答复旁。提醒和查询也会占号。",flush=True)
            print("回答会带题号。选择按屏幕提示原样输入。清空对话 只停用普通历史和在途普通答复。",flush=True)
    warnings(data)
    help_text()
    batches=iter(enumerate(data["batches"],1))
    def advance():
        item=next(batches,None)
        if not item:
            print("已收到最后一批，仍可查询。",flush=True)
            return
        n,rows=item
        issues=feed(box,tables,rows,args.route)
        print(f"已提交第 {n}/{len(data['batches'])} 批，共 {len(rows)} 条。",flush=True)
        if issues:
            print("来源尚有待核实记录，不能据此断定没有其他事项。",flush=True)
    seq=0
    if args.question_file is not None:
        seq=1
        if owner.ask_text(seq, question_text(args.question_file, model)) is None:
            raise ValueError("文件提问未进入队列。")
        print("已受理文件提问 1。可输入 /撤 1 撤回。", flush=True)
    with ThreadPoolExecutor(1) as worker:
        result=worker.submit(app.run,model,max_calls=20 if model else 0)
        try:
            advance()
            for line in sys.stdin:
                if result.done():result.result()
                task=line.strip()
                if not task:continue
                if task=="退出":break
                if task=="帮助":
                    help_text()
                    continue
                if task=="下一批":
                    advance()
                    continue
                seq+=1
                try:
                    accepted = owner.submit(seq, task)
                except ValueError as error:
                    print(f"未接收。{error}", flush=True)
                    continue
                if accepted is None:
                    print("这次输入没有进入队列，请核对设置。", flush=True)
                elif args.model and accepted.source == "chat":
                    hint = f"可用 暂存提问 {seq} 等一等。" if task.startswith("问 ") else "请以实际写出为准。"
                    print(f"已受理本人输入 {seq}。{hint}", flush=True)
        finally:
            box.close()
        report=result.result()
    if args.conversation or report.get("held"):
        print(f"结束时暂存 {report.get('held',0)} 份，待确认 {report.get('pending_confirmation',0)} 项。会话关闭后不能取回。",flush=True)
    if args.model:
        meter=app.usage()
        subtotal=meter["known_input"]+meter["known_output"]
        count=str(meter["total"]) if not meter["unknown"] else f"未知（已知小计 {subtotal}，缺 {meter['unknown']} 次）"
        print(f"本会话模型 Token 合计 {count}。含作废或未答的模型请求。",flush=True)
    print(f"会话结束。实收 {report['visible']} 条，模型请求 {report['calls']} 次，"
          f"未回答 {report['unanswered']} 次。",flush=True)

if __name__=="__main__":
    try:
        main()
    except (ValueError,TypeError,KeyError,RuntimeError,OSError,OverflowError) as exc:
        sys.exit("未完成本轮。请核对合成文件与本机配置。"+str(exc))
