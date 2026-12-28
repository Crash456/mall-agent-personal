import { proxyMall } from "@/lib/mall-proxy";

export async function POST(
  _request: Request,
  { params }: { params: Promise<{ orderId: string }> },
) {
  const { orderId } = await params;
  return proxyMall(`/orders/${encodeURIComponent(orderId)}/pay`, { method: "POST" });
}
