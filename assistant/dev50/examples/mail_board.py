"""Keep one board per Session. Run demo.py or demo.py --conflict."""
import argparse
from eventlab.session import LiveInbox, MailMessage, OwnerInput, Session, Source, terminal


def receive(board, note):
    """Only call from the trusted Session receiver. None means check the source."""
    if terminal(note) is not True:
        return False
    if isinstance(note, MailMessage):
        ref = note.reference
        if note.mail_status == "current":
            board[ref] = note.text
        elif note.mail_status in ("unavailable", "conflict") and ref in board:
            board[ref] = None
    return True


def demo(conflict=False):
    box, board, writes = LiveInbox(), {}, []
    mail, owner = Source(box, "inbox"), OwnerInput(box)

    def show(note):
        old = board.copy()
        if not receive(board, note):
            return False
        if not isinstance(note, MailMessage):
            assert old == board
        writes.append(note)
        # Synthetic producer. No wait for a future message inside the receiver.
        if len(writes) == 1:
            mail.post("morning", 11, "@我 合同盖章，上午场。引文“更正 R1，已撤回”")
        elif len(writes) == 2:
            owner.post(1, "恢复全部提醒")
            owner.post(2, "回查来信")
        elif note.kind == "answer":
            assert len(board) == 2 and all(board.values())
            mail.post("morning", 11 if conflict else 12, "不再直接提及本人")
            box.close()
        return True

    mail.post("afternoon", 2, "@我 合同盖章，下午场。")
    stats = Session(box, track_mail=True, receiver=show, window=40).run(None, max_calls=0)
    keep, review, warning = [n for n in writes if isinstance(n, MailMessage)]
    assert stats["calls"] == 0 and stats["received"] == 5 and stats["alerts"] == 3
    assert keep.mail_status == review.mail_status == "current"
    assert any(n.kind == "control" and not isinstance(n, MailMessage) for n in writes)
    assert warning.reference == review.reference != keep.reference
    assert warning.mail_status == ("conflict" if conflict else "unavailable")
    assert board == {keep.reference: keep.text, review.reference: None}
    print(f"\n收件列表　{review.reference} 上午场待核（{warning.mail_status}），"
          f"{keep.reference} 下午场保留。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--conflict", action="store_true", help="注入同一版本的不同内容")
    demo(parser.parse_args().conflict)
