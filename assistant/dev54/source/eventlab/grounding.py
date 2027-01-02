"""Catalogue evidence only. No speech act, model output, access decision or live data."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Grounding:
    """One-based rows. A single menu item is not a complete identification."""
    choices: tuple[int, ...] = ()
    targets: tuple[int, ...] = ()
    quantities: tuple[int, ...] = ()
    units: tuple[int, ...] = ()
    matched: int | None = None
    conflict: bool = False


_LABEL = re.compile(r"(.+?)[（(]([^()（）]{1,16})[）)]")
_ASK = re.compile(r"(?:是|有)?(?:百分之几|多少|几) *([^ ，,？?。()（）]{0,16})$")
_GAP = re.compile(r"(?:[ ·的，,]|现在|目前|当前|此刻|最新|读数|数值)+")


def _label(s):
    m = _LABEL.fullmatch(s)
    return (m[1].strip(), m[2].strip().replace("％", "%")) if m else (s, "")


def _row(caption, watch):
    name, unit = _label(caption)
    metric, measure = _label(watch)
    site, sep, tail = name.rpartition("·")
    if sep:
        site, tail = site.strip(), tail.strip()
        # A host may use the same structured label for a watch and its
        # reading. Only the declared separator supplies that boundary.
        valid = bool(site and tail and metric in ("", tail, name))
        metric = tail
    elif metric and name.endswith(metric):
        site = name[:-len(metric)].strip()
        valid = not (site and site[-1].isascii() and site[-1].isalnum()
                     and metric[0].isascii() and metric[0].isalnum())
    else:
        # An opaque display name is usable as a whole, never as a guessed split.
        site, metric, valid = name, "", not watch
    return name, site, metric, unit or measure, valid and not (unit and measure and unit != measure)


def fragment_scores(text, names):
    """Shared public-name evidence, never authorization or an exact request.

    Count distinct pairs of Chinese characters and whole identifiers. Keep
    every candidate's score so each caller can decline a tie or ask a question.
    """
    def pieces(value):
        pairs = set(re.findall(r"(?=([\u3400-\u9fff]{2}))", value))
        return pairs | set(re.findall(r"[A-Za-z0-9_]{2,}", value))
    asked = pieces(re.sub(r"[的· ]", "", text))
    return tuple(len(asked & pieces(name)) for name in names)


def ground(text, captions, watch_captions=()):
    """Match a nominal phrase or suggest a menu for an unstripped sentence.

    Call with the complete public catalogue, before filtering by access. A caller
    may remove its verified request envelope, but never pass a model paraphrase.
    matched describes the object only. Even a perfect match cannot authorize a read.
    """
    if (type(text) is not str or not 0 < len(text) <= 256 or not text.isprintable()
            or type(captions) not in (tuple, list) or not captions):
        return Grounding()
    if (type(watch_captions) not in (tuple, list)
            or watch_captions and len(watch_captions) != len(captions)):
        raise ValueError("请按公开目录的原顺序提供每一行的量名")
    line = text.strip().rstrip("？?。").strip().removesuffix("呢").strip()
    stated = set()
    if ask := _ASK.search(line):
        if "百分之几" in ask[0]:
            stated.add("%")
        if ask[1]:
            stated.add(ask[1].replace("％", "%"))
        line = line[:ask.start()].strip()
    line, written = _label(line)
    if written:
        stated.add(written)
    parts = tuple(p for p in _GAP.split(line) if p)
    codes = set(re.findall(r"[A-Za-z0-9_-]+", line))
    targets, quantities, units, full, invalid = (set() for _ in range(5))
    for i, caption in enumerate(captions, 1):
        watch = watch_captions[i-1] if watch_captions else ""
        name, site, metric, unit, valid = _row(caption, watch)
        # A topic may precede its location. Only switch the order at an
        # explicit phrase boundary, never by swapping arbitrary substrings.
        reverse = site and metric and parts == (metric, site) and re.search("[，,]", line)
        whole = line == name or parts == (name,) or (site and metric and parts == (site, metric)) or reverse
        if not valid:
            invalid.add(i)
        if whole:
            full.add(i)
        if site and (whole or site in parts or site in codes):
            targets.add(i)
        if metric and (whole or metric in parts):
            quantities.add(i)
        if unit in stated:
            units.add(i)
    evidence = [s for s in (targets, quantities, units) if s]
    common = set.intersection(*evidence) if evidence else set()
    conflict = bool(len(stated) > 1 or (stated and not units) or (evidence and not common))
    choices = common or full or targets | quantities or units
    # The user cannot distinguish identical displayed labels by invisible
    # differences in the host's watch configuration.
    if len(choices) == 1:
        label = captions[next(iter(choices)) - 1]
        choices = {i for i, other in enumerate(captions, 1) if other == label}
    conflict |= bool(choices & invalid)
    matched = next(iter(common)) if not conflict and len(choices) == 1 and common and common <= full else None
    return Grounding(*(tuple(sorted(s)) for s in (choices, targets, quantities, units)),
                     matched, conflict)
