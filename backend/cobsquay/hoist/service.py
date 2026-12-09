"""遥测投喂、沙箱试解、正式吊次册写入。"""

from __future__ import annotations

from typing import Any

from cobsquay import db
from cobsquay.berth.service import BerthService
from cobsquay.hoist import journal, recovery
from cobsquay.hoist.pipeline import build_stuffed_frame, parse_payload_input, verify_roundtrip
from cobsquay.stuffing.cobs import cobs_decode
from cobsquay.stuffing.slip import slip_decode


class HoistService:
    def feed_telemetry(
        self,
        *,
        berth_id: int,
        hoist_label: str,
        payload_raw: str,
        actor: str,
    ) -> dict[str, Any]:
        payload, perr = parse_payload_input(payload_raw)
        if perr:
            return {"ok": False, "error": perr}
        berth = BerthService().get(berth_id)
        if not berth:
            return {"ok": False, "error": "unknown_berth"}
        built = build_stuffed_frame(payload)
        with db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO telemetry_feeds
                (berth_id, hoist_label, raw_hex, payload_preview, stuffed_hex, created_by)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    berth_id,
                    hoist_label,
                    payload.hex(),
                    built["payload_preview"],
                    built["stuffed_hex"],
                    actor,
                ),
            )
            feed_id = cur.lastrowid
            BerthService(conn).audit(
                "feed",
                f"泊位{berth['code']} 吊具{hoist_label} 投喂 feed={feed_id}",
                actor,
            )
        return {"ok": True, "feed_id": feed_id, **built, "berth": berth}

    def sandbox_decode(self, *, frame_hex: str, feed_id: int | None = None) -> dict[str, Any]:
        rt = verify_roundtrip(frame_hex)
        slip_err = None
        cobs_err = None
        try:
            frame = bytes.fromhex(frame_hex.replace(" ", ""))
            inner, slip_err = slip_decode(frame, require_boundaries=True)
            if slip_err is None and inner:
                _, cobs_err = cobs_decode(inner)
        except ValueError:
            slip_err = "bad_hex"
        with db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sandbox_runs (feed_id, frame_hex, decode_ok, slip_error, cobs_error, notes)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    feed_id,
                    frame_hex.replace(" ", ""),
                    1 if rt.get("ok") else 0,
                    slip_err,
                    cobs_err,
                    "sandbox_probe",
                ),
            )
        return {
            "decode_ok": bool(rt.get("ok")),
            "roundtrip": rt,
            "slip_error": slip_err,
            "cobs_error": cobs_err,
        }

    def commit_formal(
        self,
        *,
        feed_id: int,
        frame_version_id: int,
        actor: str,
    ) -> dict[str, Any]:
        with db.immediate_transaction() as conn:
            feed = conn.execute(
                "SELECT * FROM telemetry_feeds WHERE id = ?", (feed_id,)
            ).fetchone()
            if not feed:
                return {"ok": False, "error": "unknown_feed"}
            ver = conn.execute(
                "SELECT * FROM frame_versions WHERE id = ? AND registered = 1",
                (frame_version_id,),
            ).fetchone()
            if not ver:
                return {"ok": False, "error": "version_unregistered"}
            rt = verify_roundtrip(feed["stuffed_hex"])
            if not rt.get("ok"):
                recovery.register_refuse(
                    conn,
                    source=f"feed:{feed_id}",
                    frame_hex=feed["stuffed_hex"],
                    reason_code="decode_fail",
                    reason_text=str(rt.get("error")),
                )
                return {"ok": False, "error": "frame_decode_fail", "refused": True}

            # 恢复未完成前正式序不许向前移动（甲/乙口径）：核对没做完，序号原地不动。
            state = recovery.evaluate(conn, feed["berth_id"])
            if state["status"] not in recovery.GREEN_STATUSES or not state["green"]:
                recovery.register_refuse(
                    conn,
                    source=f"recovery:{state['status']}",
                    frame_hex=feed["stuffed_hex"],
                    reason_code="recovery_in_progress",
                    reason_text=(
                        f"恢复未完成（{state['status_label']}），"
                        "恢复设想先落拒帧廊，正式序待核对通过才前进"
                    ),
                )
                return {
                    "ok": False,
                    "error": "recovery_in_progress",
                    "refused": True,
                    "recovery": state,
                }

            existing = conn.execute(
                """
                SELECT * FROM formal_hoist_entries
                WHERE berth_id = ? AND payload_hex = ?
                ORDER BY sequence_no LIMIT 1
                """,
                (feed["berth_id"], feed["raw_hex"]),
            ).fetchone()
            if existing is not None:
                return {
                    "ok": True,
                    "sequence_no": int(existing["sequence_no"]),
                    "version": ver["label"],
                    "idempotent": True,
                }

            seq = recovery.next_sequence_no(conn, feed["berth_id"])
            if seq <= state["pinned_seq"]:
                # 防御性断言：正常路径不可能触发。
                return {"ok": False, "error": "sequence_regression_guard", "recovery": state}
            sha = journal.payload_sha(feed["raw_hex"])

            # 先落日志（fsync）再提交正式行：断电最多丢正式行，绝不丢已确认序。
            journal.append_confirmed(
                berth_id=feed["berth_id"],
                seq=seq,
                sha=sha,
                feed_id=feed_id,
                version_id=frame_version_id,
            )
            try:
                conn.execute(
                    """
                    INSERT INTO formal_hoist_entries
                    (feed_id, berth_id, hoist_label, sequence_no, payload_hex, frame_version_id)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        feed_id,
                        feed["berth_id"],
                        feed["hoist_label"],
                        seq,
                        feed["raw_hex"],
                        frame_version_id,
                    ),
                )
            except Exception:
                journal.append_void(
                    berth_id=feed["berth_id"],
                    seq=seq,
                    sha=sha,
                    feed_id=feed_id,
                    version_id=frame_version_id,
                )
                raise
            recovery.bump_watermark(conn, feed["berth_id"], seq, feed_id, sha)
            BerthService(conn).audit(
                "formal_commit",
                f"feed={feed_id} seq={seq} ver={ver['label']} sha={sha}",
                actor,
            )
        return {"ok": True, "sequence_no": seq, "version": ver["label"], "sha": sha}

    def list_formal(self, berth_id: int | None = None) -> list[dict[str, Any]]:
        q = """
        SELECT f.id, f.sequence_no, f.hoist_label, f.payload_hex, f.committed_at,
               b.code AS berth_code, v.label AS version_label
        FROM formal_hoist_entries f
        JOIN berths b ON b.id = f.berth_id
        LEFT JOIN frame_versions v ON v.id = f.frame_version_id
        """
        args: tuple = ()
        if berth_id is not None:
            q += " WHERE f.berth_id = ?"
            args = (berth_id,)
        q += " ORDER BY f.id DESC LIMIT 200"
        with db.transaction() as conn:
            rows = conn.execute(q, args).fetchall()
        return [dict(r) for r in rows]

    def list_feeds(self, limit: int = 50) -> list[dict[str, Any]]:
        with db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT t.id, t.hoist_label, t.payload_preview, t.stuffed_hex, t.created_at,
                       b.code AS berth_code
                FROM telemetry_feeds t
                JOIN berths b ON b.id = t.berth_id
                ORDER BY t.id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]