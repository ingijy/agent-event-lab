"""Replay the same trusted source facts and actual owner commands through both ports."""
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent


def main():
    replay = runpy.run_path(str(HERE / "focus_replay.py"))
    plan = replay["read"](HERE / "focus-plan.json")
    traces = []
    for route in ("notify", "refresh"):
        run = replay["collect"](dict(plan, route=route))
        assert "error" not in run and not run["tail"]
        assert all(step["settled"] for step in run["steps"])
        rows = [r["notes"] for r in run["steps"]]
        assert len(rows) == 11
        assert "采用关注 1" in rows[0][0]["text"]
        assert "已关注" in rows[1][0]["text"]
        assert not rows[2]
        for i, kind, ref, fact in ((3, "push", "F1", "西厅"), (4, "answer", "F1", "西厅"),
                                   (5, "push", "F2", "南厅"), (7, "push", "F2", "已变化")):
            item, = rows[i]
            assert item["kind"] == kind and item["reference"] == ref and fact in item["text"], item
        assert "原 F1 已失效" in rows[5][0]["text"]
        assert all("未读取正文" in rows[i][0]["text"] for i in (6, 8))
        assert all(not any(s in str(rows[i]) for s in ("西厅", "南厅")) for i in (6, 7, 8))
        assert "没有关注" in rows[-1][0]["text"]
        traces.append(rows)
    assert traces[0] == traces[1]
    print("换入口对照通过。旧编号没有指向新原文，撤权后只更正，不再读正文。")


if __name__ == "__main__":
    main()
