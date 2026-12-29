import type { OrderPreview } from "@/lib/orders";

import type { PurchaseSpecSnapshot } from "./purchase-spec";
import type { RecommendationPlan } from "./recommendation-plan";

export type MallTransport = "rest" | "mcp";

type ChatRequest = {
  message: string;
  conversation_id: string | null;
  expected_message_count?: number;
  mall_transport: MallTransport;
  turn_id: string;
  user_id?: string;
  purchase_task_id?: string | null;
  restore_version?: number;
};

export const chatStepLabels = {
  get_cart: "查看模拟购物车",
  get_user_orders: "查询模拟历史订单",
  get_browsing_history: "查询模拟浏览记录",
  search_products: "搜索商品",
  get_product_inventory: "查询库存",
  prepare_order: "核对下单信息",
  recommend: "最终推荐",
  prepare_reply: "整理回复",
} as const;

export type ChatStep = keyof typeof chatStepLabels;

export type ShoppingActivity = {
  name: "search_products" | "get_product_inventory" | "prepare_order";
  products: { sku: string; name: string; price: number; stock: number; category_id?: string }[];
};

type ChatResponse = {
  output: string;
  conversation_id: string;
  steps: ChatStep[];
  order_preview?: OrderPreview;
  shopping_activity?: ShoppingActivity[];
};

type SavedSpec = {
  conversation_id: string;
  turn_id: string;
  purchase_spec: PurchaseSpecSnapshot;
};

export async function streamChat(
  request: ChatRequest,
  callbacks: {
    onDelta: (text: string, replace: boolean) => void;
    onStep: (step: ChatStep) => void;
    onSpec: (saved: SavedSpec) => void;
    onPlan: (plan: RecommendationPlan) => void;
  },
  signal: AbortSignal,
): Promise<ChatResponse> {
  const response = await fetch("/api/agent/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(request),
    signal,
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(typeof payload?.detail === "string" ? payload.detail : "发送失败，请重试。");
  }
  if (!response.body || !response.headers.get("Content-Type")?.startsWith("text/event-stream")) {
    throw new Error("导购未返回回复流，请重试。");
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  const steps: ChatStep[] = [];
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;

      let boundary = /\r?\n\r?\n/.exec(buffer);
      while (boundary) {
        const lines = buffer.slice(0, boundary.index).split(/\r?\n/);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        boundary = /\r?\n\r?\n/.exec(buffer);

        const event = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
        const data = lines.find((line) => line.startsWith("data:"))?.slice(5);
        if (!event || !data) continue;

        const payload = JSON.parse(data);
        switch (event) {
          case "spec":
            if (typeof payload.conversation_id !== "string" || typeof payload.turn_id !== "string" || !payload.purchase_spec?.spec) {
              throw new Error("导购没有返回有效的采购需求，请重试。");
            }
            callbacks.onSpec(payload);
            break;
          case "plan":
            if (payload.plan) callbacks.onPlan(payload.plan);
            break;
          case "delta":
            if (typeof payload.text === "string") {
              callbacks.onDelta(payload.text, payload.replace === true);
            }
            break;
          case "step":
            if (
              typeof payload.name === "string" &&
              Object.hasOwn(chatStepLabels, payload.name)
            ) {
              const step = payload.name as ChatStep;
              steps.push(step);
              callbacks.onStep(step);
            }
            break;
          case "done":
            if (typeof payload.output !== "string" || typeof payload.conversation_id !== "string") {
              throw new Error("导购没有返回有效内容，请重试。");
            }
            return {
              output: payload.output,
              conversation_id: payload.conversation_id,
              order_preview: payload.order_preview,
              shopping_activity: payload.shopping_activity,
              steps,
            };
          case "error":
            throw new Error(typeof payload.detail === "string" ? payload.detail : "导购回复中断，请重试。");
        }
      }
    }
    throw new Error("导购回复连接中断，请重试。");
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
