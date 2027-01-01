"""Two successive changes and a final settlement. No provider or wall clock."""
from itertools import product
from pathlib import Path
from collections import Counter
import json
import runpy
from hashlib import sha256


def data():
    options = []
    for code, text, state, who in (("live","交付红样片。","active","me"),
                                   ("revised","交付蓝样片。","active","me"),
                                   ("stop","交付红样片。","active","other")):
        for read, push, invalidate in product((True,False),repeat=3):
            options.append((code, dict(text=text, state=state, assignee=who,
                                      read=read,push=push,invalidate=invalidate)))
    options.append(("unknown", dict(text="",state="unverified",assignee=None,
                                    read=False,push=False,invalidate=False)))
    stories, keys = [], {}
    for i, (a,b) in enumerate(product(options, repeat=2)):
        pairs = [options[0], a, b, ("stop",dict(options[0][1],state="done"))]
        k = str(i)
        stories.append({"id":k, "steps":[s for _,s in pairs]})
        keys[k] = [code for code,_ in pairs]
    return stories, keys


class AsFile:
    def __init__(self, doc):
        self.content = json.dumps(doc,ensure_ascii=False,sort_keys=True).encode("utf-8")

    def read_bytes(self):
        return self.content


def check(root, route="notify"):
    stories, keys = data()
    app = runpy.run_path(str(root/"obligations.py"))
    score = runpy.run_path(str(root/"score_history.py"))["evaluate"]
    src, facts = AsFile(stories), AsFile(keys)
    result = app["collect"](src, route)
    report = score(src, facts, result)
    missed = {r["story"] for r in report["failures"]}
    return dict(input=result["input"], totals=report["totals"], failures=report["failures"],
                observations=sha256(AsFile(result["receipts"]).content).hexdigest(),
                examples=[dict(s, receipts=result["receipts"][s["id"]])
                          for s in stories if s["id"] in missed][:5])


if __name__=="__main__":
    print(json.dumps(check(Path(__file__).resolve().parent),ensure_ascii=False))
