"""Validate coordination preferences in a separate, reviewed Git clone.

Only the JSON enums are consumed. The Git objects are available for review,
never checked out, imported or run. No ticket, authority or pause mutations.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


# Reviewed local code pins the source and baseline, never the remote document.
BASE = "b55d70c128e66f61514bc9c215911448cb97e8eb"
REMOTE = "https://github.com/ingijy/agent-event-lab.git"
BRANCH = "coordination"
ROLES = ("engine", "review")
PREFS = "playbook/preferences.json"
ROUTINE = "playbook/routine.json"
# Only these local choices can change the emphasis of the next work brief.
FOCUS = {
    "balanced":"按实际收益安排工作，交付看实收。",
    "team":"有独立收益且获准时并行或续派，回收后核实整合。",
    "economy":"优先复用有效证据，重测先看条件变化，保留必要回归。",
    "outcomes":"先找影响用户的可验证差异，用反例核对实际改善。"
}
TTL = 900
ERRORS = (OSError, ValueError, subprocess.SubprocessError, RecursionError)

# Same closed schema as playbook/sync.py. Keep the program standalone.
KEYS = {
    "report": ("brief", "evidence_first", "detailed"),
    "priority": ("user_impact", "counterexample", "integration"),
    "reasoning": ("by_risk", "inherit", "strong_for_decisions"),
}


def unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("duplicate field")
    return values


def validate(raw):
    if len(raw) > 4096:
        raise ValueError("too large")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if not isinstance(data, dict) or set(data) != {"protocol", *ROLES}:
        raise ValueError("roles")
    if data["protocol"] != "AEL51-native-4":
        raise ValueError("protocol")
    for role in ROLES:
        obj = data[role]
        if not isinstance(obj, dict) or set(obj) != set(KEYS):
            raise ValueError("options")
        if any(obj[k] not in values for k, values in KEYS.items()):
            raise ValueError("unknown value")
    return data


def oid(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value) and value != "0" * 40


class Reader:
    fetch_timeout = 20

    def __init__(self, repo, role):
        if role not in ROLES:
            raise ValueError("role")
        self.root = Path(repo).resolve(strict=True)
        self.meta = self.root / ".git"
        redirects = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                     "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE")
        if (not self.meta.is_dir() or self.meta.resolve() != self.meta
                or any(os.environ.get(key) for key in redirects)
                or (self.meta / "commondir").exists() or (self.meta / "objects/info/alternates").exists()):
            raise ValueError("dedicated clone required")
        self.role = role
        self.prefix = f"refs/ael-policy-v1/{role}/"
        self.mark = self.meta / f"ael-policy-v1-{role}.checked"

    def git(self, *args, data=None, quiet_diff=False):
        # The clone and Git installation must be trusted locally. Do not load
        # checkout hooks, prompts, replacement objects or recursively fetch.
        p = subprocess.run(
            ["git", "--no-replace-objects", "--no-optional-locks",
             "-C", str(self.root), "--git-dir=.git", "--work-tree=.",
             "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
             "-c", "credential.helper=", "-c", "http.followRedirects=false",
             "-c", "fetch.fsckObjects=true", *args],
            input=data or b"", capture_output=True, timeout=self.fetch_timeout if args[0]=="fetch" else 20,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"})
        if quiet_diff and p.returncode in (0, 1):
            return bool(p.returncode)
        p.check_returncode()
        return p.stdout if args[0] == "cat-file" else p.stdout.strip()

    def local(self):
        head = "refs/heads/" + BRANCH
        raw = self.git("for-each-ref", "--format=%(refname) %(objectname) %(HEAD)%(symref)",
                       head, "refs/ael51/", self.prefix)
        lines = raw.decode("ascii").splitlines()
        expected = f"{head} {BASE} *"
        if expected not in lines or any(self.meta.glob("ael51-*.checked")):
            raise ValueError("wrong or legacy clone")
        lines.remove(expected)
        refs = {}
        for line in lines:
            name, value = line.split()  # Reject symbolic or unexpected references.
            if (not name.startswith(self.prefix) or not oid(value)
                    or name[len(self.prefix):] not in ("seen", "ready", "fetched")):
                raise ValueError("legacy or invalid reference")
            refs[name[len(self.prefix):]] = value
        if ("seen" in refs) != ("ready" in refs):
            raise ValueError("incomplete state")
        ready = refs.get("ready", BASE)
        seen = refs.get("seen", BASE)
        self.ancestor(BASE, ready)
        self.ancestor(ready, seen)
        return refs, dict(role=self.role, base=BASE, ready=ready, options=self.options(ready),
                          behavior_changed=False, scope="preferences_only", program_status="unknown")

    def ancestor(self, old, new):
        if old != new:
            self.git("merge-base", "--is-ancestor", old, new)

    def options(self, revision):
        row = self.git("ls-tree", "-l", revision, "--", PREFS)
        fields = row.split()
        if (len(fields) != 5 or fields[:2] != [b"100644", b"blob"]
                or fields[4] != PREFS.encode() or int(fields[3]) > 4096):
            raise ValueError("expected a small regular file")
        return validate(self.git("cat-file", "blob", fields[2].decode("ascii")))[self.role]

    def routine(self,revision):
        row=self.git("ls-tree","-l",revision,"--",ROUTINE)
        if not row:
            return "balanced"
        fields=row.split()
        if (len(fields)!=5 or fields[:2]!=[b"100644",b"blob"] or fields[4]!=ROUTINE.encode()
                or int(fields[3])>512):
            raise ValueError("routine file")
        doc=json.loads(self.git("cat-file","blob",fields[2].decode("ascii")),object_pairs_hook=unique)
        if (type(doc) is not dict or set(doc)!={"schema",*ROLES}
                or type(doc["schema"]) is not int or doc["schema"]!=1
                or not all(type(doc[k]) is str and doc[k] in FOCUS for k in ROLES)):
            raise ValueError("unapproved routine")
        return doc[self.role]

    def fetch(self):
        # --get-url is local only. Reject configured URL rewrites.
        if self.git("ls-remote", "--get-url", REMOTE) != REMOTE.encode():
            raise ValueError("unexpected source")
        target = self.prefix + "fetched"
        self.git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head",
                 "--no-auto-maintenance", "--no-recurse-submodules", REMOTE,
                 "refs/heads/" + BRANCH + ":" + target)
        tip = self.git("rev-parse", "--verify", target + "^{commit}").decode("ascii")
        if not oid(tip):
            raise ValueError("invalid revision")
        return tip

    def program_status(self, tip):
        if tip == BASE:
            return "unchanged"
        other = "REVIEW" if self.role == "engine" else "ENGINE"
        exempt = (PREFS, ROUTINE, "README.md", "playbook/README.md", "playbook/" + other + ".md")
        pending = self.git("diff", "--quiet", "--no-renames", "--no-ext-diff",
                           "--no-textconv", BASE, tip, "--", ".",
                           *(":(exclude,literal)" + f for f in exempt), quiet_diff=True)
        return "review_required" if pending else "unchanged"

    def accept(self, refs, tip, ready):
        # Git commits the pair under one transaction, or rejects a stale writer.
        lines = [f"verify HEAD {BASE}", "option no-deref", f"verify {self.prefix}fetched {tip}"]
        for key, new in (("seen", tip), ("ready", ready)):
            old = refs.get(key, "0" * 40)
            lines += ["option no-deref", f"update {self.prefix}{key} {new} {old}"]
        self.git("update-ref", "--stdin", "--create-reflog", "-m", "validated policy",
                 data=("\n".join(lines) + "\n").encode("ascii"))

    def cached(self, refs, result):
        try:
            info = self.mark.stat()
            if (self.mark.resolve() != self.mark or info.st_size > 2048
                    or not 0 <= time.time() - info.st_mtime < TTL):
                return None
            cache = json.loads(self.mark.read_text(encoding="ascii"), object_pairs_hook=unique)
            if (not isinstance(cache, dict) or cache.get("refs") != refs
                    or cache.get("base") != BASE or cache.get("role") != self.role
                    or cache.get("program_status") not in ("unchanged", "review_required", "unknown")):
                return None
            out = dict(result, cached=True, program_status=cache["program_status"])
            if oid(cache.get("observed")):
                out["observed"] = cache["observed"]
            if cache.get("status") == "keep_previous":
                if cache.get("reason") in ("fetch", "lineage", "review", "preferences"):
                    out["reason"] = cache["reason"]
                return dict(out, status="keep_previous")
            if (cache.get("status") in ("unchanged", "ready_next_task")
                    and refs.get("seen") == refs.get("fetched") == out.get("observed")
                    and "seen" in refs):
                return dict(out, status="cached",routine=self.routine(refs["seen"]))
        except ERRORS:
            pass
        return None

    def remember(self, refs, result):
        # Never make the cache authoritative. It carries no options.
        cache = {k: result[k] for k in ("base", "role", "observed", "status", "program_status", "reason")
                 if k in result}
        try:
            with tempfile.NamedTemporaryFile("w", encoding="ascii", dir=self.meta, delete=False) as f:
                json.dump(dict(cache, refs=refs), f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f.name, self.mark)
        except OSError:
            result["cache_error"] = True
        return result

    def inspect(self, refresh=False, *, cache_failures=True):
        refs, result = self.local()
        cache = None if refresh else self.cached(refs, result)
        if cache is not None:
            return cache
        phase = "fetch"
        try:
            tip = self.fetch()
            refs["fetched"] = tip
            result["observed"] = tip
            phase = "lineage"
            self.ancestor(refs.get("seen", BASE), tip)
            phase = "review"
            result["program_status"] = self.program_status(tip)
            phase = "preferences"
            options = result["options"] if tip == result["ready"] else self.options(tip)
            routine = self.routine(tip)
            changed = options != result["options"]
            ready = tip if changed else result["ready"]
            phase = "conflict"
            self.accept(refs, tip, ready)
        except ERRORS:
            if phase == "conflict":
                # A concurrent decision wins. Do not write over its cache.
                _, current = self.local()
                return dict(current, status="keep_previous", reason=phase)
            if phase in ("fetch", "lineage") and "seen" in refs:
                # A failed read cannot clear a previously outstanding review.
                if self.program_status(refs["seen"]) == "review_required":
                    result["program_status"] = "review_required"
            failed=dict(result, status="keep_previous", reason=phase)
            return self.remember(refs,failed) if cache_failures else failed
        refs.update(ready=ready, seen=tip)
        return self.remember(refs, dict(result, status="ready_next_task" if changed else "unchanged",
                                        ready=ready, options=options, routine=routine, behavior_changed=changed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=ROLES)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    try:
        result = Reader(args.repo, args.role).inspect(args.refresh)
    except ERRORS:
        print(json.dumps(dict(role=args.role, status="local_error")))
        return 2
    print(json.dumps(result))
    return int(result["status"] == "keep_previous")


if __name__ == "__main__":
    sys.exit(main())
