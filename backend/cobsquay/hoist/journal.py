"""吊次日志（cut-13）：追加写行、CRC 校验，半行可识别。

日志行格式（每行以换行结束）::

    QY13|berth=2|seq=5|sha=<sha16>|feed=41|state=confirmed|crc=<crc32>

- 只有 CRC 通过且 ``state=confirmed`` 的行才算已确认序。
- 断电造成的半行（末尾无换行或字段残缺）不计入已确认序，只登记为 torn。
- 已确认序只增不减，任何恢复路径都不许回缩。
"""

from __future__ import annotations

import hashlib
import os
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PREFIX = "QY13"
CASE_ID = "QY-LOG-RESUME-13"
STATE_CONFIRMED = "confirmed"
STATE_VOID = "void"


def journal_path() -> str:
    explicit = os.environ.get("COBSQUAY_JOURNAL")
    if explicit:
        return explicit
    from cobsquay import db

    return f"{db.db_path()}.log"


def payload_sha(payload_hex: str) -> str:
    try:
        data = bytes.fromhex(payload_hex.replace(" ", ""))
    except ValueError:
        data = payload_hex.encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


def _crc(body: str) -> str:
    return f"{zlib.crc32(body.encode('utf-8')):08x}"


def format_line(
    *, berth_id: int, seq: int, sha: str, feed_id: int, state: str, version_id: int | None = 1
) -> str:
    body = (
        f"{PREFIX}|berth={berth_id}|seq={seq}|sha={sha}|feed={feed_id}"
        f"|state={state}|ver={version_id if version_id is not None else 0}"
    )
    return f"{body}|crc={_crc(body)}"


def _append(raw: str) -> None:
    path = journal_path()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o644)
    try:
        os.write(fd, raw.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)


def append_confirmed(*, berth_id: int, seq: int, sha: str, feed_id: int, version_id: int | None = 1) -> None:
    """先落日志再提交正式行：断电最多丢正式行，绝不丢已确认序。"""
    line = format_line(
        berth_id=berth_id,
        seq=seq,
        sha=sha,
        feed_id=feed_id,
        state=STATE_CONFIRMED,
        version_id=version_id,
    )
    _append(line + "\n")


def append_void(*, berth_id: int, seq: int, sha: str, feed_id: int, version_id: int | None = 1) -> None:
    """正式行提交失败时撤销本次日志行，避免留下无正式行的已确认序。"""
    line = format_line(
        berth_id=berth_id,
        seq=seq,
        sha=sha,
        feed_id=feed_id,
        state=STATE_VOID,
        version_id=version_id,
    )
    _append(line + "\n")


@dataclass
class JournalRecord:
    berth_id: int
    seq: int
    sha: str
    feed_id: int
    state: str
    version_id: int = 0


@dataclass
class ParsedJournal:
    records: list[JournalRecord] = field(default_factory=list)
    torn_lines: int = 0
    corrupt_lines: int = 0
    torn_tail: str = ""
    corrupt_detail: list[str] = field(default_factory=list)
    odd_lines: list[str] = field(default_factory=list)

    def records_for(self, berth_id: int) -> list[JournalRecord]:
        return [r for r in self.records if r.berth_id == berth_id]

    def confirmed_max(self, berth_id: int | None = None) -> int:
        rows = self.records if berth_id is None else self.records_for(berth_id)
        confirmed = [r.seq for r in rows if r.state == STATE_CONFIRMED]
        return max(confirmed) if confirmed else 0

    def odd_for(self, berth_id: int) -> int:
        """本泊位相关的半行/坏行数：带本泊位标记或无法归属的都算。"""
        marker = f"berth={berth_id}"
        return sum(1 for line in self.odd_lines if marker in line or "berth=" not in line)


def _parse_line(line: str) -> tuple[JournalRecord | None, str | None]:
    parts = line.split("|")
    if len(parts) != 8 or parts[0] != PREFIX:
        return None, "shape"
    try:
        body = "|".join(parts[:7])
        if parts[7] != f"crc={_crc(body)}":
            return None, "crc"
        fields: dict[str, str] = {}
        for chunk in parts[1:7]:
            key, _, value = chunk.partition("=")
            fields[key] = value
        if not {"berth", "seq", "sha", "feed", "state", "ver"} <= fields.keys():
            return None, "shape"
        if fields["state"] not in {STATE_CONFIRMED, STATE_VOID}:
            return None, "state"
        return (
            JournalRecord(
                berth_id=int(fields["berth"]),
                seq=int(fields["seq"]),
                sha=fields["sha"],
                feed_id=int(fields["feed"]),
                state=fields["state"],
                version_id=int(fields["ver"]),
            ),
            None,
        )
    except (ValueError, TypeError):
        return None, "value"


def parse_text(text: str) -> ParsedJournal:
    """解析日志文本；末行无换行视为断电半行，不计确认。"""
    parsed = ParsedJournal()
    if not text:
        return parsed
    lines = text.split("\n")
    if lines and lines[-1] != "":
        parsed.torn_lines = 1
        parsed.torn_tail = lines[-1]
        parsed.odd_lines.append(lines[-1])
        lines = lines[:-1]
    for line in lines:
        if not line.strip():
            continue
        record, err = _parse_line(line)
        if record is None:
            parsed.corrupt_lines += 1
            parsed.corrupt_detail.append(f"{err}:{line[:72]}")
            parsed.odd_lines.append(line)
            continue
        parsed.records.append(record)
    return parsed


def read_text() -> str:
    path = journal_path()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except FileNotFoundError:
        return ""


def parse_journal() -> ParsedJournal:
    return parse_text(read_text())


def quarantine_torn_tail() -> str:
    """把断电半行移出日志正文，返回半行原文（供审计登记）。"""
    text = read_text()
    if not text.endswith("\n") and text:
        cut = text.rfind("\n")
        head = text[: cut + 1] if cut >= 0 else ""
        tail = text[cut + 1 :]
        path = journal_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(head)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return tail
    return ""


def scrub() -> dict[str, Any]:
    """核对通过后清理日志：只留 CRC 完整行，半行与坏行移到 .quarantine。

    清理前必须已确认这些坏行不属于已确认序；否则调用方不应 scrub。
    """
    text = read_text()
    parsed = parse_text(text)
    kept: list[str] = []
    dropped: list[str] = []
    lines = text.split("\n")
    if text and not text.endswith("\n"):
        dropped.append(lines[-1])
        lines = lines[:-1]
    for line in lines:
        if not line.strip():
            continue
        record, _err = _parse_line(line)
        if record is None:
            dropped.append(line)
        else:
            kept.append(line)

    def _rewrite() -> None:
        path = journal_path()
        if dropped:
            qpath = path + ".quarantine"
            with open(qpath, "a", encoding="utf-8") as qh:
                for line in dropped:
                    qh.write(line + "\n")
                qh.flush()
                os.fsync(qh.fileno())
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            for line in kept:
                fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)

    _rewrite()
    return {
        "kept": len(kept),
        "dropped": dropped,
        "torn": parsed.torn_lines,
        "corrupt": parsed.corrupt_lines,
        "quarantine_path": journal_path() + ".quarantine",
    }


def journal_snapshot(berth_id: int | None = None) -> dict[str, Any]:
    parsed = parse_journal()
    rows = parsed.records if berth_id is None else parsed.records_for(berth_id)
    return {
        "case_id": CASE_ID,
        "path": journal_path(),
        "confirmed_max": parsed.confirmed_max(berth_id),
        "records": [
            {
                "berth_id": r.berth_id,
                "seq": r.seq,
                "sha": r.sha,
                "feed_id": r.feed_id,
                "state": r.state,
                "version_id": r.version_id,
            }
            for r in sorted(rows, key=lambda r: (r.berth_id, r.seq))
        ],
        "torn_lines": parsed.torn_lines,
        "corrupt_lines": parsed.corrupt_lines,
        "torn_tail": parsed.torn_tail,
    }
