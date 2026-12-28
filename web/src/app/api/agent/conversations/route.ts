import { proxyAgent } from "@/lib/agent-proxy";

export async function GET(request: Request) {
  return proxyAgent("/conversations", { signal: request.signal });
}
