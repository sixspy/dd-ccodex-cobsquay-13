# cobsquay（44）

**所属领域**：系统与存储  
**子方向**：畸形字节流对抗编解码 · 港口吊具遥测  
**帧机理**：COBS + SLIP 字节填充（`END=0xC0`，`ESC=0xDB`，非嵌套 TLV）

## 功能页

登录、吊次遥测投喂、填充帧沙箱、正式吊次册、拒帧廊、线速稳定板。

正式吊次册右侧带「吊次日志恢复」面板（刀13 / `QY-LOG-RESUME-13`）：
已确认序只许往前走，上电后钉死在断电前最大号；恢复设想先落拒帧廊，
核对通过才允许前进；线速稳定板的「恢复完成」绿与正式册读同一判定，
确认序面 / 旧行覆盖面 / 恢复齐套面三面缺一即判假绿。

默认值班账号：`quay01` / `quay01`。

## 本地开发

```bash
cd projects/44-cobsquay
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
set COBSQUAY_DB=data/cobsquay.sqlite
set PYTHONPATH=backend
.venv\Scripts\uvicorn cobsquay.app:app --reload --port 14811
```

浏览器访问：<http://127.0.0.1:14823/>

## 容器一键起

```bash
docker compose up -d --build
```

服务映射端口 **14811**，SQLite 卷挂载至 `/app/data/cobsquay.sqlite`。

## 测试

```bash
set PYTHONPATH=backend
pytest -q
python scripts/count_loc.py
```

## 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `COBSQUAY_DB` | `data/cobsquay.sqlite` | SQLite 路径 |
| `COBSQUAY_JOURNAL` | `<COBSQUAY_DB>.log` | 吊次日志追加文件（cut-13） |
| `COBSQUAY_SESSION_SECRET` | 开发缺省值 | 登录令牌 HMAC 密钥 |

刀13 主链路接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/hoist/journal?berth_id=N` | 日志已确认序、半行/坏行快照 |
| GET | `/api/hoist/recovery/state?berth_id=N` | 三面同源恢复状态 |
| POST | `/api/hoist/recovery/start` | 起手取租约，钉死已确认序，设想落拒帧廊 |
| POST | `/api/hoist/recovery/verify` | 核对日志与正式行，补缺失行，置恢复完成或受阻 |
| POST | `/api/hoist/recovery/resume` | 续新前校验三面齐套 |

十五刀说明见 [CUTS.md](./CUTS.md)。