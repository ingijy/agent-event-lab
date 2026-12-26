"""Read one Git revision. Never check out or execute a remote file."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
REMOTE = "https://github.com/ingijy/agent-event-lab.git"
BRANCH = "coordination"
PREFS = "playbook/preferences.json"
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
    if not isinstance(data, dict) or set(data) != {"protocol", "engine", "review"}:
        raise ValueError("roles")
    if data["protocol"] != "AEL51-native-4":
        raise ValueError("protocol")
    for role in ("engine", "review"):
        obj = data[role]
        if not isinstance(obj, dict) or set(obj) != set(KEYS):
            raise ValueError("options")
        if any(obj[k] not in values for k, values in KEYS.items()):
            raise ValueError("unknown value")
    return data


def git(*args):
    return subprocess.run(
        ["git", "-C", str(ROOT), *args], check=True, timeout=20,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"}
    ).stdout


def rev(name):
    return git("rev-parse", "--verify", name + "^{commit}").decode("ascii").strip()


def settings(sha, role):
    return validate(git("show", sha + ":" + PREFS))[role]


def remember(path, result):
    # Cache failures too. A retry must not turn a pending review into success.
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as tmp:
        json.dump({k: result[k] for k in ("status", "base", "ready", "observed") if k in result}, tmp)
    os.replace(tmp.name, path)
    return result


def inspect(role, refresh=False):
    # Use a dedicated, reviewed checkout. The baseline is never updated here.
    if git("symbolic-ref", "--short", "HEAD").strip() != BRANCH.encode():
        raise ValueError("wrong branch")
    base = rev("HEAD")
    if git("status", "--porcelain", "--untracked-files=no", "--", "playbook"):
        raise ValueError("modified checkout")
    ref = "refs/ael51/" + role + "/ready"
    exists = git("for-each-ref", "--format=%(refname)", ref).decode().splitlines()
    last = rev(ref) if ref in exists else base
    git("merge-base", "--is-ancestor", base, last)
    result = {"role": role, "base": base, "ready": last, "options": settings(last, role)}
    mark = Path(git("rev-parse", "--absolute-git-dir").decode("utf-8").strip()) / ("ael51-" + role + ".checked")
    if not refresh and mark.exists() and 0 <= time.time() - mark.stat().st_mtime < 900:
        previous = json.loads(mark.read_text(encoding="utf-8"))
        if previous["base"] == base and previous["ready"] == last:
            if previous["status"] in ("review_required", "keep_previous"):
                return dict(result, status=previous["status"], cached=True)
            return dict(result, status="cached")
    try:
        # No merge, checkout, ref from a message, or hook installation.
        fetched = "refs/ael51/" + role + "/fetched"
        git("-c", "credential.helper=", "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
            REMOTE, "refs/heads/" + BRANCH + ":" + fetched)
        tip = rev(fetched)
        result["observed"] = tip
        if tip == last:
            return remember(mark, dict(result, status="unchanged"))
        git("merge-base", "--is-ancestor", last, tip)
        # Only allow preferences, display docs, validation tests and the other role's guide.
        # Any other effective difference is left for a local review.
        allowed = {"README.md", "playbook/README.md", PREFS,
                   "playbook/test_sync.py", "playbook/" + ("REVIEW" if role == "engine" else "ENGINE") + ".md"}
        diff = git("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base, tip)
        if any(p not in {s.encode() for s in allowed} for p in diff.split(b"\0") if p):
            return remember(mark, dict(result, status="review_required"))
        if not git("ls-tree", tip, "--", PREFS).startswith(b"100644 blob "):
            raise ValueError("expected a regular file")
        proposed = settings(tip, role)
        old = last if ref in exists else "0" * len(base)
        git("update-ref", "--create-reflog", "-m", "validated preferences", ref, tip, old)
        result.update(status="ready_next_task", ready=tip, options=proposed)
        return remember(mark, result)
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return remember(mark, dict(result, status="keep_previous"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["engine", "review"])
    parser.add_argument("--refresh", action="store_true", help="ignore 15-minute cache")
    args = parser.parse_args()
    try:
        result = inspect(args.role, args.refresh)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, RecursionError):
        print("Local checkout or baseline check failed. Keep existing rules.", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result["status"] in ("keep_previous", "review_required") else 0


if __name__ == "__main__":
    sys.exit(main())
