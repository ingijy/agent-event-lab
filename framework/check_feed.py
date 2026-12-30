"""Host-owned snapshots of completed checks. No runner, commands, logs or user actions."""
import re
from contextlib import contextmanager
from threading import Lock, RLock
from types import MappingProxyType

from eventlab.hub import Feed


class CheckFeed:
    def __init__(self, person, grants, source="checks"):
        self.person, self.source = person, source
        self._rights = {key: frozenset(rights) for key, rights in grants.items()}
        for key, rights in self._rights.items():
            if not re.fullmatch("[a-z0-9_-]{1,48}", key) or not rights <= {"read", "push", "invalidate", "status"}:
                raise ValueError("检查标记或用途不合法")
        self._writer, self._lock = Lock(), RLock()
        self._rows, self._sent, self._blocked = {}, {}, set()
        self.feed = Feed(self._get, self._allow, columns={"version": "version", "text": "text", "state": "phase"})

    def _get(self, key):
        with self._lock:
            return self._rows.get(key)

    def _allow(self, who, key, rev, purpose):
        with self._lock:
            return (who == self.person and key in self._rows and self._rows[key]["version"] == rev
                    and purpose in self._rights[key] and (key not in self._blocked or purpose == "invalidate"))

    @contextmanager
    def gate(self, access):
        """Protect the last version and purpose check through the synchronous write."""
        with self._lock:
            yield access.source == self.source and all(
                self._allow(access.person, access.key, access.version, p) for p in access.purposes)

    def _port(self, hub, key):
        if (key not in self._rights or hub.person != self.person
                or hub.feeds.get(self.source) is not self.feed):
            raise ValueError("检查项、本人或来源没有绑定")
        return hub.port(self.source)

    def _send(self, port, key, refresh):
        # Do not hold the snapshot lock while waiting for queue capacity.
        result, = port.refresh([key]) if refresh else port.notify(key)
        if result.issue and result.issue != "unknown_audience":
            raise RuntimeError(result.issue or "检查记录应无经办人")

    def bind(self, hub, key, *, refresh=False):
        """One stable key tracks a problem. A zero exit settles it, including on a rerun."""
        port = self._port(hub, key)

        def finished(run_number, exit_code):
            if type(run_number) is not int or not 0 < run_number < 2**63:
                raise ValueError("运行号必须按启动顺序递增")
            if type(exit_code) is not int or not -(2**31) <= exit_code < 2**32:
                raise ValueError("请传入进程实际返回的整数退出码")
            state = "正常退出" if exit_code == 0 else "失败"
            text = f"[{key}] {state} · 运行 {run_number} · exit={exit_code}"
            with self._writer:
                with self._lock:
                    old = self._rows.get(key)
                    last = old["version"] if old else 0
                    if run_number < last:
                        raise ValueError("旧运行回件")
                    if run_number == last and (key in self._blocked or old["text"] != text):
                        self._blocked.add(key)
                    elif self._sent.get(key) == run_number:
                        return False
                    else:
                        self._blocked.discard(key)
                        self._rows[key] = MappingProxyType(dict(version=run_number, text=text,
                                                             phase="done" if exit_code==0 else "open"))
                self._send(port, key, refresh)
                if key in self._blocked:
                    raise ValueError("同号结果有争议，等待更高运行号")
                self._sent[key] = run_number
                return True

        return finished

    def restrict(self, hub, key, keep=(), *, refresh=False):
        """Host only. New process completions cannot restore a revoked purpose."""
        port = self._port(hub, key)
        with self._writer:
            with self._lock:
                self._rights[key] = self._rights[key].intersection(keep)
            if key in self._rows:
                self._send(port, key, refresh)
