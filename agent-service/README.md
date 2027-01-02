# Agent Service

电商 Agent 本体，使用 OpenAI Agents SDK 负责对话编排和工具调用，并通过 HTTP 与 `mall-service` 交互。

## 启动

在仓库根目录安装依赖后运行：

```bash
cd agent-service
python -m uvicorn agent_service.main:app --reload --port 8001
```

接口文档位于 `http://127.0.0.1:8001/docs`。

## 模型配置

```bash
cp .env.example .env
```

在 `.env` 中填写 `DEEPSEEK_API_KEY`。在 `config.yaml` 的 `model` 下配置 `name`、`base_url`、`max_tokens`、`max_turns` 和 `timeout_seconds`，修改后重启 Agent 服务。

默认使用 `deepseek-flash`。`extra_body.thinking.type: disabled` 让 Chat Completions 工具调用可以沿用普通对话历史。

未配置 Key 时服务仍会启动，`/api/v1/health` 返回 `configured: false`。需要执行业务模型的导购请求返回 `503`，输入规则仍可返回固定安全回复。

## 提示词

Agent 提示词统一放在 `prompts/` 目录。导购使用 `prompts/shopping-assistant.md`，编辑后下一次对话请求会读到新内容。

输入和输出默认启用规则审核。YAML 配置、独立审查模型、规则维护和课堂验收见[导购安全防护](../docs/demo/06-导购Agent安全防护.md)。修改受保护的 Prompt 片段后重启 Agent 服务，使匹配规则同步读到新内容。

## 接口

- `GET /api/v1/health`
- `POST /api/v1/chat` 发送消息。已保存的回复返回 `output`、`conversation_id` 和 `purchase_spec`，未保存的提示只返回 `output`。
- `POST /api/v1/chat/stream` 接收相同请求，以 SSE 发送 `spec`、`plan`、`step`、`done`、`notice` 或 `error`。
- `GET /api/v1/conversations` 按最近更新时间列出历史对话。
- `GET /api/v1/conversations/{conversation_id}` 按发送顺序返回消息。

首次发送可以通过 `history` 传入最多 20 条已有消息。传入 `conversation_id` 续聊时，Agent 从 SQLite 读取最近 20 条消息作为上下文，详情接口返回完整记录。`/chat` 续聊时还会传入当前显示的消息条数 `expected_message_count`。如果其他窗口已更新这条对话，重新打开后再发送即可。

`spec`、`plan` 和 `step` 用于展示业务状态。`done` 在审查并保存完整回复后发送。输入拦截通过 `notice` 返回用户提示，该轮内容只在当前页面显示。流开始后的业务失败通过 `error` 发送，已保存的用户消息和 SPEC 仍可用于重试。

历史读取无需模型 Key。数据库路径由 `config.yaml` 的 `database_path` 指定，默认是 `data/conversations.sqlite3`。环境变量 `AGENT_DATABASE_PATH` 可以覆盖该路径，相对路径以 `agent-service/` 为基准。

历史由本地 Agent 服务共享。部署给多个用户前，需要为对话接入身份认证和权限校验。

Agent 当前可调用 `search_products` 和 `get_product_inventory` 两个商城工具。
