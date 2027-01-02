"""Try the same read, consent and local write schedule in one installed kit."""
from pathlib import Path
from hashlib import sha256
from contextlib import redirect_stdout
from io import StringIO
import json, sys, runpy

HERE = Path(__file__).resolve().parent
PINS = {
    "focus_receipt.py": "bda12e58d966706f77c817edc9641d5475b691dcb1c940e39ff152219067d6cf",
    "withdrawals.py": "4102b9301c83ef9726a26f9821c0e878e71a4c2eef01932716e19f28993a5d10"
}
def read(p):
    return sha256(p.read_bytes()).hexdigest()

def measure(where, mode):
    expected = {"bf392abf8912e42b5c8bc7fd7388154bf1b8a8ff0a56ba8c5d5fb247a4f4e01f":
                ("0.4.0.dev54","9f881811459fbc813ec2a7527e35fd69fd5c8ddec45d0582dc61d999e771efb3")}
    checker = where / "验安装.py"
    version, wheel = expected[read(checker)]
    with redirect_stdout(StringIO()):
        runpy.run_path(str(checker))["verify_install"]()
    if not all(read(HERE / p) == pin for p, pin in PINS.items()):
        raise ValueError("unexpected measurement script")
    current = version == "0.4.0.dev54"
    if mode == "focus":
        run = runpy.run_path(str(HERE / "focus_receipt.py"))["run"]
        rows = [run("sync")]
        if current:
            rows += [run("written")]
    elif mode == "restore":
        run = runpy.run_path(str(HERE / "withdrawals.py"))["run"]
        rows = []
        for n in (1, 2):
            pairs = [("expiry", False, "get")]
            if current:
                pairs.extend([("expiry", True, "get"), ("expiry", True, "permit"),
                              ("pause", True, "get")])
            for case, many, delay in pairs:
                rows.append(run(case=case, urgent_on_ready=True, batched=many,
                                read_ms=50, write_ms=120, slots=n, mode=delay))
    else:
        raise ValueError("choose focus or restore")
    return dict(version=version, wheel_sha256=wheel, driver=read(Path(__file__)),
                inputs=PINS, mode=mode, runs=rows)

if __name__=="__main__":
    if not (__debug__ and sys.flags.isolated and sys.dont_write_bytecode):
        raise SystemExit("run with python -I -B -X utf8")
    print(json.dumps(measure(Path(sys.argv[1]).resolve(),sys.argv[2]),
                     ensure_ascii=False,allow_nan=False,indent=2))
