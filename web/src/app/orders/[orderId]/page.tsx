import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { Badge } from "@/components/ui/badge";

import { OrderDetails } from "./order-details";

export const metadata: Metadata = { title: "订单详情 · AgentOS" };

export default async function OrderPage({ params, searchParams }: {
  params: Promise<{ orderId: string }>;
  searchParams: Promise<{ conversation?: string | string[] }>;
}) {
  const [{ orderId }, { conversation }] = await Promise.all([params, searchParams]);
  const backHref = typeof conversation === "string" ? `/chat?conversation=${encodeURIComponent(conversation)}` : "/chat";

  return (
    <main className="mx-auto w-full max-w-xl px-4 py-7 sm:px-8 sm:py-12">
      <Link href={backHref} className="inline-flex items-center gap-2 text-sm text-[var(--muted-foreground)] hover:text-[var(--violet-strong)]">
        <ArrowLeft className="size-4" aria-hidden="true" /> 返回导购对话
      </Link>
      <header className="mb-4 mt-6 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold tracking-tight sm:text-[28px]">订单详情</h1>
        <Badge variant="warning">模拟订单</Badge>
      </header>
      <OrderDetails key={orderId} orderId={orderId} />
    </main>
  );
}
