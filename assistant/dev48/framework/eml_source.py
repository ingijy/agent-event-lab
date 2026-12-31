"""Map small single-part RFC messages to immutable, unassigned facts."""
from email import policy
from email.parser import BytesParser
from types import MappingProxyType


def from_eml(raw: bytes, version: int):
    """Call outside Feed callbacks. Version and item identity belong to the host."""
    if type(version) is not int or not 1 <= version < 2**63:
        raise ValueError("invalid host revision")
    if type(raw) is not bytes or len(raw) > 65536:
        raise ValueError("expected at most 64 KiB of mail bytes")
    msg = BytesParser(policy=policy.strict).parsebytes(raw)
    if (msg.get_content_type() != "text/plain" or msg.is_multipart()
            or msg.get_content_disposition() == "attachment" or msg.get_filename()):
        raise ValueError("need a standalone plain text message")
    for field in ("Subject", "Message-ID", "Content-Type", "Content-Transfer-Encoding",
                  "Content-Disposition"):
        headers = msg.get_all(field, ())
        if len(headers) > 1 or any(h.defects for h in headers):
            raise ValueError("ambiguous mail headers")
    if msg.get("Content-Transfer-Encoding", "7bit").lower() not in {
            "7bit", "8bit", "base64", "quoted-printable"}:
        raise ValueError("unsupported transfer encoding")
    subject = str(msg.get("Subject", ""))
    body = msg.get_content(errors="strict").rstrip("\r\n")
    text = " ⏎ ".join(([subject] if subject else []) + body.splitlines()).replace("\t", " ")
    if not text.strip() or not text.isprintable() or len(text) > 2000 or "\ufffd" in text:
        raise ValueError("original cannot fit a single readable fact")
    return MappingProxyType({"version": version, "text": text,
                             "message_id": str(msg.get("Message-ID", ""))})
