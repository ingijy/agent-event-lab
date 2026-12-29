"""Optional, bounded preference on Session.run. No separate provider or queue."""
import heapq

from .questions import QuestionJob
from .work import WorkIntent


class WorkFirst:
    """Use before Session in the MRO. Preserve all existing ingress and delivery checks."""
    _work_remaining = 0
    _work_passed = False

    def run(self, *args, max_calls=20, **kwargs):
        self._work_remaining = max_calls
        return super().run(*args, max_calls=max_calls, **kwargs)

    def take(self, at):
        rows = self.pending
        passed = False
        # Never advance a new proposal at the expense of an older answer's last
        # call. Under direct dispatch (no run budget) keep the native order.
        if (1 < len(rows) <= self._work_remaining and not self._work_passed
                and type(rows[0][2]) is QuestionJob and self.work and self.work.current):
            # Work.changed permits at most one unstarted proposal. Do not parse
            # text or touch active work. The next dispatch uses native order.
            for i, (rank, seq, job) in enumerate(rows):
                if isinstance(job, WorkIntent) and rank == rows[0][0]:
                    rows[i] = rank - 1, seq, job
                    heapq.heapify(rows)
                    passed = True
                    break
        result = super().take(at)
        if result is not None:
            self._work_remaining = max(0, self._work_remaining - 1)
            self._work_passed = passed
        return result
