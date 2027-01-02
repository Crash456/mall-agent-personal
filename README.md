# Mall Agent

一个可以在本地完整启动的电商 Agent 教学项目。前端负责工作台与服务状态，Agent 服务使用 OpenAI Agents SDK 完成模型编排和工具调用，模拟商城服务提供确定性的商品业务数据。

## 项目结构

| 目录 | 技术栈 | 默认地址 | 职责 |
| --- | --- | --- | --- |
| `web/` | Node.js、Next.js、TypeScript | `http://127.0.0.1:3000` | 产品演示、Agent 界面与 `/status` 自检页 |
| `agent-service/` | Python、FastAPI、Uvicorn、OpenAI Agents SDK | `http://127.0.0.1:8001` | Agent 本体、对话接口与业务工具 |
| `mall-service/` | Python、FastAPI、Uvicorn | `http://127.0.0.1:8002` | 商品、库存等模拟业务 API |
| `mall-mcp-server/` | Python、MCP SDK、Uvicorn | `http://127.0.0.1:8003/mcp/` | 独立 MCP Demo，将工具调用转发到商城 REST API |
| `docs/` | Markdown | - | 架构、设计与课程 Demo 资料 |
| `codex_sessions/` | Markdown 会话导出 | - | 课程制作过程中导出的精简版 Codex 会话 |

## 目录结构

```text
mall-agent/
├── web/                    # 前端应用
├── agent-service/
│   ├── agent_service/
│   │   ├── api/            # HTTP 接口
│   │   ├── core/           # 配置与基础设施
│   │   ├── models/         # 领域模型
│   │   ├── services/       # OpenAI Agent Runtime
│   │   ├── tools/          # Agent 可调用工具
│   │   └── workflows/      # 工作流与编排
│   └── tests/
├── mall-service/
│   ├── mall_service/
│   │   ├── api/            # 模拟商城 HTTP 接口
│   │   ├── core/           # 配置与基础设施
│   │   ├── models/         # 商品、订单等领域模型
│   │   ├── repositories/   # 内存或数据库数据访问
│   │   ├── seed/           # 确定性演示数据
│   │   └── services/       # 业务服务
│   └── tests/
├── mall-mcp-server/        # 独立 MCP Demo 服务
├── docs/                   # 架构、开发说明与 Demo 需求
├── scripts/                # 启动与自检脚本
├── skills/codex-export/    # Codex 会话精简导出 skill
├── codex_sessions/         # Codex 会话导出
├── AGENTS.md               # 仓库协作约定
├── PRODUCT.md
├── DESIGN.md
└── Makefile
```

## 环境要求

- Node.js 24（由 `.nvmrc` 指定）
- Python 3.14（当前本地开发环境为 Conda 环境 `agent-camp`）
- GNU Make
- 可选：`DEEPSEEK_API_KEY`，用于导购对话的模型调用

## 安装

在仓库根目录执行：

```bash
conda activate agent-camp
make install
```

脚本会把三个 Python 项目以 editable 模式安装到当前激活的 Python 环境，并安装前端依赖。也可以手动执行：

```bash
python -m pip install --editable "agent-service[dev]" --editable "mall-service[dev]" \
  --editable "mall-mcp-server[dev]"
npm --prefix web install
```

如需启用真实模型，复制环境变量模板并填写 Key：

```bash
cp agent-service/.env.example agent-service/.env
```

在 `.env` 中填写 `DEEPSEEK_API_KEY`。模型名称、`base_url`、输出上限和超时在 `agent-service/config.yaml` 中配置，修改后重启 Agent 服务。

## 启动

一条命令同时启动三个服务：

```bash
make dev
```

打开以下地址：

- 服务状态：<http://127.0.0.1:3000/status>
- 多轮导购：<http://127.0.0.1:3000/chat>
- AgentOS 演示：<http://127.0.0.1:3000/demo>
- Agent API 文档：<http://127.0.0.1:8001/docs>
- 商城 API 文档：<http://127.0.0.1:8002/docs>

默认端口可通过 `WEB_PORT`、`AGENT_PORT`、`MALL_PORT` 覆盖。

如需单独运行商城和 MCP Server，请参考 [MCP Demo 启动说明](mall-mcp-server/README.md)。

## 自检

安装完成后执行：

```bash
make check
```

自检脚本会启动三个服务，等待健康检查通过，请求 `/status` 并确认页面显示“启动成功”，最后自动关闭本次启动的进程。

其他常用命令：

```bash
make test       # Python 测试 + 前端类型检查
make lint       # Ruff + TypeScript
make build      # 生产构建前端
```

导出精简版 Codex 会话：

```bash
make export-session \
  SESSION_ID=<session-id> \
  EXPORT_FILE=codex_sessions/2026-11-27-session.md
```

单独运行服务：

```bash
cd mall-service
python -m uvicorn mall_service.main:app --reload --port 8002

cd ../agent-service
python -m uvicorn agent_service.main:app --reload --port 8001

cd ../web
npm run dev
```

## 两轮商品推荐 Plan 演示

右侧学习面板默认隐藏。做 Plan 演示时，在 `agent-service/config.yaml` 中设置 `show_learning_panel: true`，重启 Agent 服务并刷新页面。也可在启动时通过 `AGENT_SHOW_LEARNING_PANEL=true` 临时开启。

使用已有的 `DEEPSEEK_API_KEY`，在仓库根目录运行 `make dev`。固定教学数据随 mall-service 启动自动加载，定义见 [推荐演示数据](mall-service/mall_service/seed/recommendation.py)。历史订单和浏览记录按用户读取，无记录时返回空列表。

1. 打开 <http://127.0.0.1:3000/chat>，点击「新对话」。输入区下方会显示「模拟用户 demo_001」。
2. 发送「我想换台笔记本，只从我最近看过的那几台里选，内存要比上一台大。主要用来写代码，重量无所谓。」本轮会查历史订单和浏览记录，只追问预算。
3. 在同一个会话发送「最多 8,000 元。」Agent 会复用历史查询，完成预算追问步骤，然后搜索并推荐「轻行 14 Pro」。
4. 在右侧「采购需求与候选」查看推荐 Plan 的目标、Checkpoint 逐项依据、两轮执行步骤和 Context 查询状态。展开「Tool 调用记录」可核对真实请求参数。在「采购需求 SPEC」下可通过「查看历史版本」切换快照。点击输入区下方的「查看会话执行记录」，返回 JSON 中的 `recommendation_plans` 包含 `plan_id`、`spec`、`checkpoints`、`steps` 和 `context.tool_calls`。工具记录按调用顺序保存请求路径、参数和实际结果，使用 `turn_id` 对应两轮输入。

也可读取 `GET /api/v1/conversations/{conversation_id}` 和 `GET /api/v1/purchase-tasks/{purchase_task_id}`。浏览器直连端口为 Agent 的 8001。再次复验时点击「新对话」，新会话会独立创建 Plan。

## 四轮商品推荐 Plan 演示

使用同一套 Mock 数据，以 `demo_001` 新开对话。按顺序发送以下四条消息。

| 轮次 | 用户输入 | Checkpoint 与 Tool 调用 |
| --- | --- | --- |
| 1 | 帮我找一台笔记本。 | v1 未通过。缺预算和主要用途，本轮只问预算。 |
| 2 | 最多 9,000 元。 | v2 未通过。追问主要用途。 |
| 3 | 写代码。 | 用途仍较宽泛时，模型根据已知条件补问一项选购取舍，例如是否经常带出门，或是否有开发负载要求。 |
| 4 | 轻薄本吧，续航高一点的。 | 记录轻薄和续航的软性偏好。当前 Checkpoint 通过后搜索并比较实际候选。 |

每轮最多追问一个问题。预算、用途和用户明确提出的限制优先检查。剪辑场景可以补问素材类型，游戏场景可以补问常玩的游戏。类似「续航至少 10 小时」「至少 2 个 USB-C 接口」的明确下限仍会按硬性条件核验。用户一次给齐条件或说「直接推荐」时，对话可以更短。右栏「执行步骤」和「Tool 调用记录」可核对追问、搜索和推荐的实际执行顺序。

## Agent 接口

`POST /api/v1/chat` 使用 OpenAI Agents SDK 调用 DeepSeek，并可通过模拟商城查询商品和库存。`message` 为当前问题。首次发送成功后返回 `conversation_id`，续聊时传回该 ID。

`/chat` 的「历史对话」可以打开并继续已保存的会话。消息保存在 `agent-service/data/conversations.sqlite3`，服务重启后继续读取同一个文件。部署时如果会替换文件系统，把 `AGENT_DATABASE_PATH` 指向持久化磁盘。

`/chat` 使用 SSE 边生成边显示。也可以直接用 `curl -N` 请求 Agent 服务的 `/api/v1/chat/stream`，请求体与 JSON 接口相同。

```bash
curl -X POST http://127.0.0.1:8001/api/v1/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"推荐一台一万元以内、适合开发和游戏的笔记本"}'
```

未配置 `DEEPSEEK_API_KEY` 时，健康检查仍然通过。提交导购问题时会收到 `503` 和配置提示。
