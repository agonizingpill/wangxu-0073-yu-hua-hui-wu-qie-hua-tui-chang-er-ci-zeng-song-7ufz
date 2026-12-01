# 余花 · 会务切花退场二次赠送

松台会务组与社区前厅合作领走完会的花束。库员以往只看拆场时间，来自不同厅的同品种花束会混在一起，仍可陈列样本常被按失败处理，领用窗口和展示承诺没有连到现场交接。余花关联原厅退场、逐束标记、接收人时间承诺和现场扫码领取。

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18652/health
```

网关 18652、API 19652、数据库 18152。查 `GET /openapi.json`，用 `POST /auth/login` 获取 Bearer token。主管 `admin/admin-wangxu-demo` 核准保留及核台账。值班 `operator/operator-wangxu-demo` 登花束外观、接收承诺与领走见证。审核 `viewer/viewer-wangxu-demo` 查模型、出库链和实际收据。

1. 12 月 1 日 11:00 UTC，`LOT-SUN` 从 Sun Hall 退场，记录扶郎花低温存放。Rain Room 退场花束另有来源封号。
2. 12:00 同一来源 10 枝与 6 枝留作接收，两束分别确认外观。失去展示外观、混厅或超接收花架容量不入提案。
3. 前厅 `SHELTER-REC` 承诺 14:00 领取、19:00 结束陈列。登记精确花束，而不是按总枝数任选。
4. worker 用 18 个同类型样本拟合 Weibull，其中六个观察终止时仍可陈列，计作右删失；求从最早视觉确认至承诺终点的条件可陈列概率。
5. 管理员仅可预留概率至少 .75 的提案。延到未来三天的计划被拒。保留后不能同时承诺同一物理花束。
6. 14:12 收件人在承诺时间内扫码领取整组。换接收人、漏一束、半小时后才到都不能签收。

Weibull 用两参数生存函数，失效样本以密度入似然，仍可陈列的观察以生存项入似然。对模拟外观使用，不用于食品、检疫或健康声明。

## 断电转常温补录（按束、可幂等重试）

已预留（`donation_reservations`）的冷藏花束遇到断电时，值班（`operator`/`admin`）按束提交转常温的起止区间：

```sh
TOKEN=$(curl -s -X POST http://127.0.0.1:18652/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"operator","password":"operator-wangxu-demo"}' | python -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')

curl -s -X POST http://127.0.0.1:18652/offers/OFFER-DEMO/outage-supplements \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"code":"SUP-OUTAGE-01","intervals":[
        {"bundle":"B-SUN-10","started_at":"2026-12-01T11:30:00+00:00","ended_at":"2026-12-01T13:30:00+00:00"},
        {"bundle":"B-SUN-6",  "started_at":"2026-12-01T12:15:00+00:00","ended_at":"2026-12-01T12:45:00+00:00"}]}'
```

- 补录单 `code` 即同次补录的幂等键：重复提交同一 `code` 返回原单（HTTP 200、`replayed:true`），不重复写区间、不重复入队计时；同一束多段（含跨补录单）重叠区间在估算前取并集，重叠只算一回。时间字段也接受 `start_at/start` 与 `end_at/end`，列表字段接受 `items/records`；顶层 `POST /outage-supplements`、`POST /outage-intervals` 与 `/offers/{code}/outage-intervals` 为等价入口。
- 提交后入队 `estimate_outage_survival`（worker 执行，也可 `POST /outage-supplements/{code}/estimate` 同步重算）。估算以原厅退场时刻为花龄原点，逐束从验花合格 `assessed_at` 算到承诺 `display_until`：记录的转常温段用 `room` 曲线，实领后（已签收用 `recipient_pickups.actual_pickup`，未签收用承诺 `pickup_at`）到陈列结束一律按常温，其余时段沿用花源 `keeping`（LOT-SUN 为 `cool`）。各段在退场花龄轴上累加 Weibull 风险增量，`P=exp(-ΣΔH)`，逐束写入 `bundle_survival`（含分段明细与训练摘要）。种子额外提供 18 条 `gerbera/room` 右删失样本；任一所需 `(品种, 保管条件)` 曲线样本不足或拟合失败，任务失败。
- 签收闸门在 `POST /offers/{code}/pickup` 内：最新补录估算未完成返回 409（等待新估算）；曲线缺失/失败返回 409；任一束概率低于原门槛 `.75` 返回 409 并列出束号与概率——即缓签，不写 `recipient_pickups`。全部达标才签收，并把采用的合并区间与逐束概率快照写入 `signing_assessments`（pickup 响应的 `adoption`）。
- 库房区间与领花台签收并发时以 offer 行锁串行：区间先提交则签收等待新估算（估算通过后可签）；花先签走（offer 已 `handed_over`）后到的补录单标记 `role=archived` 另行存档，不改动已签收采用的快照。
- 查单：`GET /offers/{code}` 现附带 `outage`（最新补录单、任务状态、合并区间、`assessments`/`bundle_probabilities`、`adoption` 与 `gate.state`：`pending/pass/deferred/failed/archived`）以及顶层 `outage_intervals`、`bundle_probabilities`、`signing_assessment`；`GET /outage-supplements/{code}`、`GET /offers/{code}/outage`、`GET /offers/{code}/outage-supplements` 供逐项核对，`viewer` 可读。

五服务使用 Python 3.11/FastAPI、PostgreSQL、Redis、worker、Nginx。业务代码在 `backend/domain`，约束在 `backend/migrations`，幂等种子在 `backend/scripts/seed_demo.py`。角色见登录种子与路由，花种、存放型和状态见 `flower_inventory.py`、`010_flower_handover.sql`、`020_allocation_and_pickup.sql`。可安装 `backend/requirements.txt`，配置数据库、Redis、JWT，在 `backend` 运行 `uvicorn main:app` 和 `python -m core.queue_worker`。许可证见 [LICENSE](LICENSE)。
