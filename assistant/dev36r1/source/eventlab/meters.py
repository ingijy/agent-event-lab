"""Ordered, in-memory readings. The host owns device identities and the clock."""

from collections.abc import Mapping
from dataclasses import dataclass


def _text(key: str, value: str) -> None:
    if (type(value) is not str or not value or not value.isprintable()
            or value.strip() != value):
        raise ValueError(f"{key} must be printable, nonempty and trimmed")


def _integer(key: str, value: int, minimum: int = 0, maximum: int = 2**63 - 1) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"invalid {key}")


@dataclass(frozen=True, slots=True)
class MeterSpec:
    name: str
    field: str
    unit: str
    maximum: int
    low: int
    ttl_ms: int

    def __post_init__(self) -> None:
        _text("name", self.name)
        _text("field", self.field)
        _text("unit", self.unit)
        _integer("maximum", self.maximum, 1)
        _integer("low", self.low, 0, self.maximum)
        _integer("ttl_ms", self.ttl_ms, 1)


@dataclass(frozen=True, slots=True)
class MeterReading:
    generation: int
    seq: int
    sample_ms: int
    value: int


@dataclass(frozen=True, slots=True)
class MeterUpdate:
    status: str
    alert: bool = False

    @property
    def accepted(self) -> bool:
        return self.status == "accepted"


@dataclass(slots=True)
class _Device:
    spec: MeterSpec
    generation: int = 0
    online: bool = False
    now: int = 0
    earliest: int = 0
    last: MeterReading | None = None
    conflict: bool = False
    low: bool = False

    def connect(self, generation: int, start: int) -> None:
        # A new connection resets the sequence, never the sample clock or low latch.
        self.generation = generation
        self.online = True
        self.earliest = max(self.earliest, start)
        self.last = None
        self.conflict = False


class MeterState:
    """Use one monotone millisecond clock per alias. No wall clock or I/O.

    Bad types, bounds and unregistered writes raise ValueError. The host must
    assign generations, authorize calls and apply its mute policy to .alert.
    """

    __slots__ = ("_devices",)

    def __init__(self, specs: Mapping[str, MeterSpec]):
        if not isinstance(specs, Mapping):
            raise ValueError("specs must map aliases to MeterSpec")
        self._devices: dict[str, _Device] = {}
        for alias, spec in specs.items():
            _text("alias", alias)
            if type(spec) is not MeterSpec:
                raise ValueError("invalid meter spec")
            self._devices[alias] = _Device(spec)

    def _device(self, alias: str) -> _Device:
        _text("alias", alias)
        if alias not in self._devices:
            raise ValueError("unregistered meter")
        return self._devices[alias]

    def open(self, alias: str, generation: int, at: int | None = None) -> bool:
        """Only a strictly higher generation opens. Pass at to fence pre-open data."""
        d = self._device(alias)
        _integer("generation", generation, 1)
        if at is not None:
            _integer("at", at)
        if at is not None:
            d.now = max(at, d.now)
        if generation <= d.generation:
            return False
        d.connect(generation, d.now)
        return True

    def close(self, alias: str, generation: int) -> bool:
        """Retire even an unseen generation. A late close cannot retire a newer one."""
        d = self._device(alias)
        _integer("generation", generation, 1)
        if generation < d.generation or (generation == d.generation and not d.online):
            return False
        d.generation = generation
        d.online = False
        d.last = None
        return True

    def apply(self, alias: str, generation: int, seq: int, sample_ms: int,
              value: int, at: int) -> MeterUpdate:
        """Process one arrival. Accepted samples alone can emit a low alert."""
        d = self._device(alias)
        _integer("generation", generation, 1)
        _integer("seq", seq, 1)
        _integer("sample_ms", sample_ms)
        _integer("value", value, 0, d.spec.maximum)
        _integer("at", at)
        if at < d.now:
            return MeterUpdate("stale")
        d.now = at
        if generation < d.generation:
            return MeterUpdate("stale")
        if generation > d.generation:
            # Without an explicit open, a delayed first sample may predate a
            # prior query. Only the previous sample clock supplies a lower bound.
            d.connect(generation, d.earliest)
        if not d.online:
            return MeterUpdate("closed")
        if sample_ms > at:
            return MeterUpdate("future")
        last = d.last
        if last and seq == last.seq:
            if not d.conflict and (sample_ms, value) == (last.sample_ms, last.value):
                return MeterUpdate("duplicate")
            d.conflict = True
            d.earliest = max(d.earliest, sample_ms + 1)
            return MeterUpdate("conflict")
        if at - sample_ms >= d.spec.ttl_ms:
            return MeterUpdate("expired")
        if (last and seq < last.seq) or sample_ms < d.earliest:
            return MeterUpdate("stale")
        d.last = MeterReading(generation, seq, sample_ms, value)
        d.earliest = sample_ms + 1
        d.conflict = False
        was_low = d.low
        d.low = value <= d.spec.low
        return MeterUpdate("accepted", d.low and not was_low)

    def current(self, alias: str, at: int) -> MeterReading | None:
        """Observe at now. Unknown aliases, rollback, conflict and expiry are unknown."""
        _text("alias", alias)
        _integer("at", at)
        d = self._devices.get(alias)
        if d is None or at < d.now:
            return None
        d.now = at
        if not d.online or d.conflict or d.last is None:
            return None
        return d.last if at - d.last.sample_ms < d.spec.ttl_ms else None
