"""Decode one small message in memory. Only the trusted host owns the posting port."""
from email import policy
from email.errors import MessageError
from email.parser import BytesParser
import re


def _header(part, name):
    fields = part.get_all(name, [])
    if len(fields) > 1 or (fields and fields[0].defects):
        raise ValueError("邮件头重复或无法解析")
    return str(fields[0]) if fields else ""


def _plain(part, depth=0):
    if depth > 6:
        raise ValueError("邮件层级过多")
    _header(part, "Content-Type")
    _header(part, "Content-Disposition")
    if part.get_content_disposition() not in (None, "inline") or part.get_filename() is not None:
        return
    kind = part.get_content_type()
    if kind in ("multipart/mixed", "multipart/alternative"):
        for child in part.iter_parts():
            yield from _plain(child, depth + 1)
    elif kind == "text/plain" and not part.is_multipart():
        yield part  # Never descend into an embedded message or open a file.


def decode_mail(raw: bytes) -> str:
    """Return the decoded subject (if any) and one plain body. Reject instead of truncating."""
    if type(raw) is not bytes or not 0 < len(raw) <= 65536:
        raise ValueError("请传入一封不超过 64 KiB 的邮件字节")
    try:
        mail = BytesParser(policy=policy.strict).parsebytes(raw)
        if mail.get_unixfrom() or sum(1 for _ in mail.walk()) > 32:
            raise ValueError("不支持信箱归档或过多分段")
        body, = _plain(mail)
        encoding = _header(body, "Content-Transfer-Encoding").strip().lower() or "7bit"
        charset = body.get_content_charset("us-ascii")
        if encoding not in {"7bit", "8bit", "quoted-printable", "base64"}:
            raise ValueError("不支持此传输编码")
        if charset not in {"us-ascii", "ascii", "utf-8", "utf8", "gb2312", "gbk", "gb18030"}:
            raise ValueError("不支持此字符集")
        if encoding == "quoted-printable" and re.search(
                r"=(?![0-9a-fA-F]{2}|\r?\n)", body.get_payload()):
            raise ValueError("无效转义")
        payload = body.get_payload(decode=True)
        if encoding == "7bit" and not payload.isascii():
            raise ValueError("无效的七位编码")
        text = payload.decode(charset).replace("\r\n", "\n").removesuffix("\n")
        subject = _header(mail, "Subject")
        value = f"主题「{subject}」 · {text}" if subject else text
        if (not text.strip() or not subject.isprintable() or len(value) > 2000
                or any(not c.isprintable() and c not in "\n\t" for c in text)):
            raise ValueError("没有可显示的完整正文")
        return value
    except (MessageError, ValueError, LookupError, RecursionError, OverflowError, TypeError):
        raise ValueError("请提供一封格式受支持、只有一份纯文本正文的短邮件") from None


def post_eml(port, raw: bytes, *, key: str, seq: int, direct: bool, timeout=1.0):
    """Use box.mailbox(alias) with explicit_recipients=True. Return SDK admission only."""
    if type(direct) is not bool:
        raise TypeError("请由宿主明确给出直送标记")
    return port.post(key, seq, decode_mail(raw), direct=direct, timeout=timeout)
