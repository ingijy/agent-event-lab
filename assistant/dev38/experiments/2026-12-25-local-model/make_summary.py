"""Rebuild summary.json from the committed raw matrices without touching them."""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from summarize import summarize

MODELS = {
    "llama32-3b": "llama3.2:latest (3.2B, Q4_K_M)",
    "llama31-8b": "llama3.1:8b (8.0B, Q4_K_M)",
    "mistral-nemo-12b": "mistral-nemo:12b (12.2B, Q4_0)",
}


def build():
    out = {
        "schema": 2,
        "date": "2026-12-25",
        "setup": {
            "host": "Windows 11 build 26200", "cpu": "Intel Core i7-14650HX",
            "gpu": "NVIDIA GeForce RTX 5070 Ti Laptop GPU, 12,227 MiB", "ram_gb": 31.7,
            "ollama_version": "0.24.0", "endpoint": "http://127.0.0.1:11434",
            "context_length": 4096, "slots": 1, "window_ms": 400, "temperature": 0,
            "max_tokens": 256, "stream_include_usage": True, "warmup_excluded_from_metrics": True,
        },
        "models": {},
    }
    for tag, label in MODELS.items():
        model = {"label": label}
        for rep in ("r1", "r2"):
            model[f"baseline_{rep}"] = summarize(HERE / "data" / f"matrix-{tag}-{rep}.jsonl")["methods"]
            model[f"rule_first_{rep}"] = summarize(HERE / "data" / f"matrix-{tag}-rulefirst-{rep}.jsonl")["methods"]
        out["models"][tag] = model
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, help="write to a new path; existing files are refused")
    args = ap.parse_args()
    text = json.dumps(build(), ensure_ascii=False, indent=2) + "\n"
    if args.out:
        with args.out.open("x", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
