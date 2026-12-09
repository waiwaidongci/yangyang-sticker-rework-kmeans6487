# 公益导视贴纸残胶复擦分组

栖溪周末公益活动联络站的六人撤展班，负责回收活动导视牌的纯后端工作流。拆掉可移除指示贴后，撤展员抽测微区残胶覆盖、散点和棉布拖滞。按最黏读数派工会遗漏大块薄残胶和细碎斑，整张牌反复复擦又占用交接时间。向复擦工位发布按残留画像分组的微区工单，按可用工位数先覆盖不同板面和代表性工况。

## 目录结构

```text
├── backend/                   构建 FastAPI 服务和后台计算进程
│   ├── migrations/            PostgreSQL 建表脚本，定义用户、数据集、计算任务和审核记录
│   ├── scripts/               装载演示账号和样本数据
│   │   └── seed_demo.py       创建演示用户并导入本项目的样本批次
│   ├── src/                   API 和后台任务共用的 Python 源码
│   │   ├── app.py             FastAPI 应用入口，挂载路由和中间件
│   │   ├── worker.py          后台进程入口，领取并执行队列中的计算任务
│   │   ├── domain/            公益导视贴纸残胶复擦分组的输入约束、算法和样本生成逻辑
│   │   │   ├── contract.py    定义观测字段、取值范围和计算参数
│   │   │   ├── algorithm.py   实现K-means 聚类与冻结锚点增量画像
│   │   │   ├── review.py      微区人工确认队列与批量复核的纯逻辑
│   │   │   └── fixture.py     生成演示用的合成观测数据
│   │   ├── models/            读写 PostgreSQL 中的用户、数据集、任务和审计记录
│   │   ├── routes/            提供登录、数据集导入、任务查询和结果审核接口
│   │   ├── schemas/           校验数据集和计算任务的请求字段
│   │   └── services/          处理数据导入、执行计算，并导出审核通过的结果
│   ├── Dockerfile             构建 API 和后台进程共用的镜像
│   └── requirements.txt       后端 Python 依赖
├── gateway/                   Nginx 入口配置，将 HTTP 请求转发至后端 API
└── docker-compose.yml         配置网关、API、后台进程、PostgreSQL 和 Redis
```

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18310/healthz
curl --fail http://127.0.0.1:18310/api/workflow
```

直接访问 API 使用端口 19310，通过网关使用 18310，PostgreSQL 映射至 17810。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `qixi-wayfinding-rework-Q23.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-sticker-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/wayfinding-adhesive-coupons` 定位 `qixi-wayfinding-rework-Q23.csv`。自有批次通过 `POST /api/wayfinding-adhesive-coupons` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待人工确认的微区；`diagnostics.profile_model` 保存本次画像的冻结质心与距离门槛。
5. 同一批补板后以**相同名称**重新导入完整行集：相同内容返回原批次 ID，追加了板的内容生成同一 `lineage_id` 下的新版本（`version` 递增、新 `dataset_id`），旧版本及其运行、发布原样保留。新运行自动以本 lineage 最近一次成功运行的冻结画像为锚点评分，既有微区的画像与复核结论逐 ID 沿用，不会因补入干净板或重残胶板而整体重拟合漂移；新出现的极端读数按原门槛全部进入人工确认队列。
6. 审核员检查 K-means 聚类指标 `holdout_silhouette`（描述冻结画像本身的留出质量，门槛 ≥ 0.46，低质量输出只能拒绝），并通过 `GET /api/runs/{id}/micro-reviews` 查看队列。
7. 审核员用 `PUT /api/runs/{id}/micro-reviews` 批量写入每个待确认微区的 `confirmed`（确认残胶、进复擦）或 `cleared`（排除）。请求体为 `{"decisions":[{"id":"qx-micro-013","verdict":"confirmed","note":"…"}]}`，也接受 `reviews`/`items` 键、`{id: verdict}` 映射以及 `confirm`/`clear` 等别名；重复提交按 `(run_id, micro_id)`  upsert，不新增结果，240 个微区的批量复核为毫秒级。也可用 `PUT /api/runs/{id}/micro-reviews/{micro_id}` 逐条处理。
8. 全部 `review=true` 微区都有人工结论后，审核员才能向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明；仍有未复核异常时，批准与发布均返回 `409 manual_confirmation_required` / `manual_review_pending`，异常未经复核不会自动发布。
9. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 与版本号的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。发布清单是运行报告的不可变快照；源数据更新产生新版本后，旧 `run_id` 的发布仍可访问且记录数、SHA 不变。
10. 提交运行时携带 `Idempotency-Key` 可复用同一请求；不带该头时，服务按 `(分析员, dataset_id, 参数)` 派生内容键，重跑同一批同样复用既有运行，不新增结果。

登录请求样例

```bash
curl --fail http://127.0.0.1:18310/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-sticker-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一；重复上传相同内容返回同一批次 ID，同名但行集变化（如补入板）则生成同一 lineage 的新批次版本，可用 `GET /api/wayfinding-adhesive-coupons/{dataset_id}/versions` 查看版本链。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/sign-removal-rework?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

撤展班用面积网格、散点计数和棉布拖滞读数快速检查可重复使用导视板。JSON 样本名为 `qixi-wayfinding-rework-Q23.csv`，包含 9 张板各 20 个微区。分析员跑完残胶画像后由品控员审批，复擦工位按板号和位置领单。

每列用拟合样本标准差缩放，K-means 以平方欧氏距离求质心。固定种子按 ID 划出五分之一留出样本，指标为留出分配的平均轮廓系数。记录最邻近与次邻近距离比，最邻近距离超过拟合分位数门槛或距离比达到 0.80 时转人工确认。重复板位或不足指定聚类数量的不同观测值会使作业失败。

画像一旦在既有 180 个微区上拟合并随运行报告保存（`diagnostics.profile_model` 含缩放参数、有序质心与距离门槛），同 lineage 的补板重跑就以该冻结画像为锚点评分：旧 ID 的画像、距离与复核判断逐字沿用，新增微区只按旧门槛判定是否转人工。这样补三块干净板不会扰动既有结论，补三块重残胶板时 60 个异常微区会全部落入人工队列而不是被全局重拟合吞并进旧画像。算法标记只是候选；每个 `review=true` 的微区必须经 `/api/runs/{id}/micro-reviews` 写入人工结论，运行才能批准、发布，240 个微区的批量复核要求在 5 秒内完成。

`capacity` 计一次复擦或人工确认的微区额度。候选包含边界测点和有明显残留的微区。依次排序为已分得名额的画像数、板面数、是否需人工复看、覆盖读数，尽量让多个代表工况和板面进入本次工单。复擦后仍由值班员复测板面。

验证可比较容量 0、5 及覆盖全部候选时的积压量，核对同板位输入重复时报错，以及打乱行序后留出指标可复现。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `board` | 类别字符串 |
| `position` | 1–200 |
| `residue_area_pct` | 0–100 |
| `speck_count` | 0–100 |
| `cloth_drag_n` | 0.01–15 |

调优字段为 `cluster_count`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
