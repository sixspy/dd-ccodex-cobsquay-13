"""刀13 · 吊次日志半写恢复禁丢已确认序。

实装主链路在 ``/api/hoist/recovery/*``（起手/核对/续新）与正式册写入路径，
本探针只回口径摘要，不写正式吊次册。
"""

from cobsquay.stuffing.cut_base import pending_response

CUT_ID = 13
TITLE = "吊次日志半写恢复"

ENDPOINTS = [
    "GET  /api/hoist/recovery/state?berth_id=N",
    "GET  /api/hoist/journal?berth_id=N",
    "POST /api/hoist/recovery/start",
    "POST /api/hoist/recovery/verify",
    "POST /api/hoist/recovery/resume",
]


def handle(payload: dict | None = None) -> dict:
    body = pending_response(
        CUT_ID,
        TITLE,
        "上电后已确认序钉死在断电前最大号；恢复设想先落拒帧廊，核对通过才前进；"
        "恢复完成绿三面同源（确认序面/旧行覆盖面/恢复齐套面）",
    )
    body["mainline"] = ENDPOINTS
    body["case_id"] = "QY-LOG-RESUME-13"
    return body
