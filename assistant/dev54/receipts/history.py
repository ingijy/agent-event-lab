"""Record first, then judge each route from accepted receipts only."""
from pathlib import Path
from importlib.metadata import version
import json
import runpy
import sys


def save(path, obj):
    with path.open("x",encoding="utf-8",newline="\n") as f:
        json.dump(obj,f,ensure_ascii=False,sort_keys=True,indent=2)
        f.write("\n")


def observe(source, destination, paths):
    runner = runpy.run_path(str(Path(__file__).with_name("obligations.py")))
    for route in paths:
        save(destination/(route+".json"), runner["collect"](source/"stories.json",route))


def evaluate(source, destination, paths):
    runner = runpy.run_path(str(Path(__file__).with_name("score_history.py")))
    for route in paths:
        doc = json.loads((destination/(route+".json")).read_bytes())
        assert doc["route"] == route
        score = runner["evaluate"](source/"stories.json", source/"keys.json", doc)
        save(destination/(route+".grade.json"),score)
        print(route, score["totals"], flush=True)


if __name__ == "__main__":
    if not __debug__ or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit("Run with -I -B and without -O")
    if sys.argv[1] not in ("observe","evaluate"):
        raise SystemExit("Choose observe or evaluate")
    src, out = map(Path,sys.argv[2:4])
    routes = ["table"] if sys.argv[4:]==["table"] else ["notify","refresh"]
    if sys.argv[1] == "observe":
        out.mkdir(exist_ok=False)
        if "table" not in routes:
            print("SDK",version("agent-event-lab"),flush=True)
        observe(src,out,routes)
    else:
        evaluate(src,out,routes)
