# Mall Service

模拟商城业务服务，对外提供商品、库存、订单等确定性 Mock API，供 Agent 工具调用和前端联调使用。

## 启动

在仓库根目录安装依赖后运行：

```bash
python -m uvicorn mall_service.main:app --reload --port 8002 --app-dir mall-service
```

接口文档位于 `http://127.0.0.1:8002/docs`。

Web 通过 `/api/v1` 查询订单、确认下单和支付。本实验分支的 Agent 通过 `/mcp/` 查询商城数据。

- `GET /api/v1/health`
- `GET /api/v1/cart`（只读模拟购物车，供 Agent 推荐时参考）
- `GET /api/v1/products?max_price=9000&keyword=星河`
- `GET /api/v1/products/{sku}`
- `GET /api/v1/orders/{order_id}`
- `PUT /api/v1/orders/{order_id}`
- `POST /api/v1/orders/{order_id}/pay`

## MCP 客户端 Demo

`http://127.0.0.1:8002/mcp/` 是**仅供本地 Demo 使用**的 MCP Streamable HTTP 接口。启动 `mall-service` 后，在仓库根目录运行：

```bash
# 只读查询
python mall-service/examples/mcp_client.py

# 模拟下单、支付和库存复查
python mall-service/examples/mcp_client.py --full
```

脚本通过 MCP 列出工具，搜索 9000 元以内的模拟商品，再查询商品的可用库存。`--full` 会选择一件有货的商品，写入一笔模拟订单和支付状态，并复查订单与库存。可用 `--url` 指定其他本地地址。

| MCP 工具 | 参数 | 操作 |
| --- | --- | --- |
| `get_cart` | 无 | 查询模拟购物车 |
| `search_products` | `max_price`、`keyword`，均可省略 | 搜索模拟商品 |
| `get_product` | `sku` | 查询商品和可用库存 |
| `get_order` | `order_id` | 查询模拟订单 |
| `confirm_order` | `order_id`、`request`（`sku`、`quantity`、`unit_price`） | 确认模拟订单并占用库存 |
| `pay_order` | `order_id` | 将模拟订单标记为已支付 |

MCP 与 HTTP API 共用 SQLite 订单数据。通过任一入口下单后，两个入口都会看到扣减后的可用库存。MCP 工具执行失败时，客户端可以读取结果的 `is_error` 和 `content`。
