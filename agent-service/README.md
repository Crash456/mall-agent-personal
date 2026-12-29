# Agent Service

电商 Agent 本体，使用 OpenAI Agents SDK 负责对话编排和工具调用。`experiment/agent-mcp` 分支通过 MCP Streamable HTTP 查询商城数据。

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

未配置 Key 时服务仍会启动，`/api/v1/health` 会返回 `configured: false`，导购对话接口返回 `503`。

## 提示词

Agent 提示词统一放在 `prompts/` 目录。导购使用 `prompts/shopping-assistant.md`，编辑后下一次对话请求会读到新内容。

## 接口

- `GET /api/v1/health`
- `POST /api/v1/chat` 发送消息，返回 `output` 和 `conversation_id`。
- `POST /api/v1/chat/stream` 接收相同请求，以 SSE 发送 `delta`、`done` 或 `error`。
- `GET /api/v1/conversations` 按最近更新时间列出历史对话。
- `GET /api/v1/conversations/{conversation_id}` 按发送顺序返回消息。

首次发送可以通过 `history` 传入最多 20 条已有消息。传入 `conversation_id` 续聊时，Agent 从 SQLite 读取最近 20 条消息作为上下文，详情接口返回完整记录。`/chat` 续聊时还会传入当前显示的消息条数 `expected_message_count`。如果其他窗口已更新这条对话，重新打开后再发送即可。

`delta` 包含 `text` 和 `replace`。`replace` 为 `true` 时，新片段从一条新的模型回复开始，页面会替换先前的临时文本。`done` 在保存本轮问答后发送，包含与 JSON 接口相同的字段。流开始后的失败通过 `error` 发送，本轮未完成的问答不会写入 SQLite。

历史读取无需模型 Key。数据库路径由 `config.yaml` 的 `database_path` 指定，默认是 `data/conversations.sqlite3`。环境变量 `AGENT_DATABASE_PATH` 可以覆盖该路径，相对路径以 `agent-service/` 为基准。

历史由本地 Agent 服务共享。部署给多个用户前，需要为对话接入身份认证和权限校验。

## 对比 MCP 调用

本分支在每轮对话中连接 `${AGENT_MALL_SERVICE_URL}/mcp/`，默认是 `http://127.0.0.1:8002/mcp/`。运行 `make dev` 后，在 `/chat` 发送「预算 9500 元，参考我的购物车推荐一台笔记本」，再追问「它还有货吗？」。

Agent 日志会显示 `Mall MCP connected`、`tools/list` 和 `tools/call`。在 HTTP 基线分支上，同样的商城查询对应 `/api/v1/cart`、`/api/v1/products` 和商品详情的 GET 请求。

`prepare_order` 通过 MCP 核对库存和价格，再生成确认卡。页面确认订单和支付仍使用商城 REST API。
