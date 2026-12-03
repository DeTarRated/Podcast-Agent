<div align="center">

# Podcast Agent · 播客译听

**面向个人与小范围自托管的长程播客自动化翻译 Agent 与私人播客库**

自动追更外语播客 RSS · 主题兴趣过滤 · 说话人分离转写 · 领域知识库翻译与复核 · 审核箱与 12 小时自动审批 · 看点跳转与同步字幕播放 · 透明费用账本

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![Node.js](https://img.shields.io/badge/Node.js-22.19%2B-339933?logo=node.js&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Domain%20RPC-009688?logo=fastapi&logoColor=white)
![Fastify](https://img.shields.io/badge/Fastify-v5%20Web%20Gateway-000000?logo=fastify&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)
![Cloudflare R2](https://img.shields.io/badge/Cloudflare-R2%20Private%20Bucket-F38020?logo=cloudflare&logoColor=white)

[核心特性](#核心特性) · [界面预览](#界面预览) · [工作流与架构](#工作流与架构) · [快速开始](#快速开始) · [环境变量](#环境变量配置) · [日常使用](#日常使用指南) · [文档索引](#项目文档)

</div>

---

## 这是什么项目？

很多外语播客（例如 Sky Sports 英超评球、行业深度访谈）只通过 RSS 分发公开音频，不提供转写稿，更没有中文字幕。手动下载、转写、逐期喂给大模型翻译不仅琐碎，而且专有名词（球员、教练、战术术语、ASR 错听）每期都会反复翻车。

**Podcast Agent** 把「最终审核」之前的全部环节做成了一套可长期无人值守运行的自动化流水线，并附带开箱即用的 Web 工作台：

- **你只需要**：在网页里订阅想听的播客 RSS、配好关注主题，平时直接打开**私人播客库**听节目、看同步双语字幕和看点；有空时顺手在**审核箱**抽检几句。
- **系统自动完成**：条件轮询发现新期 → 按兴趣策略便宜筛题 → 固化原始音频 → 说话人分离转写 → 加载跨期领域知识库翻译与复核 → 开启 12 小时人工干预窗口 → 人工通过或到期自动审批 → 生成看点并上传 R2 私有桶发布。
- **可控成本**：典型 40～60 分钟节目单期全流程成本约 **$0.30**（转写约 $0.18 + 混合模型翻译复核约 $0.12），无新节目时空闲**零付费调用**。

---

## 核心特性

### 智能订阅与可视化发现策略
- **可视化管理 RSS 源**：内置 Apple Podcasts 检索与 RSS 探测，支持一键添加、启停与删除订阅源；首次添加默认仅建历史基线，避免把上百期存量节目一次性送去扣费。
- **零成本轮询 + 便宜模型筛题**：支持 ETag / `If-Modified-Since` 条件请求（304 零后续开销）；入队前支持关键词预过滤与轻量 LLM 标题/简介分类（每期 `<$0.005`），只把你真正关心的主题送进转写流水线。

### 说话人分离转写与跨期领域知识库
- **精准时间轴**：接入 ElevenLabs Scribe v2，开启说话人分离并保留词级时间戳，由词级重组引擎生成「一句一条」的英文 SRT，同时记录每条字幕的时间轴溯源（原始转写点 vs 插值点）。
- **越译越准的翻译流水线**：复用 `translate-srt` 全套流程（输入体检、领域知识库加载、术语表生成、快模型翻译、高档模型复核、重切分），跨期沉淀专名译名、术语偏好与 ASR 错听变体。

### 审核箱、定点修订与 12 小时超时审批
- **异步审核体验**：支持多期待审节目积压，等待期间不占用模型会话；界面提供双语逐条对照、点击字幕同步跳播、行内快捷编辑、切换复核版 / 重切分版、按时间范围驳回局部重跑。
- **人工优先不丢失**：所有人工修改以源稿版本、时间范围与原文 hash 持久化到 `override` 表；即使局部重跑生成新译稿，人工改动也会自动重新应用，遇到映射冲突则阻断发布并提示处理。
- **不强迫逐期盯守**：新待审版本默认开启 12 小时人工干预窗口；抽检满意可立即通过，想慢慢校对可点「保留待审」暂停倒计时，到期未干预则自动审批并进入交付。

### 私人播客库与同步播放体验
- **一站式收听页**：底部全局悬浮播放器（支持 0.75×～2.0× 倍速、快捷键、进度条看点打点与断点续听）、正文同步高亮双语字幕、一键点击看点时间点跳转、支持中文字幕 SRT 下载。
- **私有安全交付**：已批准节目上传至 Cloudflare R2 私有桶，服务端按需签发短期、限定对象范围的预签名 URL；已发布节目随时支持「再次编辑」，修订期间旧版继续在线，新版完整交付后原子切换。

### 防重复计费、断点恢复与透明账本
- **不花冤枉钱**：所有外部付费调用遵循「预算准入 + 限流闸门 + 先写 `intent` 再发请求 + 回填 `outcome`」机制；结合 Pi Durable checkpoint 断点恢复，进程重启或网络中断不会自动重发已发起的付费请求。
- **「用量与费用」可视化面板**：顶栏拆分**已确认费用**与**在途 / 待对账预留**（失败调用不计入总额），支持分环节费用分布条、**按节目汇总**（超 `$0.50` 目标线 / `$0.55` 上限高亮预警）、人类可读的 token/时长摘要与可展开审计原文；遇到网络未知状态（`unknown`），管理员可在网页直接核销为「已计费」或「未计费」。

---

## 界面预览

> 截图占位已预留，建议将实际截图放至 `docs/assets/` 目录后即可在 GitHub 自动渲染。

| 私人播客库与同步播放（`#/library`） | 审核箱与双语行内校对（`#/review`） |
| :---: | :---: |
| ![私人播客库与同步字幕看点页](docs/assets/screenshot-library.png) | ![审核箱与逐条双语校对界面](docs/assets/screenshot-review.png) |
| **订阅源与发现策略（`#/discover`）** | **用量与费用及核销面板（`#/usage`）** |
| ![RSS 订阅源检索与兴趣过滤策略](docs/assets/screenshot-discover.png) | ![费用拆分、按节目汇总与管理员核销](docs/assets/screenshot-usage.png) |

---

## 工作流与架构

### 端到端数据流

```mermaid
flowchart LR
    RSS["RSS Feed 轮询<br/>ETag / 304 去重"] --> Filter["兴趣策略过滤<br/>排除词 + 轻量分类"]
    Filter --> Download["音频下载与固化<br/>SHA-256 首版保护"]
    Download --> Scribe["ElevenLabs Scribe v2<br/>说话人分离 + 词级时间戳"]
    Scribe --> Translate["translate-srt 流水线<br/>知识库 + 翻译 + 复核"]
    Translate --> Review["Web 审核箱<br/>人工校对 / 12h 超时审批"]
    Review -- "按时间范围驳回" --> Translate
    Review --> Delivery["看点生成 + R2 私有上传"]
    Delivery --> Library["私人播客库<br/>同步字幕 / 看点 / SRT 下载"]
```

### 四层目录结构

项目严格按「发现 → 执行 → 审核 → 交付」四层边界组织，层间只经数据契约与窄接口交互：

| 目录 | 所属分层 | 核心职责 |
| --- | --- | --- |
| `discover/` | 发现层 | RSS 源管理、Apple Podcasts 检索、条件轮询、主题过滤策略与候选入队 |
| `runner/` | 执行层 | Pi Durable 长程编排、checkpoint 恢复、模型预算包装器、主循环调度 |
| `pipeline/` | 执行层 | 音频下载固化、Scribe 转写与恢复、词级 SRT 重组、翻译编排与 `override` 合并 |
| `state/` | 跨层契约 | SQLite 业务与权威账本 schema/迁移、PostgreSQL 任务队列/多用户鉴权、成本报表 |
| `review/` | 审核层 | FastAPI 内部领域服务（`8788`）、Fastify Web 网关（`8787`）、原生静态前端（无构建步骤） |
| `delivery/` | 交付层 | 固定模板看点校验、Cloudflare R2 上传、动态预签名 URL 与节目库发布切换 |
| `skills/` | 翻译技能 | 复用的 `translate-srt` 字幕处理与知识库工具 |
| `config/` | 配置示例 | 兴趣过滤策略模板（[interest-policy.example.json](config/interest-policy.example.json)） |
| `docs/` | 项目文档 | 权威需求、架构、数据模型、API 参考、高并发方案与实测报告 |

---

## 快速开始

### 环境准备

- **Python 3.12+**（推荐使用 [`uv`](https://docs.astral.sh/uv/) 管理虚拟环境与依赖）
- **Node.js 22.19+**（直接运行 `--experimental-strip-types`，前端为原生 HTML/CSS/JS，零构建步骤）
- **Docker & Docker Compose**（用于一键拉起本地 PostgreSQL 16 与 Redis 7）
- **外部服务凭据**（仅执行真实自动化主链时需要；如仅体验 Web 审核台和本地测试可先留空）：
  - **ElevenLabs API Key**（语音转写 Scribe v2）
  - **DeepSeek API Key**（节目分类、Agent 编排、字幕翻译与复核）
  - **Cloudflare R2** 私有桶及最小权限读写密钥（已批准节目发布与签名播放）

### 克隆并安装依赖

```bash
git clone https://github.com/DeTarRated/Podcast-Agent.git
cd Podcast-Agent

# 安装 Python 依赖
uv sync

# 安装审核前端网关与执行层 Runner 的 Node 依赖
npm --prefix review ci
npm --prefix runner ci
```

### 启动 PostgreSQL 与 Redis

仓库内置了开发期 `docker-compose.yml`（端口仅绑定 `127.0.0.1`，不对外暴露）：

```bash
docker compose up -d postgres redis
```

### 环境变量配置

在仓库根目录创建 `.env`（**请勿提交到 Git**，权限建议设为 `chmod 600 .env`）：

```dotenv
# === 数据库与协调服务 ===
PODCAST_AGENT_DB=var/podcast_agent.db
PODCAST_POSTGRES_DSN=postgresql://podcast_agent:podcast-dev@127.0.0.1:5432/podcast_agent
PODCAST_REDIS_URL=redis://127.0.0.1:6379/0
PODCAST_REDIS_PREFIX=podcast_agent

# === Web 审核台与多用户鉴权 ===
PODCAST_REVIEW_HOST=127.0.0.1
PODCAST_REVIEW_PORT=8787
PODCAST_MULTIUSER=1
PODCAST_DOMAIN_URL=http://127.0.0.1:8788
PODCAST_DOMAIN_TOKEN=replace-with-a-long-random-token
# 本地 HTTP 调试设 0；生产 HTTPS 务必设 1
PODCAST_AUTH_SECURE_COOKIE=0

# 如想跳过多用户登录、改用最简 Basic Auth 单人模式，可设 PODCAST_MULTIUSER=0 并配置：
# PODCAST_REVIEW_USER=owner
# PODCAST_REVIEW_PASSWORD=replace-with-strong-password

# === 模型与转写凭据 ===
ELEVENLABS_API_KEY=your-elevenlabs-api-key
DEEPSEEK_API_KEY=your-deepseek-api-key
PODCAST_MODEL_TRANSLATE=deepseek/deepseek-chat
PODCAST_MODEL_REVIEW=deepseek/deepseek-reasoner
PODCAST_MODEL_RESEARCH=deepseek/deepseek-chat

# === 领域知识库路径（可选，指向你的独立知识库目录）===
# TRANSLATE_SRT_HOME=/path/to/your-kb-repo

# === 成本估算与价格校准（用于付费调用前预算准入，防止失控扣费）===
PODCAST_ESTIMATE_VERSION=v1
PODCAST_ESTIMATE_MAX_DURATION_SECS=5400
PODCAST_ESTIMATE_SCRIBE_USD_PER_HOUR=0.22
PODCAST_ESTIMATE_TRANSLATE_USD=0.40
PODCAST_ESTIMATE_REVIEW_USD=0.40

PODCAST_MODEL_PRICE_MODELS=deepseek/deepseek-chat,deepseek/deepseek-reasoner
PODCAST_MODEL_PRICE_SOURCE=https://api-docs.deepseek.com/quick_start/pricing
PODCAST_MODEL_PRICING_DATE=2026-12-01

# 如启用 --classify 付费分类，还需配置分类价格边界与策略文件：
PODCAST_CLASSIFY_POLICY=config/interest-policy.json
PODCAST_CLASSIFY_PRICE_MODEL=deepseek-chat
PODCAST_CLASSIFY_PRICING_SOURCE=https://api-docs.deepseek.com/quick_start/pricing
PODCAST_CLASSIFY_PRICING_DATE=2026-12-01
PODCAST_CLASSIFY_MAX_INPUT_TOKENS=20000
PODCAST_CLASSIFY_MAX_OUTPUT_TOKENS=256
PODCAST_CLASSIFY_MAX_INPUT_USD_PER_MILLION=0.28
PODCAST_CLASSIFY_MAX_OUTPUT_USD_PER_MILLION=0.42

# === Cloudflare R2 私有桶（交付已批准节目时必填）===
R2_ENDPOINT=https://<account-id>.r2.cloudflarestorage.com
R2_BUCKET=your-private-podcast-bucket
R2_REGION=auto
R2_ACCESS_KEY_ID=your-r2-access-key
R2_SECRET_ACCESS_KEY=your-r2-secret-key
R2_URL_EXPIRES_SECONDS=900

# === 自动化业务总开关（默认关闭，防止误触发付费调用）===
PODCAST_BUSINESS_ENABLED=0
```

> **提示**：定价校准日期（`PODCAST_MODEL_PRICING_DATE` / `PODCAST_CLASSIFY_PRICING_DATE`）默认校验不超过 30 天，用于在模型调价时主动提醒核对单价。策略文件可直接复制示例：`cp config/interest-policy.example.json config/interest-policy.json`。

### 初始化数据库与管理员账号

```bash
# 初始化 PostgreSQL schema
uv run python -m state.postgres.migrations

# 创建管理员账号（密码仅从环境变量读取，不进入命令行历史）
PODCAST_NEW_USER_PASSWORD='change-to-strong-password' \
  uv run python -m state.postgres.user_cli create-user \
  --email owner@example.com --role owner
```

### 启动 Web 服务

打开两个终端分别启动内部领域服务与 Web 网关：

```bash
# 终端 A：启动 FastAPI 内部领域服务（仅监听 127.0.0.1:8788）
uv run python -m uvicorn review.api:app --host 127.0.0.1 --port 8788

# 终端 B：启动 Fastify 审核与私人播客库入口（监听 127.0.0.1:8787）
npm --prefix review start
```

浏览器访问 `http://127.0.0.1:8787/login`，使用刚创建的管理员账号登录即可进入工作台。

---

## 日常使用指南

### 添加订阅源与配置兴趣策略

登录工作台后，点击顶部导航栏 **「订阅与发现」**（`#/discover`，仅管理员可见）：

- **订阅源管理**：可直接按关键词检索 Apple Podcasts 节目，或粘贴任意 RSS URL 点击「探测」，预览近期节目后一键添加订阅。默认仅建立历史基线，后续新发布节目才会入队。
- **发现策略**：可视化编辑关注主题（label 与别名 tag）、为单个订阅源覆盖关注主题、配置零成本排除词（例如排除不关注的运动项目），并实时预览生成的分类提示词。

也可以通过命令行快速管理订阅源：

```bash
uv run python -m discover.cli feed-add --name "Sky Sports PL" --url "https://feeds.captivate.fm/..."
uv run python -m discover.cli feed-list
```

### 试跑与开启自动化主循环

业务主循环（`runner/src/business-cycle.ts`）把「发现轮询 → 任务执行 → 超时审批 → R2 交付」串成单次按需运行的批处理脚本，队列清空即退出，不留常驻空转进程。

在真正扣费前，强烈建议先执行 `--dry-run` 预检：

```bash
# 安全试跑：仅打印计划，不请求 RSS、不触发任何供应商付费调用
node --experimental-strip-types runner/src/business-cycle.ts --dry-run
```

确认无误后，将 `.env` 中 `PODCAST_BUSINESS_ENABLED` 设为 `1`，即可手动运行一轮或接入系统 `cron`（建议每 15 分钟一次）：

```bash
# 执行一轮完整业务循环
node --experimental-strip-types runner/src/business-cycle.ts
```

也可以按阶段单独触发（适合排查或受控验证）：

```bash
# 仅轮询 RSS 并分类入队
uv run python -m discover.cli poll --classify

# 仅执行待处理队列中的下载 / 转写 / 翻译任务
node --experimental-strip-types runner/src/drive-pending.ts

# 仅扫描到期的 12 小时审核窗口并自动审批
uv run python -m review.cli auto-approve-due

# 仅生成看点并上传已批准节目到 R2
node --experimental-strip-types runner/src/drive-delivery.ts
```

> **紧急熔断**：随时在项目下创建 `PODCAST_BUSINESS_PAUSE_FILE` 指向的暂停文件（或将 `PODCAST_BUSINESS_ENABLED=0`），所有付费边界都会立即失败关闭，不再产生任何外部调用。

### Web 工作台页面与快捷键

| 页面路由 | 功能说明 |
| --- | --- |
| `#/library` | 私人播客库首页：按节目源与发布时间浏览全部已发布节目 |
| `#/library/episodes/:id` | 单期收听页：音频播放、同步双语字幕、看点点击跳转、SRT 下载、「再次编辑」 |
| `#/review` | 审核箱：查看全部待审、驳回重跑与待交付节目 |
| `#/episodes/:id` | 审核详情页：原文/译文逐条对照、行内编辑、切换版本、通过、保留待审、按范围驳回 |
| `#/discover` | 订阅与发现管理（管理员）：RSS 源检索/探测/增删与可视化分类策略编辑 |
| `#/usage` | 用量与费用：已确认费用 vs 预留拆分、分环节占比、按节目汇总超标预警、管理员核销 |

内置常用键盘快捷键（页面右上角可随时查看说明）：

| 快捷键 | 作用 |
| --- | --- |
| `Space` | 播放 / 暂停当前音频 |
| `←` / `J` 与 `→` / `L` | 快退 15 秒 / 快进 30 秒 |
| `[` / `]` | 降低 / 提高播放倍速 |
| `/` | 快速聚焦搜索框（节目库或字幕全文检索） |
| `⌘/Ctrl + Enter` | 审核编辑字幕时快速保存 |
| `Esc` | 关闭弹窗或取消当前字幕编辑 |

### 费用监控与待对账核销

如果某次转写或模型调用因网络超时落入 `unknown`（待对账）状态，系统会保留其预留额度且绝不自动重发：

- **网页核销（推荐）**：管理员在 `#/usage` 页面点击「待对账」卡片筛选出异常记录，在供应商后台确认是否实际扣费后，点击行内 **「核销」** 按钮：
  - 选 **确认已计费**：可回填实际费用与 token 数量并标为 `success`。
  - 选 **确认未计费**：标为 `failed` 并自动释放预留额度（记 `$0.00`）。
- **CLI 核销**：同样支持通过命令核销：
  ```bash
  # 核销为已计费
  uv run python -m state.ledger_cli reconcile --call-ref "<call_ref>" --amount-est 0.0042

  # 核销为未计费（失败）
  uv run python -m state.ledger_cli reconcile --call-ref "<call_ref>" --status failed --reason "供应商后台无扣费记录"
  ```

---

## 生产部署与自检

### VPS 单机自托管建议

本项目在 2 核 / 4 GB 内存的 Linux VPS 上即可平稳运行：

- **长驻服务**：使用 `systemd` 托管 `podcast-domain.service`（`127.0.0.1:8788`）与 `podcast-review.service`（`127.0.0.1:8787`），PostgreSQL 与 Redis 仅监听回环地址。
- **私有访问**：个人内测可直接通过 SSH 端口转发访问（`ssh -L 18787:127.0.0.1:8787 ubuntu@<VPS_IP>`）；若需域名公网访问，请在前面挂 Caddy / Nginx 配置 HTTPS，并开启 `PODCAST_AUTH_SECURE_COOKIE=1` 与强密码。
- **定时调度与备份**：业务主循环交由 `cron` 或 `systemd timer` 按需触发；建议同时开启定时备份（SQLite backup API + `pg_dump` + 产物打包）。详细运维记录见 [docs/HANDOFF.md](docs/HANDOFF.md)。

### 本地测试与类型检查

```bash
# Python 单元测试（默认跳过需外部 PG/Redis 的集成用例；无真实付费调用）
uv run pytest

# 审核网关（Fastify）类型检查与测试
npm --prefix review run typecheck && npm --prefix review test

# 执行层 Runner 类型检查与测试
npm --prefix runner run typecheck && npm --prefix runner test
```

---

## 当前边界与非目标

为了保持系统小巧、可靠、可长期自维护，本项目明确划定了以下边界：

- **专注音频播客**：当前只处理 RSS 公开音频（mp3），不做视频切片或视频转码。
- **私人使用优先**：定位为个人或受控小范围私人播客库，不做公开内容再分发。
- **简体中文输出**：目标翻译语言为简体中文，不内置多语种切换。
- **不绕过审核窗口**：新译稿先入待审核箱，仅允许人工提前通过或 12 小时到期后自动发布。

---

## 项目文档

仓库内保留了完整的架构设计与实测文档，适合进一步了解工程细节或二次开发：

| 文档 | 内容说明 |
| --- | --- |
| [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) | 权威功能需求、状态机与成本透明约束 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 四层架构划分与层间接口边界 |
| [docs/TECH_STACK.md](docs/TECH_STACK.md) | 技术选型、目录映射与 VPS 部署拓扑 |
| [docs/DATA_MODEL.md](docs/DATA_MODEL.md) | SQLite 与 PostgreSQL 逐表字段及约束 |
| [docs/API_REFERENCE.md](docs/API_REFERENCE.md) | HTTP 路由、鉴权语义与参数契约 |
| [docs/HIGH_CONCURRENCY_REQUIREMENTS.md](docs/HIGH_CONCURRENCY_REQUIREMENTS.md) | 任务队列、Redis 限流、预算与多用户并发设计 |
| [docs/ROADMAP.md](docs/ROADMAP.md) | 主线与支线全景状态 |
| [docs/HANDOFF.md](docs/HANDOFF.md) | 当前验证状态、VPS 运行入口与运维自检手册 |
