"""Generate a portable, network-free view using real outputs of the Python simulator."""
import json
from pathlib import Path

from .feeds import SCENES, stream
from .runtime import ALL_METHODS, simulate
from .probes import crossing
from .pressure import pressure, compare
from .scoring import measure

SCENE_NAMES = {
    "change": ("集合地点改了", "日历写着南门。群聊涌入时，主办方用独立编号改到北门。用户随后收紧提醒范围，探头又出现持续高温。"),
    "rumour": ("换成群聊转述", "同样是北门，这次来自群友转述。看助手会直接改地点，还是先提醒核实。"),
    "late": ("过期公告晚到", "主办方的消息来得晚，实际发出时间却比日历更早。"),
    "withdraw": ("活动临时取消", "地点提醒还在生成，活动先取消了。"),
    "quiet": ("用户临时静音", "只允许设备提醒，随后恢复全部。已撤下的旧提醒不应再次出现。"),
    "recovery": ("探头短暂波动", "第三次越线后 80 毫秒，温度回落。比较规则直达和增加观察期，判断你更愿意承担哪一种代价。"),
    "two": ("相同文字，不同任务", "两位负责人分别请你确认。即使内容完全相同，也要保留两个独立事项。"),
    "reopen": ("地点改回原处", "先是南门，随后北门，最后又改回南门。早期相同的文案不应吞掉最后一次变更。"),
    "flood": ("刷屏中有人催你", "60 条群聊之后出现一条直接提及。10 毫秒后，用户主动提问。"),
    "dense": ("四件不同的急事", "60 毫秒内来了四条独立请求，没有重复内容。观察批处理与逐次调用的差别。"),
    "race": ("恰好同时完成", "350 毫秒时收到更正。如果旧结果同一刻返回，系统先处理哪一件事？"),
    "day": ("安静的日常", "两次提醒相隔 1.8 秒。观察加入等待窗口是否仍然有益。"),
}
TITLES = {
    "fifo": ("逐条排队", "所有请求按到达顺序执行，聊天也要排队。"),
    "direct": ("逐条加优先级", "仍逐条调用，聊天和待发提醒排在普通消息前面。"),
    "batch": ("固定窗口", "最多等 400 毫秒，一批消息共用一次请求。"),
    "delta": ("按变化处理", "只把新出现或确实改变的候选提醒送去审核。"),
    "hybrid": ("混合调度", "截图和收件箱最多等 200 毫秒，公告更正和探头异常直接排队。"),
    "relay": ("规则直达", "已授权的主办方更正和探头告警跳过模型审核。"),
    "stable": ("直达加观察期", "主办方更正直达。探头首次告警再观察 250 毫秒，仍有效才发。"),
    "no_guard": ("取消发送前复查", "故意移除最后一次核对，测试已经在生成的旧提醒。"),
    "global_rev": ("只比版本号", "故意把不同来源的编号放在一起比较，保留第 9 例的错误。"),
    "rule_first": ("规则优先直达", "确定性候选直接送达；模型只回答对话和概括群聊，不再二次否决提醒。"),
}


def compact(run, scene):
    m = measure(run, scene)
    events = [[n["at"], n["display"], v, n["route"]] for n, v in
              zip(run["notifications"], m["verdicts"])]
    log = [line for line in run["log"] if line[1] in {"answer", "drop", "skip", "digest"}]
    summary = [m[k] for k in ("requests", "timely", "expected", "bad", "late", "missed",
                               "alert_p95", "chat_p95", "optional", "response_p95")]
    summary += [m.get("timely_fresh"), m.get("timely_qualified")]
    return {"m": summary, "events": events, "log": log, "calls": [
        [c["start"], c["end"], c["kind"]] for c in run["calls"]
    ]}


def render():
    pages = {}
    for scene in SCENES:
        inputs = stream(scene)
        runs = {}
        for slots in [1, 2]:
            for service in [150, 350, 900]:
                runs[f"{slots}/{service}"] = {
                    method: compact(simulate(inputs, slots=slots, service=service, method=method), scene)
                    for method in ALL_METHODS
                }
        signals = [[e.at, e.source, e.value, e.seq] for e in inputs]
        pages[scene] = {"title": SCENE_NAMES[scene], "inputs": signals, "runs": runs}
    template = Path(__file__).with_name("gallery.html").read_text(encoding="utf-8")
    dataset = {
        "pages": pages, "names": TITLES, "cross": crossing(detail=True),
        "stress": {"without": pressure(), "with": pressure(with_topic=True), "volume": compare()},
    }
    data = json.dumps(dataset, ensure_ascii=False, separators=(",", ":"))
    return template.replace("__REPORT_DATA__", data.replace("<", "\\u003c"))
