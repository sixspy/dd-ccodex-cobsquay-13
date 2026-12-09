"""cut-13 吊次日志半写恢复：甲/乙两路假绿与争用回归。

复现条件：会话 QY-LOG-RESUME-13，断电前最后一笔已确认序号抄在纸上，
上电后序号不许变小。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from cobsquay import db
from cobsquay.app import create_app
from cobsquay.hoist import journal, recovery

BERTH = 2  # 甲二泊位


@pytest.fixture()
def client():
    return TestClient(create_app())


def _headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login", json={"username": "quay01", "password": "quay01"}
    ).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _feed(client, headers, payload: str) -> int:
    res = client.post(
        "/api/hoist/feed",
        headers=headers,
        json={"berth_id": BERTH, "hoist_label": "H-A2", "payload": payload},
    )
    assert res.json()["ok"] is True
    return res.json()["feed_id"]


def _commit(client, headers, feed_id: int) -> dict:
    return client.post(
        "/api/hoist/formal",
        headers=headers,
        json={"feed_id": feed_id, "frame_version_id": 1},
    ).json()


def _state(client, headers, berth=BERTH) -> dict:
    return client.get(f"/api/hoist/recovery/state?berth_id={berth}", headers=headers).json()


def _append_raw(text: str) -> None:
    with open(journal.journal_path(), "a", encoding="utf-8") as fh:
        fh.write(text)


def test_confirmed_sequence_never_regresses_after_half_write(client):
    headers = _headers(client)
    last = 0
    for i in range(3):
        last = _commit(client, headers, _feed(client, headers, f"payload-{i}"))["sequence_no"]
    assert last == 3
    paper = last  # 断电前抄在纸上的已确认序号

    # 断电：日志留下半行（无换行、字段残缺），并且正式行“丢”了一笔。
    _append_raw("QY13|berth=2|seq=4|sha=abc|feed")
    with db.transaction() as conn:
        hits = conn.execute(
            "SELECT id FROM formal_hoist_entries WHERE berth_id=? AND sequence_no=?",
            (BERTH, 3),
        ).fetchone()
        assert hits is not None
        conn.execute("DELETE FROM formal_hoist_entries WHERE id=?", (hits["id"],))

    state = _state(client, headers)
    assert state["pinned_seq"] >= paper, "上电后已确认序不得小于纸上序号"
    assert state["green"] is False, "缺行/半行未核对前不许恢复绿"

    # 乙路径：先落拒帧廊，核对前序号不前进。
    assert _commit(client, headers, _feed(client, headers, "payload-3"))["ok"] is False
    refuse = client.get("/api/refuse/list", headers=headers).json()["items"]
    assert any(r["reason_code"] == "recovery_in_progress" for r in refuse)

    started = client.post(
        "/api/hoist/recovery/start", headers=headers, json={"berth_id": BERTH}
    ).json()
    assert started["ok"] is True
    mid = _state(client, headers)
    assert mid["status"] == recovery.STATUS_RECOVERING
    assert mid["pinned_seq"] >= paper  # 仍在原地，不回缩
    assert mid["green"] is False

    verified = client.post(
        "/api/hoist/recovery/verify", headers=headers, json={"berth_id": BERTH}
    ).json()
    assert verified["ok"] is True, verified["failures"]
    assert verified["repaired"] == 1
    final = _state(client, headers)
    assert final["green"] is True
    assert final["status"] == recovery.STATUS_VERIFIED
    assert final["pinned_seq"] >= paper

    # 旧正式行没有被更小号覆盖：seq 1..3 的载荷仍是原样。
    rows = client.get(f"/api/hoist/formal?berth_id={BERTH}", headers=headers).json()["items"]
    by_seq = {r["sequence_no"]: r["payload_hex"] for r in rows}
    for i in range(3):
        assert by_seq[i + 1] == f"payload-{i}".encode().hex()

    # 恢复完成后续新从钉死的最大号 +1 开始。
    resumed = client.post(
        "/api/hoist/recovery/resume", headers=headers, json={"berth_id": BERTH}
    ).json()
    assert resumed["ok"] is True
    assert resumed["next_seq"] == max(by_seq) + 1
    nxt = _commit(client, headers, _feed(client, headers, "payload-after"))
    assert nxt["ok"] is True and nxt["sequence_no"] == resumed["next_seq"]


def test_green_requires_all_three_facets_same_source(client):
    headers = _headers(client)
    for i in range(2):
        _commit(client, headers, _feed(client, headers, f"ok-{i}"))

    # 甲面破坏：旧正式行载荷被改写（更小号覆盖旧行）。
    with db.transaction() as conn:
        conn.execute(
            "UPDATE formal_hoist_entries SET payload_hex='deadbeef' WHERE berth_id=? AND sequence_no=1",
            (BERTH,),
        )
    state = _state(client, headers)
    assert state["facets"]["old_rows"]["ok"] is False
    assert state["green"] is False, "旧行覆盖而绿 = 假绿"

    # 乙面破坏：线速稳定板必须与同一状态同源，不得自己点绿。
    board = client.get(f"/api/lineperf/board?berth_id={BERTH}", headers=headers).json()
    assert board["recovery"] is not None
    assert board["recovery"]["green"] is False
    assert board["recovery"]["status"] == state["status"]
    assert board["recovery"]["pinned_seq"] == state["pinned_seq"]

    client.post("/api/hoist/recovery/start", headers=headers, json={"berth_id": BERTH})
    verified = client.post(
        "/api/hoist/recovery/verify", headers=headers, json={"berth_id": BERTH}
    ).json()
    assert verified["ok"] is False
    blocked = _state(client, headers)
    assert blocked["status"] == recovery.STATUS_BLOCKED
    assert blocked["green"] is False
    assert blocked["facets"]["old_rows"]["conflicts"], "改写的旧行必须被点名"
    pending = blocked["facets"]["completeness"]["pending"]
    assert pending and pending[0]["seq"] == 1


def test_concurrent_recovery_only_one_lease(client):
    headers = _headers(client)
    for i in range(2):
        _commit(client, headers, _feed(client, headers, f"race-{i}"))
    _append_raw("QY13|berth=2|seq=9|sha=race")

    first = client.post(
        "/api/hoist/recovery/start", headers=headers, json={"berth_id": BERTH}
    ).json()
    assert first["ok"] is True
    second = client.post(
        "/api/hoist/recovery/start", headers=headers, json={"berth_id": BERTH}
    ).json()
    assert second["ok"] is False and second["error"] == "recovery_busy"
    state = _state(client, headers)
    assert state["pinned_seq"] >= 2, "两路争用不得把序号抢到更旧的号"
    assert state["holder"] == "quay01"


def test_torn_tail_is_quarantined_not_treated_as_confirmed(client):
    headers = _headers(client)
    _commit(client, headers, _feed(client, headers, "base"))
    _append_raw("QY13|berth=2|seq=7|sha=x|feed=1|state=confirmed|ver=1|crc=0000\n")
    snap = client.get("/api/hoist/journal?berth_id=2", headers=headers).json()
    assert snap["confirmed_max"] == 1
    assert snap["corrupt_lines"] == 1
    assert snap["records"] and all(r["seq"] <= 1 for r in snap["records"])


def test_odd_line_only_blocks_its_own_berth(client):
    headers = _headers(client)
    # 甲二泊位正常落两笔。
    for i in range(2):
        _commit(client, headers, _feed(client, headers, f"a2-{i}"))

    # 另一个泊位（甲一，id=1）的日志留下半行：不得拖累甲二。
    _append_raw("QY13|berth=1|seq=2|sha=zzz")
    a2 = _state(client, headers, berth=BERTH)
    assert a2["facets"]["completeness"]["ok"] is True, "别泊位半行不算本泊位缺件"
    assert a2["green"] is True
    a1 = _state(client, headers, berth=1)
    assert a1["facets"]["completeness"]["ok"] is False
    assert a1["green"] is False


def test_verify_preserves_foreign_odd_lines(client):
    headers = _headers(client)
    _commit(client, headers, _feed(client, headers, "own"))
    _append_raw("QY13|berth=1|seq=9|sha=other")
    client.post("/api/hoist/recovery/start", headers=headers, json={"berth_id": BERTH})
    res = client.post(
        "/api/hoist/recovery/verify", headers=headers, json={"berth_id": BERTH}
    ).json()
    assert res["ok"] is True
    assert res["scrubbed"] == 0, "别泊位半行不许被本次核对清理"
    snap = client.get("/api/hoist/journal", headers=headers).json()
    assert snap["torn_lines"] == 1, "别泊位半行仍在日志中等它自己的核对"
    a1 = _state(client, headers, berth=1)
    assert a1["green"] is False
