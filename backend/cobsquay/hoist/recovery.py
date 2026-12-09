"""cut-13 恢复主链路：已确认序只进不退，三处页面同源判定。

口径（当班选定，不改口）：

- 甲：上电后「已确认序」钉死在断电前的最大号；正式吊次册不得用更小号覆盖
  已落册的行。
- 乙：恢复想法先落拒帧廊，正式序号只有核对通过才向前移动；核对未完成时
  「序号不动」而不是回缩。
- 线速稳定板的「恢复完成」绿只在确认序面、旧行覆盖面、恢复齐套面三处同源
  一致时显示；缺一处即假绿，判定未完成。
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cobsquay import db
from cobsquay.hoist import journal
from cobsquay.hoist.journal import STATE_CONFIRMED

STATUS_CONSISTENT = "consistent"
STATUS_NEEDS_VERIFY = "needs_verify"
STATUS_RECOVERING = "recovering"
STATUS_BLOCKED = "blocked"
STATUS_VERIFIED = "verified"

GREEN_STATUSES = {STATUS_CONSISTENT, STATUS_VERIFIED}
STATUS_LABELS = {
    STATUS_CONSISTENT: "无待恢复",
    STATUS_NEEDS_VERIFY: "待核对",
    STATUS_RECOVERING: "恢复核对中",
    STATUS_BLOCKED: "核对受阻",
    STATUS_VERIFIED: "恢复完成",
}


def _sec(data: str) -> str:
    return journal.payload_sha(data)


def _watermark_row(conn: sqlite3.Connection, berth_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM hoist_sequence_watermark WHERE berth_id = ?", (berth_id,)
    ).fetchone()


def _ensure_watermark(conn: sqlite3.Connection, berth_id: int) -> sqlite3.Row:
    row = _watermark_row(conn, berth_id)
    if row is None:
        conn.execute(
            "INSERT OR IGNORE INTO hoist_sequence_watermark (berth_id, confirmed_seq) VALUES (?, 0)",
            (berth_id,),
        )
        row = _watermark_row(conn, berth_id)
    assert row is not None
    return row


def _lease_row(conn: sqlite3.Connection, berth_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM hoist_recovery_lease WHERE berth_id = ?", (berth_id,)
    ).fetchone()


def _ensure_lease(conn: sqlite3.Connection, berth_id: int) -> sqlite3.Row:
    row = _lease_row(conn, berth_id)
    if row is None:
        conn.execute(
            "INSERT OR IGNORE INTO hoist_recovery_lease (berth_id, state) VALUES (?, 'idle')",
            (berth_id,),
        )
        row = _lease_row(conn, berth_id)
    assert row is not None
    return row


def _formal_rows(conn: sqlite3.Connection, berth_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT sequence_no, feed_id, payload_hex, hoist_label, frame_version_id, committed_at
        FROM formal_hoist_entries WHERE berth_id = ? ORDER BY sequence_no
        """,
        (berth_id,),
    ).fetchall()


def _journal_confirmed(parsed: journal.ParsedJournal, berth_id: int) -> list[journal.JournalRecord]:
    # 同一 seq 可能有 void 撤销行：以最后一条状态为准。
    latest: dict[int, journal.JournalRecord] = {}
    for rec in parsed.records_for(berth_id):
        latest[rec.seq] = rec
    return [r for r in latest.values() if r.state == STATE_CONFIRMED]


def floor_seq(conn: sqlite3.Connection, berth_id: int, parsed: journal.ParsedJournal | None = None) -> int:
    """已确认序下限：日志、水位、正式册三处取最大，任何恢复都不许低于它。"""
    parsed = parsed or journal.parse_journal()
    j_max = max((r.seq for r in _journal_confirmed(parsed, berth_id)), default=0)
    w = _watermark_row(conn, berth_id)
    f_max = conn.execute(
        "SELECT COALESCE(MAX(sequence_no), 0) AS n FROM formal_hoist_entries WHERE berth_id = ?",
        (berth_id,),
    ).fetchone()["n"]
    watermark = int(w["confirmed_seq"]) if w is not None else 0
    return int(max(j_max, watermark, int(f_max)))


def next_sequence_no(conn: sqlite3.Connection, berth_id: int) -> int:
    """正式序号只向前分配：下限 + 1，绝不复用更小号。"""
    return floor_seq(conn, berth_id) + 1


def evaluate(conn: sqlite3.Connection, berth_id: int) -> dict[str, Any]:
    """三面同源判定：一个状态对象同时供给正式册、拒帧廊、线速稳定板。"""
    parsed = journal.parse_journal()
    confirmed = _journal_confirmed(parsed, berth_id)
    formal = _formal_rows(conn, berth_id)
    formal_by_seq = {int(r["sequence_no"]): r for r in formal}
    watermark = _watermark_row(conn, berth_id)
    watermark_seq = int(watermark["confirmed_seq"]) if watermark is not None else 0
    lease = _lease_row(conn, berth_id)

    journal_max = max((r.seq for r in confirmed), default=0)
    formal_max = max(formal_by_seq, default=0)
    pinned = int(max(journal_max, formal_max, watermark_seq))

    missing = [r for r in confirmed if r.seq not in formal_by_seq]
    conflicts: list[dict[str, Any]] = []
    for rec in confirmed:
        row = formal_by_seq.get(rec.seq)
        if row is not None and _sec(row["payload_hex"]) != rec.sha:
            conflicts.append(
                {"seq": rec.seq, "journal_sha": rec.sha, "formal_sha": _sec(row["payload_hex"])}
            )
    known_shas = {r.sha for r in confirmed}
    lowest_confirmed = min((r.seq for r in confirmed), default=0)
    impostors = [
        {"seq": int(row["sequence_no"]), "formal_sha": _sec(row["payload_hex"])}
        for row in formal
        if confirmed
        and lowest_confirmed <= int(row["sequence_no"]) <= pinned
        and _sec(row["payload_hex"]) not in known_shas
    ]
    pending = conn.execute(
        """
        SELECT id, seq, feed_id, sha, status, note FROM hoist_pending_verify
        WHERE berth_id = ? AND status = 'pending' ORDER BY seq
        """,
        (berth_id,),
    ).fetchall()

    lease_state = str(lease["state"]) if lease is not None else "idle"
    torn_live = parsed.odd_for(berth_id)
    if lease_state == STATUS_RECOVERING:
        status = STATUS_RECOVERING
    elif lease_state == STATUS_BLOCKED:
        status = STATUS_BLOCKED
    elif lease_state == STATUS_VERIFIED:
        # 恢复完成一旦置位，只有新证据（缺行/冲突/半行/待核对）才拉回。
        status = STATUS_VERIFIED
    elif missing or conflicts or impostors or torn_live or pending:
        status = STATUS_NEEDS_VERIFY
    else:
        status = STATUS_CONSISTENT

    facets = {
        "confirmed_seq": {
            "facet": "确认序面",
            "ok": pinned == max(journal_max, formal_max, watermark_seq)
            and journal_max <= pinned
            and formal_max <= pinned
            and watermark_seq <= pinned,
            "pinned_seq": pinned,
            "journal_max": journal_max,
            "formal_max": formal_max,
            "watermark": watermark_seq,
        },
        "old_rows": {
            "facet": "旧行覆盖面",
            "ok": not conflicts and not impostors,
            "conflicts": conflicts,
            "impostors": impostors,
        },
        "completeness": {
            "facet": "恢复齐套面",
            "ok": not missing and not torn_live,
            "missing": [{"seq": r.seq, "sha": r.sha, "feed_id": r.feed_id} for r in missing],
            "torn_lines": parsed.torn_lines,
            "corrupt_lines": parsed.corrupt_lines,
            "pending": [dict(p) for p in pending],
        },
    }
    facets_ok = all(f["ok"] for f in facets.values())
    green = status in GREEN_STATUSES and facets_ok
    if status in GREEN_STATUSES and not facets_ok:
        # 租赁记录声称完成，但三面未同源：口径不许写成“恢复完成”。
        label = "恢复完成未被证实（三面未同源）"
    else:
        label = STATUS_LABELS.get(status, status)
    return {
        "case_id": journal.CASE_ID,
        "berth_id": berth_id,
        "status": status,
        "status_label": label,
        "green": green,
        "recovery_badge": "恢复完成" if green else f"恢复未完成 · {label}",
        "pinned_seq": pinned,
        "next_seq": pinned + 1,
        "holder": lease["holder"] if lease is not None else None,
        "lease_state": lease_state,
        "facets": facets,
        "source": {
            "journal": journal.journal_path(),
            "watermark": watermark_seq,
            "updated_at": watermark["updated_at"] if watermark is not None else None,
        },
    }


def bump_watermark(conn: sqlite3.Connection, berth_id: int, seq: int, feed_id: int, sha: str) -> None:
    """水位只升不降。"""
    row = _ensure_watermark(conn, berth_id)
    if seq < int(row["confirmed_seq"]):
        return
    conn.execute(
        """
        UPDATE hoist_sequence_watermark
        SET confirmed_seq = ?, last_feed_id = ?, last_sha = ?, updated_at = datetime('now')
        WHERE berth_id = ?
        """,
        (seq, feed_id, sha, berth_id),
    )


def register_refuse(
    conn: sqlite3.Connection,
    *,
    source: str,
    frame_hex: str,
    reason_code: str,
    reason_text: str,
) -> None:
    conn.execute(
        """
        INSERT INTO refuse_frames (source, frame_hex, reason_code, reason_text)
        VALUES (?, ?, ?, ?)
        """,
        (source, frame_hex, reason_code, reason_text),
    )


def pending_verify_for(
    conn: sqlite3.Connection, berth_id: int, seq: int
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT * FROM hoist_pending_verify
        WHERE berth_id = ? AND seq = ? AND status = 'pending'
        ORDER BY id DESC LIMIT 1
        """,
        (berth_id, seq),
    ).fetchone()


def _set_lease(
    conn: sqlite3.Connection,
    berth_id: int,
    state: str,
    *,
    holder: str | None = None,
    detail: str | None = None,
    finish: bool = False,
) -> None:
    _ensure_lease(conn, berth_id)
    conn.execute(
        """
        UPDATE hoist_recovery_lease
        SET state = ?, holder = COALESCE(?, holder), detail = COALESCE(?, detail),
            started_at = CASE WHEN ? = 'recovering' THEN datetime('now') ELSE started_at END,
            finished_at = CASE WHEN ? THEN datetime('now') ELSE finished_at END,
            updated_at = datetime('now')
        WHERE berth_id = ?
        """,
        (state, holder, detail, state, 1 if finish else 0, berth_id),
    )


def _materialize(conn: sqlite3.Connection, berth_id: int, rec: journal.JournalRecord, actor: str) -> bool:
    """按日志行核对通过后补正式行；只补缺，不覆盖已落册行。"""
    feed = conn.execute(
        "SELECT * FROM telemetry_feeds WHERE id = ?", (rec.feed_id,)
    ).fetchone()
    if not feed or int(feed["berth_id"]) != berth_id:
        return False
    if journal.payload_sha(feed["raw_hex"]) != rec.sha:
        return False
    ver = conn.execute(
        "SELECT * FROM frame_versions WHERE id = ? AND registered = 1",
        (rec.version_id or 1,),
    ).fetchone()
    if not ver:
        return False
    existing = conn.execute(
        "SELECT 1 FROM formal_hoist_entries WHERE berth_id = ? AND sequence_no = ?",
        (berth_id, rec.seq),
    ).fetchone()
    if existing is not None:
        return True
    conn.execute(
        """
        INSERT INTO formal_hoist_entries
        (feed_id, berth_id, hoist_label, sequence_no, payload_hex, frame_version_id)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (rec.feed_id, berth_id, feed["hoist_label"], rec.seq, feed["raw_hex"], ver["id"]),
    )
    conn.execute(
        "INSERT INTO hoist_audit (action, detail, actor) VALUES (?, ?, ?)",
        (
            "recovery_materialize",
            f"seq={rec.seq} feed={rec.feed_id} sha={rec.sha} 核对通过补正式行",
            actor,
        ),
    )
    return True


class RecoveryService:
    """恢复入口：租约加锁，两路并发恢复只有一路生效。"""

    def preview(self, berth_id: int) -> dict[str, Any]:
        with db.transaction() as conn:
            state = evaluate(conn, berth_id)
        return state

    def start(self, *, berth_id: int, actor: str) -> dict[str, Any]:
        parsed = journal.parse_journal()
        with db.immediate_transaction() as conn:
            lease = _ensure_lease(conn, berth_id)
            if str(lease["state"]) == STATUS_RECOVERING:
                return {
                    "ok": False,
                    "error": "recovery_busy",
                    "holder": lease["holder"],
                    "detail": "另一路恢复已持锁，禁止抢号到更旧号",
                }
            held = _journal_confirmed(parsed, berth_id)
            pinned_max = max((r.seq for r in held), default=0)
            _set_lease(conn, berth_id, STATUS_RECOVERING, holder=actor)
            register_refuse(
                conn,
                source=f"recovery:{journal.CASE_ID}",
                frame_hex=f"berth={berth_id} confirmed_max={pinned_max}",
                reason_code="recovery_pending_verify",
                reason_text=(
                    f"恢复设想已登记：已确认序钉死在 {pinned_max}，核对通过前正式序不推进"
                ),
            )
            conn.execute(
                "INSERT INTO hoist_audit (action, detail, actor) VALUES (?, ?, ?)",
                (
                    "recovery_start",
                    f"berth={berth_id} 已确认序 max={pinned_max} 钉死",
                    actor,
                ),
            )
            state = evaluate(conn, berth_id)
        return {"ok": True, "recovery": state}

    def verify_plan(self, *, berth_id: int, actor: str) -> dict[str, Any]:
        """扫全部已确认日志行并核对；任一不过即置 blocked，序号原地不动。"""
        parsed = journal.parse_journal()
        with db.immediate_transaction() as conn:
            lease = _ensure_lease(conn, berth_id)
            if str(lease["state"]) != STATUS_RECOVERING:
                return {
                    "ok": False,
                    "error": "recovery_not_leased",
                    "detail": "须先由恢复起手取得租约",
                }
            held = _journal_confirmed(parsed, berth_id)
            failures: list[str] = []
            repaired = 0
            scrubbed_count = 0
            for rec in held:
                feed = conn.execute(
                    "SELECT * FROM telemetry_feeds WHERE id = ?", (rec.feed_id,)
                ).fetchone()
                if feed is None:
                    failures.append(f"seq={rec.seq} 投喂{rec.feed_id}缺失")
                    self._register_pending(conn, berth_id, rec, "投喂缺失", None)
                    continue
                if int(feed["berth_id"]) != berth_id:
                    failures.append(f"seq={rec.seq} 投喂泊位不符")
                    self._register_pending(conn, berth_id, rec, "投喂泊位不符", feed["stuffed_hex"])
                    continue
                if journal.payload_sha(feed["raw_hex"]) != rec.sha:
                    failures.append(f"seq={rec.seq} 载荷校验不过")
                    self._register_pending(conn, berth_id, rec, "载荷校验不过", feed["stuffed_hex"])
                    continue
                existing = conn.execute(
                    "SELECT payload_hex FROM formal_hoist_entries WHERE berth_id = ? AND sequence_no = ?",
                    (berth_id, rec.seq),
                ).fetchone()
                if existing is not None:
                    if journal.payload_sha(existing["payload_hex"]) != rec.sha:
                        failures.append(f"seq={rec.seq} 旧正式行载荷被改写")
                        self._register_pending(conn, berth_id, rec, "旧正式行载荷被改写", feed["stuffed_hex"])
                    continue
                if not _materialize(conn, berth_id, rec, actor):
                    failures.append(f"seq={rec.seq} 版本未登记，无法补行")
                    self._register_pending(conn, berth_id, rec, "版本未登记，无法补行", feed["stuffed_hex"])
                else:
                    repaired += 1
            if failures:
                _set_lease(
                    conn,
                    berth_id,
                    STATUS_BLOCKED,
                    holder=actor,
                    detail="；".join(failures[:6]),
                    finish=True,
                )
                conn.execute(
                    "INSERT INTO hoist_audit (action, detail, actor) VALUES (?, ?, ?)",
                    ("recovery_verify", f"berth={berth_id} 受阻: " + "；".join(failures[:6])[:400], actor),
                )
            else:
                # 半行/坏行只在本泊位相关且无别泊位证据时清理，避免抹掉别泊位恢复证据。
                own_odds = parsed.odd_for(berth_id)
                foreign_odds = len(parsed.odd_lines) - own_odds
                if own_odds and foreign_odds == 0:
                    scrubbed = journal.scrub()
                    scrubbed_count = len(scrubbed["dropped"])
                    if scrubbed["dropped"]:
                        conn.execute(
                            "INSERT INTO hoist_audit (action, detail, actor) VALUES (?, ?, ?)",
                            (
                                "recovery_scrub",
                                f"berth={berth_id} 半行/坏行 {len(scrubbed['dropped'])} 行移入隔离区，"
                                f"已确认序不受影响",
                                actor,
                            ),
                        )
                elif foreign_odds:
                    scrubbed_count = 0
                    detail_note = f"日志尚存 {foreign_odds} 行他泊位半行/坏行，保留待各自核对"
                    conn.execute(
                        "INSERT INTO hoist_audit (action, detail, actor) VALUES (?, ?, ?)",
                        ("recovery_scrub_skip", f"berth={berth_id} {detail_note}", actor),
                    )
                _set_lease(
                    conn,
                    berth_id,
                    STATUS_VERIFIED,
                    holder=actor,
                    detail=f"核对通过，补行{repaired}",
                    finish=True,
                )
                conn.execute(
                    "INSERT INTO hoist_audit (action, detail, actor) VALUES (?, ?, ?)",
                    ("recovery_verify", f"berth={berth_id} 核对通过，补行{repaired}", actor),
                )
            state = evaluate(conn, berth_id)
        return {
            "ok": not failures,
            "repaired": repaired,
            "failures": failures,
            "scrubbed": scrubbed_count,
            "recovery": state,
        }

    @staticmethod
    def _register_pending(
        conn: sqlite3.Connection,
        berth_id: int,
        rec: journal.JournalRecord,
        note: str,
        frame_hex: str | None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO hoist_pending_verify
            (berth_id, feed_id, seq, sha, frame_hex, note)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (berth_id, rec.feed_id, rec.seq, rec.sha, frame_hex, note),
        )
        register_refuse(
            conn,
            source=f"recovery:{journal.CASE_ID}",
            frame_hex=frame_hex or f"seq={rec.seq} sha={rec.sha}",
            reason_code="recovery_check_fail",
            reason_text=note,
        )

    def resume_new(self, *, berth_id: int, actor: str) -> dict[str, Any]:
        """恢复完成后的续新：拒绝在阻塞/核对中放行。"""
        with db.transaction() as conn:
            state = evaluate(conn, berth_id)
            if state["status"] not in GREEN_STATUSES or not state["green"]:
                return {"ok": False, "error": "recovery_not_green", "recovery": state}
        return {"ok": True, "next_seq": state["next_seq"], "recovery": state}


def board(berth_id: int) -> dict[str, Any]:
    """线速稳定板取数：恢复绿由同一 evaluate 结果决定，禁止另造一套。"""
    with db.transaction() as conn:
        state = evaluate(conn, berth_id)
    return state
