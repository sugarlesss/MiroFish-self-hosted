# MiroFish 自部署改造计划

| 项目 | 内容 |
| --- | --- |
| 日期 | 2026-11-30 |
| 状态 | 已实施，本机端到端验收通过 |
| 实施基线 | `sugarlesss/MiroFish-self-hosted` 的 `main@7657031`，与调研时的官方主分支一致 |
| 启动目标 | 配好 `.env` 后，在项目根目录执行 `docker compose up -d --build --wait` |

## 目标

用一个 `docker-compose.yml` 启动 MiroFish 前后端。知识图谱和业务数据存储在本机，默认运行模式无需 Zep Cloud 账号或 API Key。保留官方版的上传材料、建图、角色生成、模拟和报告流程，以及中英文界面。

首版沿用 Command Code GOAT 的 `deepseek/deepseek-v4.1-flash`。应用和图谱在本机运行，发给模型的提示和材料片段仍会发送给 Command Code。完全离线推理是后续选项。

## 调研依据

| 来源 | 可借鉴的实现 |
| --- | --- |
| [官方基线](https://github.com/666ghj/MiroFish/tree/7657031) | 保留现有业务流程、OASIS 模拟和前端接口。现有 Compose 拉取官方镜像，Dockerfile 运行开发服务器。 |
| [MiroFish-Offline](https://github.com/nikmcfly/MiroFish-Offline/blob/313fe64/docker-compose.yml) | 参考单文件编排、服务就绪检查和数据卷。它的 Docker 配置使用 NVIDIA GPU，Ollama 模型需要额外下载，模板里的 `localhost` 也需要按容器网络调整。 |
| [bowencraft/MiroFish-local](https://github.com/bowencraft/MiroFish-local/blob/0f67776/infra/graph-stack/docker-compose.yml) | 参考图谱服务的持久化与就绪检查。Neo4j 和 Qdrant 独立编排，应用没有纳入同一个本地构建流程。 |
| [Graphiti 分支](https://github.com/koushikraj-s/mirofish/blob/8b37713/backend/pyproject.toml) | Graphiti 加 Neo4j 可作为时序图谱备选。该方案增加数据库服务，并涉及 Graphiti 与 OASIS 的 Neo4j 驱动版本协调。 |
| [MarketMirror](https://github.com/DarkWorldCoder/market-mirror/blob/4ec9a5c/backend/app/utils/local_graph.py) | 参考 SQLite 适配器的批量入库、进度状态、图谱查询和中文关键词检索。它使用 `zep-cloud` 的 SDK 类型作为兼容层。 |
| [上游 SQLite PR #650](https://github.com/666ghj/MiroFish/pull/650/files) | 参考 SQLite 存储和配置思路。该补丁基于较旧的建图流程，适配时以当前版本的批处理接口为准。 |

## 实施步骤

### 1. 接入本地图谱

- 以 SQLite 为默认图谱后端，沿用现有客户端入口。覆盖建图、分批写入、批次状态、节点和边的读取与分页、图谱搜索、模拟记忆写回和删除。
- 将启动与接口的校验改为按图谱后端判断。SQLite 模式无需 Zep Key。首版可复用锁定版本的 SDK 类型，云服务调用留在显式启用的 Zep 模式里。
- 实体和关系由配置的大模型抽取。首版提供中文可用的本地关键词检索，向量检索作为后续增强。验证重复写入、抽取失败和中断重试时的状态与数据一致性。
- 将 SQLite 文件放进后端的持久化数据目录。保证图谱、上传材料、模拟结果和报告在容器重建后仍可读取。

### 2. 改造 Docker 构建和启动

- 根目录只用一个 `docker-compose.yml` 编排 `web` 和 `api`，两个镜像均从 fork 的源码构建。锁定满足 Vite 版本要求的 Node 版本，并用现有锁文件安装前后端依赖。
- `web` 提供构建后的静态前端，通过同源 `/api` 转发给 `api`。Compose 默认只在宿主机回环地址公开 `52371`。修正前端默认将浏览器请求发到 `localhost:5001` 的行为，并验证上传大小与长请求超时。
- `api` 使用单进程、多线程运行，兼容目前的进程内任务状态和 OASIS 子进程。配置健康检查与停机宽限时间，Web 等待 API 就绪后启动。
- 大模型 URL、Key 和模型 ID 通过 `.env` 注入后端。维护 `.env.example` 作为配置说明，确保真实密钥只在运行时进入后端容器。
- 在镜像里预装 OASIS 使用的分词文件。Twitter 默认使用 OASIS 的随机推荐器，可通过 `OASIS_TWITTER_RECSYS=twhin-bert` 启用上游的推荐模型。
- 单平台和双平台统一通过现有的 OASIS 并行脚本启动。动作日志处理和图谱记忆写回完成后发布模拟完成状态，并保留进程用于采访。

### 3. 验收

- [x] `docker compose config --quiet` 通过。
- [x] 在 Apple Silicon 上执行 `docker compose up -d --build --wait`，两个 ARM64 容器健康，主页和报告路由返回 HTTP 200。本次依赖构建使用通过锁文件哈希校验的本地 wheel。
- [x] `.env` 未设置 `ZEP_API_KEY`。使用 GOAT 的 `deepseek/deepseek-v4.1-flash` 上传中文样例，生成 7 个图谱节点、6 条关系和 6 个角色。
- [x] 完成 12 轮 Twitter 模拟，活跃角色发布的 2 条帖子写回 SQLite，报告查询接口可检索这两条活动。报告生成时两批角色采访各返回 5 份回答，生成 4 个正文小节。
- [x] 自动化测试覆盖抽取失败、重试去重和中断后的队列恢复。强制重建两个容器后，通过同源 API 读回图谱、完成的模拟和 Markdown 报告。
- [x] 验收流程的 API 容器 HTTPS 代理记录仅观察到 `api.commandcode.ai:443`。SQLite 客户端测试同时确认默认模式不实例化 Zep Cloud 客户端。

### 验收记录（2026-12-01）

- 后端 134 项测试和根目录 28 项测试通过，Python 锁文件与 Compose 配置检查通过。
- Nginx 对超过 50 MiB 的请求返回 HTTP 413。运行配置的 API 读取超时为 310 秒，实际验收的同步建图请求正常返回。
- 本机无 wheel 缓存的首次构建因 Torch 下载连接中断未跑完。通过 `MIROFISH_WHEEL_DIR` 完成本机构建，运行时 GOAT 请求使用 Docker Desktop 出站代理。真实密钥保存在 Git 忽略的 `.env`。
- 样例为虚构的青石公园延时开放讨论。[本机样例报告](http://localhost:52371/report/report_e638ca2685c8)。
