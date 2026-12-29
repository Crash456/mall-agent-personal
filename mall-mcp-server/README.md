# Mall MCP Server

仅供本地 Demo 使用的独立 MCP Server。Demo 客户端通过 MCP Streamable HTTP 调用工具，服务再请求 `mall-service` 的 REST API。模拟商品、库存、订单与支付状态由 `mall-service` 管理。

## 启动两个服务

在仓库根目录运行 `make install` 后，分别在两个终端运行：

```bash
# 终端 1：商城 REST API
python -m uvicorn mall_service.main:app --app-dir mall-service --host 127.0.0.1 --port 8002
```

```bash
# 终端 2：MCP Server
python -m uvicorn mall_mcp_server.main:app --app-dir mall-mcp-server --host 127.0.0.1 --port 8003
```

如果商城使用其他端口，启动 MCP Server 时设置 `MALL_SERVICE_URL`，例如 `MALL_SERVICE_URL=http://127.0.0.1:18002`。如果商城已由 `make dev` 启动，从终端 2 的命令开始即可。

## 在网页里切换

运行 `make dev` 和 MCP Server 后，打开 `http://127.0.0.1:3000/chat`，在输入框上方的「商城查询方式」选择 REST 或 MCP。网页把选项随消息发给 Agent，当前轮的购物车、商品和库存查询使用选中的方式。REST 是默认选项，页面确认订单与支付使用商城 REST API。

Agent 在 MCP 模式下默认连接 `http://127.0.0.1:8003/mcp/`。可在 `agent-service/.env` 中设置 `AGENT_MALL_MCP_URL`，然后重启 Agent 服务。Agent 终端分别记录 `Mall REST GET` 或 `Mall MCP tools/call`。

## 运行 Demo 客户端

```bash
# 查询模拟购物车、商品与库存
python mall-service/examples/mcp_client.py

# 追加模拟下单、支付和库存复查
python mall-service/examples/mcp_client.py --full
```

客户端默认连接 `http://127.0.0.1:8003/mcp/`。用 `--url` 可覆盖。搜索时，MCP Server 终端会记录转发的 REST 请求，商城终端会记录收到的 `GET /api/v1/products`。通过 MCP 确认订单后，在商城 REST API 查询同一订单 ID 即可看到状态。

| MCP 工具 | 参数 | 转发到 mall-service |
| --- | --- | --- |
| `get_cart` | 无 | `GET /api/v1/cart` |
| `search_products` | `max_price`、`keyword`，均可省略 | `GET /api/v1/products` |
| `get_product` | `sku` | `GET /api/v1/products/{sku}` |
| `get_order` | `order_id` | `GET /api/v1/orders/{order_id}` |
| `confirm_order` | `order_id`、`request`（`sku`、`quantity`、`unit_price`） | `PUT /api/v1/orders/{order_id}` |
| `pay_order` | `order_id` | `POST /api/v1/orders/{order_id}/pay` |
