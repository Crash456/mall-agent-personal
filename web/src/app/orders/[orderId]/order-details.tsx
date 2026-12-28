"use client";

import { CheckCircle2, Laptop, LoaderCircle } from "lucide-react";
import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatCny, getOrder, payOrder, type Order } from "@/lib/orders";

export function OrderDetails({ orderId }: { orderId: string }) {
  const [order, setOrder] = useState<Order | null>(null);
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const [paying, setPaying] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    getOrder(orderId, controller.signal).then((saved) => {
      if (!controller.signal.aborted) setOrder(saved);
    }).catch((err) => {
      if (!controller.signal.aborted) {
        setError(err instanceof Error && err.name === "Error" ? err.message : "无法加载订单，请重试。");
      }
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [orderId, attempt]);

  async function pay() {
    setPaying(true);
    setError("");
    try {
      setOrder(await payOrder(orderId));
    } catch (err) {
      setError(err instanceof Error && err.name === "Error" ? err.message : "模拟支付失败，请重试。");
    } finally {
      setPaying(false);
    }
  }

  if (loading || !order) {
    return (
      <div className="panel p-5 text-sm">
        {loading ? <p role="status">正在加载订单…</p> : (
          <>
            <p role={error ? "alert" : "status"}>{error || "找不到这笔模拟订单。"}</p>
            {error && (
              <Button type="button" variant="outline" className="mt-3" onClick={() => {
                setError("");
                setLoading(true);
                setAttempt((previous) => previous + 1);
              }}>重新加载</Button>
            )}
          </>
        )}
      </div>
    );
  }

  const paid = order.status === "paid";
  return (
    <section className="panel overflow-hidden" aria-labelledby="order-status">
      <div className="px-5 py-5 sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="order-status" role="status" className="text-lg font-semibold">
            {paid ? "模拟支付成功" : "订单创建成功"}
          </h2>
          <Badge variant={paid ? "success" : "warning"}>{paid ? "已支付" : "待支付"}</Badge>
        </div>
        <p className="mt-1 break-all text-xs text-[var(--muted-foreground)]">订单号 {order.id}</p>

        <div className="mt-5 flex items-center gap-3 border-t pt-4">
          <span className="grid size-11 shrink-0 place-items-center rounded-lg bg-[var(--violet-wash)] text-[var(--violet-strong)]">
            <Laptop className="size-5" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <p className="break-words text-sm font-semibold">{order.name}</p>
            <p className="mt-1 text-xs text-[var(--muted-foreground)]">
              {order.sku}　{formatCny(order.unit_price)} × {order.quantity} 件
            </p>
          </div>
        </div>
      </div>

      <div className="border-t bg-[var(--surface-subtle)] px-5 py-4 sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-sm font-medium">
            {paid && <CheckCircle2 className="size-4 text-[var(--success)]" aria-hidden="true" />}
            {paid ? "已支付金额" : "应付金额"}
          </span>
          <strong className="text-2xl font-semibold tabular-nums">{formatCny(order.total)}</strong>
        </div>
        {!paid && (
          <>
            {error && <p role="alert" className="mt-2 text-xs text-[var(--danger)]">{error}</p>}
            <Button type="button" variant="accent" className="mt-3 w-full" disabled={paying} onClick={() => void pay()}>
              {paying && <LoaderCircle className="motion-safe:animate-spin" aria-hidden="true" />}
              {paying ? "正在支付…" : "模拟支付"}
            </Button>
            <p className="mt-2 text-center text-xs text-[var(--muted-foreground)]">教学演示，无实际扣款</p>
          </>
        )}
      </div>
    </section>
  );
}
