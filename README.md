# 铭检 · 山地水文碑刻洪水刻线迁移

北岫地志室有几块记录历史洪痕的碑。修路后需要在展示台复刻，档案组用不同年代的水准基准、编号接近的拓印、纸上手工距权估计，容易混用高程和原件。这个后端根据同一观测基准复核近处标石及留一误差，记录实际展台测量，最后将拓印号与现代复刻刻线关联。

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18630/health
docker compose down -v --remove-orphans
```

HTTP 网关 18630，FastAPI 19630，PostgreSQL 18130。Python 3.11 API 文档见 `/openapi.json`。Docker 还运行 PostgreSQL 任务 worker、Redis 及 Nginx。使用 `backend/requirements.txt` 可在本地配置 `PROJECT_ID`、`JWT_SECRET`、`DATABASE_URL` 和 `REDIS_URL` 执行 API 和 `python -m core.queue_worker`。示例启用 `SEED_DEMO`。admin、operator、viewer 分别用 admin-wangxu-demo、operator-wangxu-demo、viewer-wangxu-demo。管理员建测网、录石刻和签卡，操作员提出新刻线和现场水准，viewer 查留存的复核材料。

1. 09:00 找 `FM-1954` 和原拓印 `WAX-1954`，归属 `DAT-1985`。
2. 09:15 提 `MOVE-NH7` 在 `STONE-40`，局部平面坐标 (20 m,15 m)。
3. 09:25 用同测网四锚点得 13.050 m，留一误差进入复核单。
4. 10:00 误用 `BEN-X` 的另一测网被挡，改用 `BEN-A`。
5. 10:35 复测实际 13.055 m，并补录同网 `BEN-E`。旧模型工作表此时失效，重新核算。
6. 11:00 另一人签 `INSCR-075`，元数据、现场水准、原拓印共存。

IDW 使用 160 m 内且同测网的参照、距离平方倒数，入选至少四点且目标位于周边参照范围内。若与参照同点则直接使用其高度。留一平均绝对误差不得大于 0.12 m，现场离差不得大于 0.10 m，模型输入新增时须重算。数据为合成展陈演示，单位和状态见迁移 010/020 与 `domain/idw.py`、`domain/cards.py`。许可证见 LICENSE。

## 目录结构

```text
├── backend/                         FastAPI 应用、业务处理和后台任务
│   ├── main.py                      应用入口，注册 API 路由并在启动时执行数据库迁移
│   ├── Dockerfile                   构建 API 和 worker 共用的 Python 镜像
│   ├── requirements.txt             Python 依赖清单
│   ├── core/                        运行配置、权限、数据库、审计与任务队列
│   │   ├── config.py                读取数据库、Redis 和应用运行配置
│   │   ├── auth_routes.py           登录和身份查询接口
│   │   ├── jobs.py                  后台任务入队与状态查询
│   │   └── queue_worker.py          从 PostgreSQL 取任务，执行后记录结果并更新 Redis 心跳
│   ├── domain/                      河道水文碑、标石插值、展台复刻及迁移验收
│   │   ├── routes.py                业务 API 的路由入口
│   │   ├── benchmarks.py            登记高度基准和标石资料
│   │   ├── idw.py                   用反距离加权插值估算刻线高程
│   │   ├── interpolation_sheets.py  保存插值估计与误差复核单
│   │   ├── field_checks.py          保存展台现场核测证据
│   │   ├── tasks.py                 为 worker 注册本项目的异步任务
│   │   └── seed.py                  准备业务演示数据
│   ├── migrations/                  按编号执行的 PostgreSQL 迁移，覆盖河道底册、迁移工单与高程复证
│   │   └── 001_core.sql             创建账号、审计事件和任务队列表
│   └── scripts/                     演示环境初始化命令
│       └── seed_demo.py             初始化演示账号并导入业务样例
├── gateway/                         Nginx 网关配置
│   └── default.conf                 转发 HTTP 请求到 API，并限制登录频率
├── .env.example                     本地启动所需的环境变量示例
└── docker-compose.yml               编排网关、API、worker、PostgreSQL 与 Redis
```
