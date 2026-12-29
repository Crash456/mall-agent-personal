import { proxyAgent } from "@/lib/agent-proxy";

export async function GET(request: Request) {
  return proxyAgent("/health", {
    signal: AbortSignal.any([request.signal, AbortSignal.timeout(2000)]),
  });
}
