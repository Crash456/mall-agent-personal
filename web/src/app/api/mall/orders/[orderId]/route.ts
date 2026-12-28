import { proxyMall } from "@/lib/mall-proxy";

type OrderParams = { params: Promise<{ orderId: string }> };

export async function GET(_request: Request, { params }: OrderParams) {
  const { orderId } = await params;
  return proxyMall(`/orders/${encodeURIComponent(orderId)}`, { method: "GET" });
}

export async function PUT(request: Request, { params }: OrderParams) {
  const { orderId } = await params;
  return proxyMall(`/orders/${encodeURIComponent(orderId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: await request.text(),
  });
}
