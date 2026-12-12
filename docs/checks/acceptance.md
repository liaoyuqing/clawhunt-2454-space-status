# 验收对照（AC → 判据命令 → 期望 → 边界值 → 失败长相）

所有命令都在仓库根目录执行，先准备环境变量（示例值按需替换，不要把真实口令写进仓库）：

```bash
export TEST_DATABASE_URL='postgresql+psycopg://<user>:<pw>@<host>:<port>/<db>'
export TEST_DB_SCHEMA=s2454_ci      # 一次性 schema，测试自己建/清
python -m pip install -r requirements.txt
```

判据按键名固定，脚本可逐条 grep：`AC1-RESULT` `AC2-RESULT` `AC3-RESULT` `AC4-RESULT`。

## AC1 到期日 = at_date + 30 判临期，+31 不判

- 判据命令
  ```bash
  pytest tests/test_expiring_window.py -k ac1 -v
  pytest tests/test_expiring_window.py::test_ac1_end_date_equal_at_date_is_not_expiring -v
  ```
- 期望：参数化用例 `[29-True] [30-True] [31-False] [60-False]` 全 PASSED；
  另有一条断言 `end_date == at_date` 时 `status != leased` 且 `expiring_30d=false`。
- 边界值：`D+29 / D+30 / D+31`，左边界 `D`（当天到期不算覆盖）；长租 `end_date=None` 不判临期。
- 失败长相：`AssertionError: assert False is True  # day 30` 或参数 id `[31-True]` 出现（说明右边界被写成 `<` 或 `< D+31`）。
  若实现把左边界写成 `>=`，`test_ac1_end_date_equal_at_date_is_not_expiring` 会报 `status == 'leased'`。

## AC2 已有续约时不再判临期

- 判据命令
  ```bash
  pytest tests/test_expiring_window.py -k ac2 -v
  ```
- 期望：三条用例 PASSED —— 连续续约（`start == end`）、留空续约（`start > end`）、
  以及「别的工位续约不影响本工位」（后者仍判 `expiring_30d=true`）。
- 边界值：续约起租日恰等于当期 `end_date`（必须算续约）；起租日晚于 `end_date` 一天（仍算续约）；
  续约出现在另一工位（不算）。
- 失败长相：`assert True is False`（说明续约拼接条件写成 `>` 或漏掉同工位过滤，后者会让整片区域都失去临期标记）。

## AC3 预订不参与任何分子

- 判据命令
  ```bash
  pytest tests/test_rules_unit.py::test_rates_exclude_unavailable_and_reserved_from_numerator -v
  pytest tests/test_rules_unit.py::test_upcoming_counts_once_and_only_in_contracted -v
  pytest tests/test_rules_unit.py::test_reserved_only_while_reservation_unexpired -v
  pytest tests/test_integration_pg16.py::test_end_to_end_via_http -v
  ```
- 期望：10 个可租工位（① 4 / ② 1 / 预留 2 / 空置 3）时 `occupancy = 4/10 = 40.0`、
  `contracted = (4+1)/10 = 50.0`，`reserved` 不在任何分子里、② 不进 `occupancy`；
  预订 `expires_at` 恰等于 `now` 时工位为 `vacant`。
  端到端用例（① 5 / ② 1 / 预留 2 / 空置 2）断言 `totals.reserved == 2`、`occupancy = 5/10 = 50.0`、
  `contracted = 6/10 = 60.0`，并断言 `leased_current` 只计 ①。
- 边界值：`expires_at = now`（过期，不算）/`now ± 1s`；分母为 0（全部不可租）时百分数 `"0.0"` 且不抛异常。
- 失败长相：`assert 50.0 == 40.0`（② 被算进出租率分子），或 `assert 60.0 == 50.0`（② 在 `contracted` 里被算两次），
  或 `ZeroDivisionError`/`nan`（分母没判空）。

## AC4 500 单元 / 3000+ 工位单次计算 < 300 ms，并给出性能报告

- 判据命令
  ```bash
  pytest tests/test_bench_case.py -q -s          # 打印 BENCH {...}，写 evidence/bench-case.json
  pytest tests/test_performance.py -q -s         # 纯核心 200 次 + 端到端 5 轮 × 10 次
  ```
- 期望：数据集断言 `station_count == 3080`、`unit_count == 500`，且 6 类计数与播种时的期望值逐项相等；
  纯核心 200 次调用的中位数 < 100 ms、最大值 < 300 ms；`BENCH` 行给出 min/median/p95/max 与 `core_median_ms`。
- 边界值：3080 工位（> 3000 下限）、500 单元；测的是**一次完整请求**（4 次 SQL 往返 + 规则 + 序列化）。
- 失败长相：`assert 3080 == 3000`（数据集形状算错）、`BENCH` 的 `max_ms` 超过 300 且核心中位数也超（真实超时），
  或 `KeyError: 'by_floor'`（分组缺失）。
- 报告：`evidence/bench-case.json`、`evidence/performance-latest.json`。
  在共享远端 PG16 上，端到端中位数约 195–230 ms，但会有一两次受实例抖动影响超过 300 ms，
  `calls_under_limit` 与 `share_under_limit` 如实记录该比例，不粉饰。

## 载体与工程项

- 单元测试（边界日期）：`tests/test_expiring_window.py`、`tests/test_rules_unit.py`。
- 集成/端到端：`tests/test_integration_pg16.py`（真 PG16、冻结时钟、16 路并发）。
- 口径说明：`docs/口径说明.md`。
- 迁移/建表：`migrations/versions/`（Alembic）+ `python -m app.scripts.schema`（幂等建表，打印 `READY`）。
- README：安装 / 运行 / 测试命令齐全，见根目录 `README.md`。
- 结果回放：`python -m docs.demo` → `evidence/demo.log`；HTTP 冒烟 → `evidence/http-smoke.log`。
- 失败长相的复现：把 `W` 改成 29，`[30-True]` 立即变红；把续约条件 `>=` 改成 `>`，`test_ac2_contiguous_renewal…` 变红。
