import { NextResponse } from "next/server";

export async function proxyAgent(path: string, init: RequestInit) {
  const agentUrl = process.env.AGENT_SERVICE_URL ?? "http://127.0.0.1:8001";
  const headers = { "Cache-Control": "no-store" };
  try {
    const upstream = await fetch(agentUrl.replace(/\/$/, "") + "/api/v1" + path, {
      ...init,
      cache: "no-store",
    });
    const contentType = upstream.headers.get("Content-Type");
    if (contentType?.startsWith("text/event-stream")) {
      return new Response(upstream.body, {
        status: upstream.status,
        headers: {
          "Content-Type": contentType,
          "Cache-Control": "no-store, no-transform",
          "X-Accel-Buffering": "no",
        },
      });
    }
    return NextResponse.json(await upstream.json(), { status: upstream.status, headers });
  } catch {
    return NextResponse.json({ detail: "暂时无法连接导购服务，请稍后重试。" }, { status: 503, headers });
  }
}
