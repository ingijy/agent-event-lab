"""Explicit trade-off. An attributed excerpt of current messages replaces model summarization."""
from .dialogue import DialogueEngine
from .domain import excerpt
from .group_review import GroupPick
from .group_priority import topic_window


class PreviewEngine(DialogueEngine):
    def queue_digest(self, at, items):
        topic = getattr(self.state, "preview_topic", "")
        if topic:
            return topic_window(self, at, items, topic)
        review = getattr(self, "_group_review", None)
        if review is not None:
            review.remember(self.state, items)
        return super().queue_digest(at, items)

    def queue(self, job):
        if job.kind != "digest":
            return super().queue(job)
        if getattr(self, "_group_review", None) is not None:
            return super().queue(GroupPick("digest", job.ready, job.events, count=job.count,
                                           epoch=job.epoch, revision=self.state.group_revision))
        # Engine.flush constructs this job from the current window on the owner thread.
        kept = self.current_samples(job)
        if not kept:
            return
        if len(kept) != len(job.events):
            raise ValueError("preview requires a fresh snapshot of the window")
        sample = [dict(key=e.key, seq=e.seq, issued=e.issued, quote=excerpt(e.value)) for e in kept]
        omitted = job.count - len(sample)
        text = (f"群聊本窗口共 {job.count} 项，展示最近 {len(sample)} 项，"
                f"另有 {omitted} 项未展示。以下为原文节选，未判断重要性。"
                + "；".join(s["quote"] for s in sample))
        self.log(job.ready, "preview", text)
        self.out["digests"].append(dict(at=job.ready, size=job.count, text=text, samples=sample,
                                        omitted=omitted, substituted=False, route="preview"))
