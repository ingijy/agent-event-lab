"""Manual pulls from one bound, append-only local file into an existing EventHub."""
from contextlib import contextmanager
from threading import RLock
from types import MappingProxyType

from eventlab.hub import Feed
from inbox_file import InboxFile  # the SDK distribution's examples/inbox_file.py


class AppendFeed:
    """One trusted producer calls pull/restrict serially. No file access in SDK callbacks."""
    def __init__(self, path, person, grants, *, name="journal"):
        self._rights = {key: frozenset(purposes) for key, purposes in grants.items()}
        if not self._rights or any(p - {"read", "push", "invalidate"} for p in self._rights.values()):
            raise ValueError("bind keys and their permitted uses in the host")
        self._reader = InboxFile(path)
        self.name, self._person = name, person
        self._lock, self._rows = RLock(), {}
        self._failed = self._finished = False
        self.feed = Feed(self._get, self._permit, columns={"version": "version", "text": "text"})

    def _get(self, key):
        with self._lock:
            return self._rows.get(key)

    def _permit(self, person, key, version, purpose):
        with self._lock:
            row = self._rows.get(key)
            return (person == self._person and row is not None and version == row["version"]
                    and (not self._failed or purpose == "invalidate") and purpose in self._rights[key])

    @contextmanager
    def gate(self, access):
        """Keep this snapshot and grants stable until the synchronous receiver returns."""
        with self._lock:
            yield (access.source == self.name and bool(access.purposes)
                   and all(self._permit(access.person, access.key, access.version, purpose)
                           for purpose in access.purposes))

    def _port(self, hub):
        if hub.person != self._person or hub.feeds.get(self.name) is not self.feed:
            raise ValueError("wrong bound source or person")
        return hub.port(self.name)

    def _send(self, port, keys, refresh):
        # Never hold the snapshot lock while queuing. Unassigned originals are expected.
        try:
            results = (port.refresh(keys) if refresh else
                       tuple(result for key in keys for result in port.notify(key)))
            if any(r.issue and r.issue != "unknown_audience" for r in results):
                raise RuntimeError("unresolved feed update")
            return results
        except Exception:
            with self._lock:
                self._failed = True
            raise  # the SDK might have admitted a prefix, never claim delivery

    def pull(self, hub, *, refresh=False, final=False):
        """Publish the latest new version per key. File errors retire this source only."""
        port = self._port(hub)
        if self._failed or self._finished:
            raise RuntimeError("file input is closed")
        rows, changed = self._rows.copy(), {}
        try:
            batch = self._reader.finish() if final else self._reader.poll()
            for key, seq, value in batch:
                if key not in self._rights or seq >= 2**63:
                    raise ValueError("unbound key or out-of-range revision")
                old = rows.get(key)
                if old and seq <= old["version"]:
                    if seq == old["version"] and value != old["text"]:
                        raise ValueError("conflicting current revision")
                    continue
                # Feed reserves 'value' for numeric readings. Copy only version and text.
                rows[key] = MappingProxyType({"version": seq, "text": value})
                changed[key] = None
        except (ValueError, OSError):
            with self._lock:
                self._failed = True
            self._send(port, tuple(self._rows), refresh)
            raise
        with self._lock:
            self._rows, self._finished = rows, final
        return self._send(port, tuple(changed), refresh) if changed else ()

    def restrict(self, hub, key, keep=(), *, refresh=False):
        """Only the trusted host may narrow grants. Later file input cannot restore them."""
        port = self._port(hub)
        with self._lock:
            self._rights[key] = self._rights[key].intersection(keep)
        return self._send(port, (key,), refresh) if key in self._rows else ()
