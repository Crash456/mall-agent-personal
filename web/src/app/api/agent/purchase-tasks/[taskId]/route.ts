import { proxyAgent } from "@/lib/agent-proxy";

export async function GET(request: Request, { params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  return proxyAgent("/purchase-tasks/" + encodeURIComponent(taskId), { signal: request.signal });
}
