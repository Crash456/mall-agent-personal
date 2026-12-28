import type { Metadata } from "next";
import { ShoppingChat } from "./shopping-chat";

export const metadata: Metadata = {
  title: "购物助理 · AgentOS",
  description: "通过多轮对话查询模拟商品、比较价格和确认下单。",
};

export default async function ChatPage({ searchParams }: {
  searchParams: Promise<{ conversation?: string | string[] }>;
}) {
  const { conversation } = await searchParams;
  const initialConversationId = typeof conversation === "string" ? conversation : null;
  return <ShoppingChat key={initialConversationId} initialConversationId={initialConversationId} />;
}
