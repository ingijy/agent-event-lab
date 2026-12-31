"""Opt-in split between closed factual reads and an independent, tool-free user turn."""
from .model import Job
from .runtime import Engine


class UserTurn(Job):
    def chat_context(self, state, at):
        return ""

    def messages(self):
        return [
            {"role": "system", "content": "你是个人助手。直接完成用户这条消息里的任务。"
             "你只能看到本条消息。缺少必要的个人信息时说明不知道，不要猜测。"
             "你没有执行工具，不能声称已经发送消息或操作设备。"},
            {"role": "user", "content": self.events[0].value},
        ]


class DialogueEngine(Engine):
    """Only the explicit read grammar has access to event state. No implicit conversation memory."""
    def __init__(self, method="hybrid", slots=1, window=400):
        super().__init__(method, slots, window, facts=True)

    def chat_job(self, event):
        return UserTurn("chat", event.at, (event,))

    def provider_error(self, job, start, end, error):
        """Keep the failure visible. Do not retry, invent a reply, or authorize delivery."""
        self.record_call(job, start, end, getattr(error, "usage", None), "provider_error")
        self.out["invalid"] += 1
        self.out.setdefault("failures", []).append(dict(
            kind=job.kind, ready=job.ready, end=end, exception=type(error).__name__,
            status=getattr(error, "status", None)))
        self.log(end, "failure", f"{job.kind} 模型调用失败，本次未交付")
