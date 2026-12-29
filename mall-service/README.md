# Mall Service

模拟商城业务服务，对外提供商品、库存、订单等确定性 Mock API，供 Agent 工具调用和前端联调使用。

## 启动

在仓库根目录安装依赖后运行：

```bash
python -m uvicorn mall_service.main:app --reload --port 8002 --app-dir mall-service
```

接口文档位于 `http://127.0.0.1:8002/docs`。

Web 和 `agent-service` 使用 `/api/v1` 下的 HTTP 接口。

- `GET /api/v1/health`
- `GET /api/v1/cart`（只读模拟购物车，供 Agent 推荐时参考）
- `GET /api/v1/products?max_price=9000&keyword=星河`
- `GET /api/v1/products/{sku}`
- `GET /api/v1/orders/{order_id}`
- `PUT /api/v1/orders/{order_id}`
- `POST /api/v1/orders/{order_id}/pay`

## MCP 客户端 Demo

[独立 MCP Server](../mall-mcp-server/README.md) 在 `8003` 接收 Demo 客户端的工具调用，并转发到这里的 REST API。启动两个服务后可运行 `python mall-service/examples/mcp_client.py`。
