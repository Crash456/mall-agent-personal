import { NextResponse } from "next/server";

import { proxyAgent } from "@/lib/agent-proxy";

export async function POST(request: Request) {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "消息格式有误，请重新发送。" }, { status: 400 });
  }

  const stream = request.headers.get("Accept") === "text/event-stream";
  return proxyAgent(stream ? "/chat/stream" : "/chat", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: stream ? "text/event-stream" : "application/json",
    },
    body: JSON.stringify(body),
    signal: request.signal,
  });
}
