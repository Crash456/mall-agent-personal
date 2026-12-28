export type OrderPreview = {
  id: string;
  sku: string;
  name: string;
  quantity: number;
  unit_price: number;
  total: number;
};

export type Order = OrderPreview & { status: "pending_payment" | "paid" };

const cny = new Intl.NumberFormat("zh-CN", { style: "currency", currency: "CNY" });

export function formatCny(amount: number) {
  return cny.format(amount);
}

async function orderFrom(response: Response, error: string): Promise<Order> {
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload) {
    throw new Error(typeof payload?.detail === "string" ? payload.detail : error);
  }
  return payload;
}

export async function getOrder(id: string, signal?: AbortSignal): Promise<Order | null> {
  const response = await fetch(`/api/mall/orders/${encodeURIComponent(id)}`, { signal });
  return response.status === 404 ? null : orderFrom(response, "无法加载订单，请重试。");
}

export async function confirmOrder({ id, sku, quantity, unit_price }: OrderPreview): Promise<Order> {
  const response = await fetch(`/api/mall/orders/${encodeURIComponent(id)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sku, quantity, unit_price }),
  });
  return orderFrom(response, "创建订单失败，请重试。");
}

export async function payOrder(id: string): Promise<Order> {
  const response = await fetch(`/api/mall/orders/${encodeURIComponent(id)}/pay`, { method: "POST" });
  return orderFrom(response, "模拟支付失败，请重试。");
}
