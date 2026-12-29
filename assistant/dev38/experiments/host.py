"""A disposable, local-only Ollama process for the GPU experiments (optional psutil)."""
import http.client
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path


def gpu():
    query = "name,driver_version,memory.total,memory.free,utilization.gpu,temperature.gpu"
    raw = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=" + query, "--format=csv,noheader,nounits"],
        timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).decode("utf-8").strip()
    if "\n" in raw:
        raise RuntimeError("expected one GPU; select and document a device first")
    name, driver, total, free, load, temp = raw.split(", ")
    return dict(gpu=name, driver=driver, total_mib=int(total), free_mib=int(free),
                load_pct=int(load), temp_c=int(temp))


def request(port, path, body=None, timeout=5):
    with_api = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        with_api.request("POST" if body is not None else "GET", "/api/" + path,
                         None if body is None else json.dumps(body).encode(),
                         {"Content-Type": "application/json"})
        response = with_api.getresponse()
        if response.status != 200:
            raise RuntimeError(f"local /api/{path} HTTP {response.status}")
        return json.loads(response.read())
    finally:
        with_api.close()


def current_model(port, digest, device="cuda"):
    models = request(port, "ps")["models"]
    if len(models) != 1 or models[0]["digest"] != digest:
        raise RuntimeError("local model changed during measurement")
    m = models[0]
    if device == "cuda" and (not m["size_vram"] or m["size_vram"] < m["size"]):
        raise RuntimeError("experiment requires full GPU residency")
    if device == "cpu" and m["size_vram"] != 0:
        raise RuntimeError("expected CPU residency")
    return {k: m[k] for k in ("size", "size_vram", "context_length") if k in m}


def preflight(psutil, backend="cuda"):
    ram = psutil.virtual_memory()
    battery = psutil.sensors_battery()
    device = gpu() if backend == "cuda" else {}
    minimum = 1500 if backend == "cuda" else 4200
    if ram.available < minimum * 2**20 or (battery and not battery.power_plugged):
        raise RuntimeError("low available RAM or on battery")
    if backend == "cuda" and (device["free_mib"] < 3700 or device["temp_c"] >= 83):
        raise RuntimeError("insufficient GPU headroom")
    return dict(device, ram_mib=ram.total // 2**20, available_mib=ram.available // 2**20)


def close_owned(proc, port, name, digest, exe):
    """Wait for Ollama to reap its runner. Never target a desktop process by name."""
    import psutil

    if proc.poll() is not None:
        return
    runners = []
    for child in psutil.Process(proc.pid).children():
        try:
            if child.cmdline()[1:2] == ["runner"] and Path(child.exe()).samefile(exe):
                runners.append(child)
        except psutil.NoSuchProcess:
            pass
    try:
        if digest and any(m["digest"] == digest for m in request(port, "ps")["models"]):
            request(port, "generate", {"model": name, "keep_alive": 0, "stream": False}, 20)
            psutil.wait_procs(runners, timeout=8)
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=15)
        _, alive = psutil.wait_procs(runners, timeout=2)
        for child in alive:
            # On Windows the listener can survive its parent. psutil guards PID reuse.
            if child.is_running() and child.ppid() == proc.pid and not any(
                    c.status == "ESTABLISHED" for c in child.net_connections()):
                child.terminate()
                child.wait(timeout=8)
        if any(p.is_running() for p in runners):
            raise RuntimeError("an experiment runner is still alive; inspect before reuse")


@contextmanager
def session(name, slots=1, context=4096, *, device="cuda"):
    """Never use the desktop service, fetch weights, edit settings or touch other jobs."""
    import psutil

    if slots not in (1, 2) or context != 4096 or device not in ("cuda", "cpu"):
        raise ValueError("unsupported host configuration")
    if name not in ("llama3.2:latest", "llama3.1:8b"):
        raise ValueError("only pre-checked local experiment models are allowed")
    exe = shutil.which("ollama")
    if not exe:
        raise RuntimeError("Ollama is not installed")
    root = Path(os.environ.get("OLLAMA_MODELS", Path.home() / ".ollama" / "models"))
    path = root / "manifests" / "registry.ollama.ai" / "library" / Path(*name.split(":"))
    if not path.is_file():
        raise ValueError("missing local manifest")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if device == "cpu" and (name != "llama3.2:latest" or slots != 1):
        raise ValueError("the CPU control uses one slot on the smaller model")
    before = preflight(psutil, device)
    if device == "cuda" and before["free_mib"] < (6500 if name == "llama3.1:8b" else 3700) + 600 * (slots - 1):
        raise RuntimeError("insufficient VRAM for requested model")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, OLLAMA_HOST=f"127.0.0.1:{port}", OLLAMA_NO_CLOUD="1",
               OLLAMA_NOPRUNE="1", OLLAMA_NUM_PARALLEL=str(slots), OLLAMA_MAX_LOADED_MODELS="1",
               OLLAMA_CONTEXT_LENGTH=str(context), OLLAMA_KEEP_ALIVE="2m")
    if device == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = "-1"
    proc = subprocess.Popen([exe, "serve"], env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    log = deque(maxlen=80)
    warnings = []
    parallel = []

    def drain():
        for line in proc.stdout:
            message = line.decode("utf-8", "replace").lower()
            log.append(message)
            if "truncating" in message or "truncated input" in message:
                warnings.append("input_truncation")
            if "env=" not in message:
                for match in re.finditer(r"\b(?:parallel|n_seq_max)\s*[=: ]\s*(\d+)\b", message):
                    value = int(match[1])
                    if value not in parallel:
                        parallel.append(value)

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    verified = False
    try:
        for _ in range(250):
            if proc.poll() is not None:
                raise RuntimeError("private server exited")
            lines = list(log)
            if any("inference compute" in s for s in lines):
                break
            time.sleep(.1)
        else:
            raise RuntimeError("GPU discovery timed out")
        if not any("listening on 127.0.0.1:" + str(port) in s for s in lines):
            raise RuntimeError("could not confirm private listener")
        if not any("cloud disabled: true" in s for s in lines):
            raise RuntimeError("could not verify cloud disabled")
        if not any("inference compute" in s and "library=" + device in s for s in lines):
            raise RuntimeError("requested backend unavailable in this process")
        row, = [m for m in request(port, "tags")["models"] if m["name"] == name and m["digest"] == digest]
        verified = True
        info = dict(model=name, sha256=digest, quantization=row["details"]["quantization_level"],
                    version=request(port, "version")["version"], slots=slots, context=context,
                    python=sys.version.split()[0], platform=sys.platform, cloud=False, device=device, before=before,
                    runner_parallel=parallel)
        yield port, info, proc, warnings
    finally:
        try:
            close_owned(proc, port, name, digest if verified else None, exe)
        finally:
            reader.join(3)
            proc.stdout.close()
