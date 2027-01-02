# 架构说明

## 总览

`mall-agent` 是一个本地优先的三服务项目。浏览器访问 Next.js 应用；用户与 Agent 对话时，请求进入 `agent-service`，Agent 再通过 HTTP 工具调用 `mall-service`。

```text
Browser
  │
  ├── GET /status ──────────────┐
  │                             │
  └── /demo、/chat              │
            │                   │
            ▼                   │
      web (Next.js)             │
            │                   │
            ▼                   │
     agent-service              │
     FastAPI + Agents SDK       │
            │                   │
            ├── OpenAI model    │
            │                   │
            ▼                   │
      mall-service ◀────────────┘
      FastAPI mock API
```

## 服务职责

### `web`

- 提供 `/demo` 下的三阶段教学界面。
- 提供 `/status`，由 Next.js 服务端并行探测三个服务。
- 不持有模型凭据，不直接访问商城数据文件。

### `agent-service`

- 使用 OpenAI Agents SDK 定义 Agent、指令和工具。
- `GET /api/v1/health` 返回进程、SDK、模型和 Key 配置状态。
- `POST /api/v1/chat` 执行一次 Agent Run，成功后保存本轮消息。
- `POST /api/v1/chat/stream` 通过 SSE 发送业务进度。Next.js 将事件转发给 `/chat`，完整回复通过输出审查后随 `done` 发送。
- `GET /api/v1/conversations` 和 `GET /api/v1/conversations/{conversation_id}` 查询 SQLite 中的对话。
- 导购默认直连商城 REST。聊天页可为当轮开启本地 MCP Demo，商品与库存查询经独立 MCP Server 转发。
- 没有 API Key 时进程仍可启动，便于本地骨架与网络链路自检。

### `mall-service`

- `/api/v1` 提供模拟商品、库存和订单 HTTP API，供 Agent 和 Web 使用。
- 商品目录来自内置模拟数据，订单存入 SQLite。商城 REST API 根据订单计算可用库存。

### `mall-mcp-server`

- 独立进程在 `8003/mcp/` 提供仅供本地 Demo 使用的 MCP Streamable HTTP 入口。
- 将购物车、商品、库存和订单工具调用转发到 `mall-service` 的 REST 接口，业务校验和数据持久化由商城完成。
- Python Demo 客户端和选中 MCP 的导购请求经该服务访问商城。

## 关键数据流

1. `/chat` 页面通过同源代理提交当前问题与会话 ID；`agent-service` 从 SQLite 读取最近 20 条历史，由 OpenAI Agents SDK 调用 DeepSeek。
2. Agent 根据任务选择 `search_products` 或 `get_product_inventory` 工具。
3. 工具根据 `mall_transport` 直连商城 REST 或通过独立 MCP Server 调用同一商城。
4. Agent 使用工具结果生成最终回复，服务将本轮问答写入 SQLite。
5. `/status` 独立探测三个服务，不依赖 Agent Run 是否发生。

## 配置

| 变量 | 所属服务 | 默认值 |
| --- | --- | --- |
| `WEB_PORT` | web / 本地脚本 | `3000` |
| `AGENT_PORT` | agent-service / 本地脚本 | `8001` |
| `MALL_PORT` | mall-service / 本地脚本 | `8002` |
| `AGENT_SERVICE_URL` | web | `http://127.0.0.1:8001` |
| `MALL_SERVICE_URL` | web / mall-mcp-server | `http://127.0.0.1:8002` |
| `AGENT_MALL_SERVICE_URL` | agent-service | `http://127.0.0.1:8002` |
| `AGENT_MALL_MCP_URL` | agent-service | `http://127.0.0.1:8003/mcp/` |
| `AGENT_DATABASE_PATH` | agent-service | `data/conversations.sqlite3` |
| `DEEPSEEK_API_KEY` | agent-service | 空 |

模型名称、兼容 Chat Completions 的服务地址、输出上限、工具调用轮数与超时由 `agent-service/config.yaml` 提供。

## 设计边界

- 教学 Demo 的前端静态场景与真实 Agent Runtime 是两个层次：演示数据继续明确标注为 Mock，服务状态则反映本地进程的真实结果。
- Tool 调用使用独立业务服务，避免把商城数据访问、模型编排和页面渲染揉成一个进程。
- 自检只声明被实际请求验证的结果，不根据配置文件推断服务在线。
