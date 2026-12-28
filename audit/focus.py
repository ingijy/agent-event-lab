"""Small, explicit, read-only views. No discovery, cache, network, invocation or role access."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys

CAP = 8 * 1024 * 1024


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    p = Path(path).absolute()
    check(p.is_file() and not p.is_symlink() and p.resolve() == p, "expected plain local file")
    def state(s):
        # Access time may change on our own read.
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    initial = state(p.stat())
    check(initial[2] <= CAP, "input too large")
    with p.open("rb") as f:
        check(state(os.fstat(f.fileno())) == initial, "changed before reading")
        b = f.read(CAP + 1)
        check(state(os.fstat(f.fileno())) == initial, "changed during read")
    check(len(b) == initial[2] and state(p.stat()) == initial and p.resolve() == p, "changed while reading")
    return b


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def unique(items):
    result = dict(items)
    check(len(items) == len(result), "ambiguous key")
    return result


def pointer(data, path):
    check(path.startswith("/") and not re.search("~(?![01])", path), "invalid pointer")
    for segment in path[1:].split("/"):
        key = segment.replace("~1", "/").replace("~0", "~")
        if type(data) is list:
            check(re.fullmatch(r"0|[1-9][0-9]{0,8}", key), "invalid array index")
            key = int(key)
        else:
            check(type(data) is dict, "not a container")
        data = data[key]
    return data


def view(data, *, before=None, known=None, fields=(), find=None, lines=None, context=1, limit=2600, changed_only=False):
    """Report scope and omission. No match or an unchanged input never attests to quality."""
    check(500 <= limit <= 12000 and 0 <= context <= 20, "invalid limits")
    check(sum(bool(x) for x in (fields, find, lines)) <= 1 and not (known and before is not None), "mixed query")
    check(not changed_only or (before is not None and fields), "select fields and a baseline")
    check(len(data) <= CAP and (before is None or len(before) <= CAP), "input too large")
    digest = fingerprint(data)
    out = dict(sha256=digest, bytes=len(data))
    if before is not None:
        known = fingerprint(before)
    if known is not None:
        check(re.fullmatch("[0-9a-f]{64}", known), "full lowercase SHA-256 required")
        out.update(previous=known, unchanged=known == digest)
        if out["unchanged"] and not changed_only:
            return out
    if not fields and not find and not lines:
        return out
    text = data.decode("utf-8-sig")
    check("\x00" not in text, "binary input")
    if fields:
        check(0 < len(fields) <= 32 and len(set(fields)) == len(fields), "bad field list")
        obj = json.loads(text, object_pairs_hook=unique)
        values = [(s, pointer(obj, s)) for s in fields]
        out["selection"] = "fields"
        if changed_only:
            prior = obj if out["unchanged"] else json.loads(before.decode("utf-8-sig"), object_pairs_hook=unique)
            # Compare encoded JSON, not Python equality (False == 0). A missing pointer
            # on either side is incomplete evidence, never silently an unchanged field.
            values = [(k,v) for k,v in values if encode(pointer(prior,k)) != encode(v)]
            out.update(selection="changed_fields", requested=len(fields), changed=len(values))
    else:
        rows = text.splitlines()
        out["lines"] = len(rows)
        if find:
            check(0 < len(find) <= 16 and all(0 < len(q) <= 200 for q in find), "invalid literal")
            hits = [i for i, row in enumerate(rows) if any(q in row for q in find)]
            out.update(selection="literal", matches=len(hits))
            def selected():
                last = -1
                for i in hits:
                    for j in range(max(i-context, last+1), min(len(rows), i+context+1)):
                        yield j+1, rows[j]
                        last = j
            values = selected()
        else:
            start, end = lines
            check(1 <= start <= end <= len(rows), "line range outside file")
            out["selection"] = "line_range"
            values = ((j+1, rows[j]) for j in range(start-1, end))
    out.update(items=[], partial=False)
    # Never split a field, line or Unicode character. Fail visibly on budget exhaustion.
    used = len(encode(out)) + 80
    for key, value in values:
        item = [key, value]
        cost = len(encode(item)) + 1
        if used + cost > limit:
            out.update(partial=True, next_line=key if type(key) is int else None)
            break
        out["items"].append(item)
        used += cost
    check(len(encode(out)) <= limit, "view exceeds limit")
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    base = p.add_mutually_exclusive_group()
    base.add_argument("--before", type=Path)
    base.add_argument("--known")
    select = p.add_mutually_exclusive_group()
    select.add_argument("--get", dest="fields", action="append", default=[])
    select.add_argument("--find", action="append")
    select.add_argument("--lines", nargs=2, type=int)
    p.add_argument("--changed-only", action="store_true", help="only changed values for --get against --before")
    p.add_argument("--context", type=int, default=1)
    p.add_argument("--limit", type=int, default=2600)
    args = p.parse_args()
    try:
        answer = view(read(args.file), before=read(args.before) if args.before else None,
                      known=args.known, fields=args.fields, find=args.find, lines=args.lines,
                      context=args.context, limit=args.limit, changed_only=args.changed_only)
        print(encode(answer))
        return 3 if answer.get("partial") else 0
    except (ValueError, TypeError, OSError, KeyError, IndexError, RecursionError, OverflowError):
        print(encode(dict(status="unavailable", partial=True)))
        return 2


if __name__ == "__main__":
    sys.exit(main())
