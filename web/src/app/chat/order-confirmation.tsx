"use client";

import { ArrowRight, CheckCircle2, LoaderCircle, ReceiptText } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useState } from "react";

import { ProductVisual } from "@/components/demo/product-visual";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { confirmOrder, formatCny, getOrder, type Order, type OrderPreview } from "@/lib/orders";

export function OrderConfirmation({ preview, conversationId }: {
  preview: OrderPreview;
  conversationId: string;
}) {
  const heading = useId();
  const [order, setOrder] = useState<Order | null>(null);
  const [checking, setChecking] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    getOrder(preview.id, controller.signal).then((saved) => {
      if (!controller.signal.aborted) setOrder(saved);
    }).catch(() => {
      // Confirmation can safely retry even if this lookup failed.
    }).finally(() => {
      if (!controller.signal.aborted) setChecking(false);
    });
    return () => controller.abort();
  }, [preview.id]);

  async function confirm() {
    setSubmitting(true);
    setError("");
    try {
      setOrder(await confirmOrder(preview));
    } catch (err) {
      setError(err instanceof Error && err.name === "Error" ? err.message : "创建订单失败，请重试。");
    } finally {
      setSubmitting(false);
    }
  }

  const item = order ?? preview;
  return (
    <section aria-labelledby={heading} className="mt-4 w-full max-w-2xl overflow-hidden rounded-2xl border border-t-[3px] border-[var(--violet-line)] border-t-[var(--violet)] bg-white text-sm leading-normal shadow-sm">
      <div className="flex items-start justify-between gap-2 px-3.5 pb-3 pt-4 sm:px-5">
        <div className="flex items-start gap-2.5">
          <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-[var(--violet-wash)] text-[var(--violet-strong)]">
            <ReceiptText className="size-[17px]" aria-hidden="true" />
          </span>
          <div>
            <h3 id={heading} className="font-semibold">{order ? "订单详情" : "购买确认"}</h3>
            <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">
              {order ? "模拟订单" : "请核对商品和金额"}
            </p>
          </div>
        </div>
        <Badge variant={order ? "success" : "warning"} className="shrink-0">{order ? "已创建" : "未创建"}</Badge>
      </div>
      <div className="px-3.5 pb-4 sm:px-5">
        <div className="flex items-center gap-3 rounded-xl border bg-[var(--paper)] p-2.5 sm:p-3">
          <ProductVisual tone="violet" compact className="shrink-0 bg-[var(--surface)]" />
          <div className="min-w-0">
            <p className="break-words font-medium">{item.name}</p>
            <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">
              {item.sku}　{formatCny(item.unit_price)} × {item.quantity} 件
            </p>
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 border-t border-dashed pt-2.5">
          <span className="text-xs text-[var(--muted-foreground)]">{order?.status === "paid" ? "已支付" : "应付金额"}</span>
          <strong className="text-lg font-semibold tabular-nums">{formatCny(item.total)}</strong>
        </div>
        {error && <p role="alert" className="mt-2 text-xs text-[var(--danger)]">{error}</p>}
        <div className="mt-2 flex flex-wrap items-center justify-end gap-x-3 gap-y-2">
          {order ? (
            <>
              <p role="status" className="mr-auto inline-flex items-center gap-1.5 text-xs font-medium text-[var(--success)]">
                <CheckCircle2 className="size-4" aria-hidden="true" />
                {order.status === "paid" ? "模拟支付成功" : "订单创建成功"}
              </p>
              <Link
                href={`/orders/${order.id}?conversation=${encodeURIComponent(conversationId)}`}
                className={buttonVariants({ variant: order.status === "paid" ? "outline" : "accent" })}
              >
                {order.status === "paid" ? "查看订单" : "去支付"} <ArrowRight aria-hidden="true" />
              </Link>
            </>
          ) : (
            <Button type="button" variant="accent" disabled={checking || submitting} onClick={() => void confirm()}>
              {submitting && <LoaderCircle className="motion-safe:animate-spin" aria-hidden="true" />}
              {submitting ? "正在创建…" : "确认下单"}
            </Button>
          )}
        </div>
      </div>
    </section>
  );
}
