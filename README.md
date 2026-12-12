# space-status —— 场地工位实时状态服务

按 `at_date` 计算一个场地（site）内每个工位（workstation）的状态、临期标记、
单元（office / suite / floor）汇总，以及按楼层、按产品类型的出租率与签约率。
口径逐条写在 [`docs/口径说明.md`](docs/口径说明.md)，验收对照见
[`docs/checks/acceptance.md`](docs/checks/acceptance.md)。

## 技术栈

Python 3.11+ · FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL 16（psycopg 3）。
金额列一律以**分**为单位的整数。

## 安装

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
```

## 配置（只读环境变量）

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | 是 | 例如 `postgresql+psycopg://<user>:<password>@<host>:<port>/<database>`，口令只放环境变量 |
| `DB_SCHEMA` | 否 | 本服务使用的 schema，默认 `public` |
| `EXPIRING_WINDOW_DAYS` | 否 | 临期窗口天数，默认 30 |

## 建表

```bash
python -m app.scripts.schema     # 幂等；末尾打印 READY schema=... tables=4
# 或者用 Alembic 版本链：
alembic upgrade head
```

## 运行

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
curl 'http://127.0.0.1:8000/api/v1/sites/<site_uuid>/space-status?at_date=2026-12-10'
curl -X POST http://127.0.0.1:8000/api/v1/sites/space-status \
     -H 'Content-Type: application/json' \
     -d '{"site_id":"<site_uuid>","at_date":"2026-12-10"}'
```

响应头 `X-Compute-Ms` 给出本次计算耗时；响应体里 `meta.compute_ms` / `meta.core_ms`
区分总耗时与纯规则耗时。

## 演示

```bash
python -m docs.demo    # 建 6 个工位的小场地，打印完整 JSON（对照口径第 3 节）
```

## 测试

```bash
export TEST_DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<database>'
export TEST_DB_SCHEMA=s2454_ci
pytest tests -q                                   # 全量：单元 + 集成 + 性能
pytest tests/test_expiring_window.py -k ac1 -v    # 只跑边界日期
pytest tests/test_bench_case.py -q -s             # 500 单元 / 3080 工位计时，输出 BENCH {...}
```

测试不打桩：用例把数据写进真实 PostgreSQL 16，规则经由 SQLAlchemy 读回；
预订时间用注入时钟（`app.state.clock` / `freezegun`）冻结，不 sleep。

## 目录

```
app/
  api/            FastAPI 路由与依赖（GET / POST 两个入口）
  core/           配置、引擎与会话
  models/         space_unit / space / lease / reservation 四张表
  services/       loader（4 条 SQL）→ status_core（纯规则）→ status_service（入口）
  scripts/        seed（压测数据）· schema（幂等建表）
migrations/       Alembic 版本链
docs/             口径说明、脚本、验收对照
tests/            单元 / 集成 / 性能
evidence/         真实运行输出（pytest、demo、HTTP 冒烟、性能 JSON）
```

## 性能

`evidence/bench-case.json`：500 单元 / 3080 工位，50 次完整调用，纯规则中位数约 25 ms；
端到端含 4 次 SQL 往返，在约 35 ms RTT 的共享远端实例上中位数约 195–230 ms，
少数调用受实例抖动影响超过 300 ms（`share_under_limit` 如实记录）。本地同机房部署约等于纯规则 + 一次往返。
