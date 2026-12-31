"""Put next to calendar_adapter.py. Run demo.py [--save NEW_FOLDER] on synthetic input only."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import runpy
from threading import Event

from eventlab.replay import check, save, snapshot
from eventlab.session import LiveInbox, Session, terminal

PRIVATE = "接手人的内部交接单736"
START = {"A": "09:10", "B": "13:40"}


def observe(api, target, **options):
    box = LiveInbox()
    adapter = api["bind"](box)
    ready, lines = Event(), []

    def receive(note):
        if PRIVATE in note.text:
            raise AssertionError("不应输出接手人的内容")
        if terminal(note) is not True:
            raise OSError("终端没有确认写出")
        lines.append(note)
        if len(lines) == 2:
            ready.set()
        return True

    session = Session(box, receiver=receive, capture=True, **options)
    originals = api["initial"](adapter)
    with ThreadPoolExecutor(max_workers=1) as pool:
        done = pool.submit(session.run, model=None, max_calls=0)
        try:
            if not ready.wait(5):
                raise TimeoutError("首轮两条提醒尚未写完")
            # A verified source supplies both the ID and the revision. No owner turn.
            change = adapter.post(target, target + ":2030-04-10T07:05:00Z", "cancelled",
                                  summary=PRIVATE + " @我")
            old = originals[("A", "B").index(target)]
            assert change.key == old.key and change.seq > old.seq
            assert change.value == api["INACTIVE"] and PRIVATE not in change.value
        finally:
            box.close()
        stats = done.result(timeout=5)
    assert stats["received"] == 3 and stats["calls"] == stats["answers"] == 0
    assert len(lines) == stats["visible"] == stats["alerts"]
    assert all(n.kind == "push" for n in lines)
    return session, lines, stats


def verify_correction(lines, target):
    assert len(lines) == 3, "两次原提醒后应只有一次更正"
    refs = {}
    for note in lines[:2]:
        assert note.label != "更正" and "样片交接" in note.text
        item, = [i for i, t in START.items() if t in note.text]
        refs[item], = re.findall(r"R[0-9]+", note.text)
    assert set(refs) == set(START) and refs["A"] != refs["B"]
    last = lines[2]
    assert last.label == "更正" and last.admitted == 3
    assert re.findall(r"R[0-9]+", last.text) == [refs[target]]
    assert all(word not in last.text for word in ("样片交接", "2030-04-12", "@我", PRIVATE, *START.values()))
    return refs[target]


def run(api, folder=None):
    if not __debug__:
        raise RuntimeError("不要用 -O 关闭断言")
    if folder is not None:
        folder = Path(folder)
        if str(folder).replace("\\", "/").startswith("//"):
            raise ValueError("仅支持本机目录")
        folder.mkdir(exist_ok=False)
    for target in START:
        print(f"本轮取消 {target}（{START[target]} UTC）", flush=True)
        session, lines, stats = observe(api, target, track_mail=True)
        old_ref = verify_correction(lines, target)
        if folder is None:
            _, info = snapshot(session)  # also replays the captured input boundaries
            assert info["summary"] == stats
        else:
            path = folder / target
            key = save(session, path)
            assert check(path, expected=key) == (stats, key)
        print(f"{target} 仅更正原编号 {old_ref}，实收及回放一致")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", type=Path)
    args = parser.parse_args()
    run(runpy.run_path(str(Path(__file__).with_name("calendar_adapter.py"))), args.save)
