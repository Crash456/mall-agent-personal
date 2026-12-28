import type { Metadata } from "next";
import Link from "next/link";
import { ArrowUpRight, ShoppingBag } from "lucide-react";

import { Badge } from "@/components/ui/badge";

import { ShoppingChat } from "./shopping-chat";

export const metadata: Metadata = {
  title: "购物助理 · AgentOS",
  description: "通过多轮对话查询模拟商品、比较价格和了解库存。",
};

export default function ChatPage() {
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="border-b bg-[var(--surface)]">
        <div className="mx-auto flex min-h-16 max-w-5xl items-center justify-between gap-4 px-4 sm:px-8">
          <div className="flex items-center gap-3">
            <span className="grid size-9 place-items-center rounded-[11px] bg-[var(--violet-wash)] text-[var(--violet-strong)]">
              <ShoppingBag className="size-[18px]" aria-hidden="true" />
            </span>
            <div>
              <p className="text-sm font-semibold">AgentOS</p>
              <p className="text-xs text-[var(--muted-foreground)]">购物助理</p>
            </div>
          </div>
          <div className="flex items-center gap-3 sm:gap-5">
            <Badge variant="warning">模拟商品</Badge>
            <Link
              href="/demo"
              className="inline-flex items-center gap-1 text-xs text-[var(--muted-foreground)] hover:text-[var(--violet-strong)]"
            >
              演示总览 <ArrowUpRight className="size-3" aria-hidden="true" />
            </Link>
          </div>
        </div>
      </header>
      <ShoppingChat />
    </div>
  );
}
