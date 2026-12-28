import { NextResponse } from "next/server";

export async function proxyAgent(path: string, init: RequestInit) {
  const agentUrl = process.env.AGENT_SERVICE_URL ?? "http://127.0.0.1:8001";
  const headers = { "Cache-Control": "no-store" };
  let upstream: Response;
  try {
    upstream = await fetch(agentUrl.replace(/\/$/, "") + "/api/v1" + path, {
      ...init,
      cache: "no-store",
    });
  } catch (error) {
    if (!init.signal?.aborted) {
      const cause = error instanceof Error ? error.cause : undefined;
      const code = typeof cause === "object" && cause !== null && "code" in cause ? cause.code : undefined;
      console.error("Agent service connection failed", { method: init.method ?? "GET", code });
    }
    return NextResponse.json({ detail: "暂时无法连接导购服务，请稍后重试。" }, { status: 503, headers });
  }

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

  try {
    return NextResponse.json(await upstream.json(), { status: upstream.status, headers });
  } catch {
    if (!init.signal?.aborted) {
      console.error("Agent service returned an invalid response", { upstreamStatus: upstream.status });
    }
    return NextResponse.json({ detail: "导购服务返回了异常响应，请稍后重试。" }, { status: 502, headers });
  }
}
