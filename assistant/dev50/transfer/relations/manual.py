from operator import eq, ge, gt, le, lt, ne

from eventlab.facts import Feed, Watch


def build(rows, permit, op):
    compare = {"<": lt, "<=": le, "==": eq, "!=": ne, ">=": ge, ">": gt}[op]

    def get(key):
        r = rows[key]
        value = None
        if r["step"] == "open":
            a, b = r["a"], r["b"]
            if type(a) is int and type(b) is int and min(a, b) >= 0:
                value = int(compare(a, b))
        return dict(version=r["rev"], participants=tuple(r["staff"]),
                    state=r["step"], until=r["until"], value=value)

    # dev49 没有 gap 状态。保留版本，缺测用 open + None，不能据此认定办结或撤销。
    states = dict(open="open", done="done", gone="cancelled", gap="open")
    return Feed(get, permit, states=states), Watch(">", 0, "两项比对")
