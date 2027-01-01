"""Pinned entry point. Run with the installed kit's Python, -I -B -X utf8."""
from hashlib import sha256
import json
from pathlib import Path
import runpy


ROOT = Path(__file__).resolve().parent
INDEX = "c7ff4d9436ae6ef31e65dcc1cbc510d4e12c53f89808e89ec39579e76947c65f"
REVIEW = "2985d538dfe50b88306e55e3574ef3623a7b81223f2e74395dfec50d580dedda"


def load(name, pin):
    path = ROOT / name
    if path.resolve() != path or not path.is_file():
        raise ValueError(name)
    data = path.read_bytes()
    if sha256(data).hexdigest() != pin:
        raise ValueError(name)
    return data


if __name__ == "__main__":
    pins = json.loads(load("index.json", INDEX))
    if pins["index"]["review.py"] != REVIEW:
        raise ValueError("review.py")
    for name, pin in pins["index"].items():
        load(name, pin)
    runpy.run_path(str(ROOT / "review.py"))["main"](pins)
