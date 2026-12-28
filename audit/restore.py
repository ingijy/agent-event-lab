"""Optional local SessionStart handler. Install only from a reviewed, protected copy."""
import json
import hashlib
import os
import time
from pathlib import Path
import re
import sys

ROLES = ("engine", "review")
PREFS = {
    "report": ("brief","evidence_first","detailed"),
    "priority": ("user_impact","counterexample","integration"),
    "reasoning": ("by_risk","inherit","strong_for_decisions")
}


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError()
    return dict(pairs)


def read(path):
    if path.resolve(strict=True) != path or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError()
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def preference(folder, role):
    # Do not copy arbitrary notes, peer data, work summaries or instructions into a hook.
    try:
        d = read(folder / "preferences.json")
        opts = d["options"]
        if (d["role"] == role and d["status"] in ("unchanged","cached","ready_next_task")
                and re.fullmatch("[0-9a-f]{40}",d["ready"]) and d["ready"] != "0"*40
                and set(opts)==set(PREFS) and all(opts[k] in allowed for k,allowed in PREFS.items())):
            focus={"team":"有益时续派并核整合。","economy":"按变化复用证据。","outcomes":"先验用户实收。"}
            suffix=focus.get(d.get("routine"),"") if type(d.get("routine")) is str else ""
            return suffix+"本机已核偏好 " + d["ready"][:8] + " " + " ".join(opts[k] for k in PREFS)
    except (OSError,ValueError,TypeError,KeyError,RecursionError,RuntimeError):
        pass
    return "偏好待核，沿用原票，下次正常开工核对。"


def restore(event, root, role, session, receipt=None):
    if (event.get("hook_event_name") != "SessionStart" or event.get("source") != "compact"
            or event.get("session_id") != session or event.get("agent_id") or event.get("agent_type")
            or role not in ROLES or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",session)):
        return {}
    if not root.is_absolute() or root.resolve(strict=True)!=root:
        return {}
    folder = root / role
    def stopped():
        return any((root / flag).exists() for flag in ("STOP","STOP-"+role))
    if stopped():
        return {}
    cfg = read(folder / "local.json")
    if cfg["role"] != role or cfg["scope"]["roots"] != {role:session}:
        return {}
    # Same trust and access controls as the hook itself. Never load text from the project.
    core = read(Path(__file__).resolve().with_name("restore.core.json"))
    if (set(core) != {"common", *ROLES} or
            any(type(v) is not str or not v.strip() or not v.isprintable() for v in core.values()) or
            len(core["common"]) + max(len(core[k]) for k in ROLES) > 450):
        raise ValueError()
    message = core["common"] + core[role] + preference(folder,role)
    if stopped():
        return {}
    if receipt is not None and cfg.get("restore_receipt") is True:
        receipt.update(role=role,core=hashlib.sha256(json.dumps(core,sort_keys=True).encode()).hexdigest())
    return {"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":message}}


if __name__ == "__main__":
    receipt={}
    try:
        _,root,role,session = sys.argv
        data = sys.stdin.buffer.read(65537)
        if len(data)>65536:
            raise ValueError()
        response = restore(json.loads(data,object_pairs_hook=unique),Path(root),role,session,receipt)
    except Exception:
        response = {"systemMessage":"5.1 恢复配置待核，不变更原有决定。"}
    print(json.dumps(response),flush=True)
    # Output emitted, not proof of injection, comprehension, or decisions.
    if receipt and "hookSpecificOutput" in response:
        try:
            folder=Path(root)/role
            if folder.resolve()==folder and not any((Path(root)/k).exists() for k in ("STOP","STOP-"+role)):
                tmp=folder/("restore-"+os.urandom(8).hex()+".part")
                with tmp.open("x",encoding="ascii") as f:
                    json.dump(dict(receipt,at=int(time.time())),f)
                os.replace(tmp,folder/"restore-last.json")
        except (OSError,RuntimeError):
            pass
