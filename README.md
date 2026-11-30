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

五服务使用 Python 3.11/FastAPI、PostgreSQL、Redis、worker、Nginx。业务代码在 `backend/domain`，约束在 `backend/migrations`，幂等种子在 `backend/scripts/seed_demo.py`。角色见登录种子与路由，花种、存放型和状态见 `flower_inventory.py`、`010_flower_handover.sql`、`020_allocation_and_pickup.sql`。可安装 `backend/requirements.txt`，配置数据库、Redis、JWT，在 `backend` 运行 `uvicorn main:app` 和 `python -m core.queue_worker`。许可证见 [LICENSE](LICENSE)。
