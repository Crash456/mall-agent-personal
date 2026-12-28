import { NextResponse } from "next/server";

export async function proxyMall(path: string, init: RequestInit) {
  const mallUrl = process.env.MALL_SERVICE_URL ?? "http://127.0.0.1:8002";
  const headers = { "Cache-Control": "no-store" };
  try {
    const response = await fetch(`${mallUrl.replace(/\/$/, "")}/api/v1${path}`, {
      ...init,
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    return NextResponse.json(await response.json(), { status: response.status, headers });
  } catch {
    return NextResponse.json({ detail: "商城暂时无法连接，请重试。" }, { status: 503, headers });
  }
}
