"""Two local stand-ins, one synthetic owner. No model, network or mail access."""
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, Queue

from eventlab.hub import EventHub, Feed
from eventlab.model import Reply, StreamError
from eventlab.questions import QuestionJob
from eventlab.session import ReplyMessage
from eventlab.topic_change import TopicOptions, TopicSettings
from eventlab.topic_intent import TopicIntent
from eventlab.topics import FocusOwner, FocusSession


def split_provider(grants, propose, answer):
    """Bind to ONE session. Only the host sees the Job and owner address."""
    def provide(job):
        # Both are chat. TopicIntent is also a subclass of QuestionJob.
        if type(job) not in (TopicIntent, QuestionJob) or job.kind != "chat" or len(job.events) != 1:
            raise ValueError("不支持此任务")
        event = job.events[0]
        messages = job.messages()
        if ([m["role"] for m in messages] != ["system", "user"]
                or any(set(m) != {"role", "content"} for m in messages)
                or (event.key, event.seq, type(job), messages[1]["content"]) not in grants):
            # The session can report a failed proposal and keep local controls live.
            raise StreamError("本次输入未获授权")
        if type(job) is TopicIntent:
            return propose(messages, job.response_schema())
        return answer(messages)
    return provide


def require(condition):
    if not condition:
        raise RuntimeError("请核对实际请求与接收记录")


def main():
    box = EventHub("demo", {"studio": Feed({}.get, lambda person, key, rev, purpose: False)})
    owner = FocusOwner(box)
    request = "以后工坊有蓝釉的事就告诉我"
    question = "三十分钟是多少秒？"
    # Separate grants for the service, turn and exact outgoing sentence.
    grants = {(owner.key, i, TopicIntent, "以后<来源>有蓝釉的事就告诉我") for i in (1, 3)}
    grants.add((owner.key, 5, QuestionJob, question))
    dispatched = []

    def propose(messages, schema):
        dispatched.append("建议")
        require("follow_topic" in schema["properties"]["intent"]["enum"])
        return Reply('{"intent":"follow_topic","term":"蓝釉"}', finish_reason="stop")

    def answer(messages):
        dispatched.append("答复")
        return Reply("一千八百秒。", finish_reason="stop")

    inbox = Queue()

    def receive(note):
        inbox.put(note)
        print(note.label, note.text)
        return True

    app = FocusSession(box, receiver=receive, work="suggest", on_chat_limit="report",
                       source_labels={"studio": "工坊"})
    provider = split_provider(grants, propose, answer)

    def turn(n, text):
        require(owner.submit(n, text) is not None)
        try:
            while True:
                note = inbox.get(timeout=5)
                if note.kind != "chat":  # A local question echo is not an answer.
                    return note
        except Empty:
            if running.done():
                running.result()  # Expose a failed provider instead of a queue timeout.
            raise

    with ThreadPoolExecutor(1) as worker:
        running = worker.submit(app.run, provider, max_calls=4)
        try:
            require(isinstance(turn(1, request), TopicOptions))
            before = turn(2, "关注设置")  # Decline the first proposal and check.
            require(isinstance(before, TopicSettings) and before.active == ())
            offer = turn(3, request)
            require(isinstance(offer, TopicOptions) and offer.choices == ("采用关注 3",))
            # Scripted owner input. Never echo model output or auto-pick a choice.
            after = turn(4, "采用关注 3")
            require(isinstance(after, TopicSettings) and after.active == (("studio", "蓝釉"),))
            reply = turn(5, "问 " + question)
            require(isinstance(reply, ReplyMessage) and reply.answer_to == 5 and reply.text == "一千八百秒。")
            require(turn(6, "也帮我留意工坊的内部排班").kind == "failure")
            last = turn(7, "关注设置")
            require(isinstance(last, TopicSettings) and last.active == after.active
                    and last.revision == after.revision)
        finally:
            box.close()
        report = running.result(timeout=5)
    bill = app.usage()
    require(dispatched == ["建议", "建议", "答复"] and report["unanswered"] == 1)
    require(bill["calls"] == bill["unknown"] == 4 and bill["total"] is None)
    print(f"本机接收器实收 {report['visible']} 条。适配器尝试 4 次，服务替身收到 3 次，用量未知。")


if __name__ == "__main__":
    main()
