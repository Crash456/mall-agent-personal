import { proxyAgent } from "@/lib/agent-proxy";

export async function GET(request: Request) {
  return proxyAgent("/purchase-tasks", { signal: request.signal });
}
