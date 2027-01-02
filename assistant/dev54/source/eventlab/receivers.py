"""Optional receiver for a single live Session and a private terminal.

    with ThreadPoolExecutor(max_workers=2) as receipts:
        slow = after_write(receipts, host.write_visible, host.wait_ack,
                                 capacity=2, io_timeout_ms=2000)
        # Route only messages needing the outer acknowledgement to slow.
        def receive(note):
            return slow(note) if host.needs_ack(note) else terminal(note)

write_visible(note, number) must synchronously write the complete original
note, including all corrections, check the write and flush, and return True.
The host binds the number to this exact write in a fresh session namespace.
Queue acceptance, a network submission or an unverified stream is insufficient.

wait_ack(number, seconds) may only await the matching final acknowledgement.
It must honor a finite I/O timeout independently of Session and the owner.
Use a dedicated host pool with at least capacity workers, never its owner or
model pool. The host closes transport and joins workers outside dispatch.
The Session's own max_unconfirmed and confirmation_timeout_ms still apply.
"""

from concurrent.futures import Future, ThreadPoolExecutor
from itertools import count
from threading import BoundedSemaphore
from time import monotonic

from .confirmation import Written
from .mailboxes import require_check


def _wait(wait_ack, number, until):
    remaining = until - monotonic()
    try:
        return (remaining > 0 and wait_ack(number, remaining) is True
                and monotonic() <= until)
    except Exception:
        return False  # Do not retain a transport exception or its traceback.


def after_write(pool, write_visible, wait_ack, *, capacity, io_timeout_ms):
    """Separate visible writes from a blocking acknowledgement. One adapter per session.

    Pass this receiver to Session or route selected notes through it. Never
    use a single-threaded owner executor as the acknowledgement pool. A pool
    and an independent wait with real timeouts must be provided by the host.
    A visible write is not undone by failure, timeout or cancellation.
    """
    if type(pool) is not ThreadPoolExecutor:
        raise TypeError("需要独立线程池、可见写出函数和回执等待函数")
    if type(capacity) is not int or not 1 <= capacity <= 1024:
        raise ValueError("确认并发数须为 1 至 1024 的整数")
    if type(io_timeout_ms) is not int or not 1 <= io_timeout_ms <= 60_000:
        raise ValueError("外层等待毫秒数须为 1 至 60000 的整数")
    require_check(write_visible)
    require_check(wait_ack)
    slots = BoundedSemaphore(capacity)
    numbers = count(1)

    def receive(note):
        if not slots.acquire(blocking=False):
            raise BufferError("外层回执已满，本条尚未写出")
        ack = None
        try:
            number = next(numbers)
            try:
                complete = write_visible(note, number) is True
            except Exception:
                complete = False
            if not complete:
                raise OSError("终端未证明完整写出，不可自动重发")
            try:
                ack = pool.submit(_wait, wait_ack, number, monotonic() + io_timeout_ms / 1000)
            except Exception:
                # Already visible. Let Session count the failed confirmation.
                ack = Future()
                ack.set_result(False)
        finally:
            if ack is None:
                slots.release()
        ack.add_done_callback(lambda _: slots.release())
        return Written(ack)

    return receive
