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

    # 在同一 dev50 上，宿主明确声明暂缺。缺失不能作完成。
    states = dict(open="open", done="done", gone="cancelled", gap="unverified")
    return Feed(get, permit, states=states), Watch(">", 0, "两项比对")
