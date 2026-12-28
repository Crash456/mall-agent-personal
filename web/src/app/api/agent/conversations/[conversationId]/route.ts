import { proxyAgent } from "@/lib/agent-proxy";

export async function GET(
  request: Request,
  { params }: { params: Promise<{ conversationId: string }> },
) {
  const { conversationId } = await params;
  return proxyAgent("/conversations/" + encodeURIComponent(conversationId), { signal: request.signal });
}
