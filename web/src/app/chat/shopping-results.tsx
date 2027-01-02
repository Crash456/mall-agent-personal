import { ArrowUpRight, Bot, Cpu, Database, ShoppingBag, Smartphone } from "lucide-react";
import type { ReactNode } from "react";

import { ProductVisual } from "@/components/demo/product-visual";
import { Button } from "@/components/ui/button";
import { formatCny, type OrderPreview } from "@/lib/orders";
import { cn } from "@/lib/utils";

import { chatStepLabels, type ShoppingActivity } from "./chat-stream";
import { isWithinPreferredBudget, type PreferredBudget } from "./purchase-spec";

export type AgentHealth = { model: string; configured: boolean; show_learning_panel: boolean };

function ProductCards({ products, busy, onPrompt, outsideBudget }: {
  products: ShoppingActivity["products"];
  busy: boolean;
  onPrompt: (prompt: string) => void;
  outsideBudget?: PreferredBudget;
}) {
  return (
    <ul className="space-y-3">
      {products.map((product) => (
        <li key={product.sku} className="rounded-xl border bg-[var(--surface)] shadow-sm">
          <div className="flex items-center gap-3 p-3">
            {product.category_id === "phone" ? (
              <span className="grid size-12 shrink-0 place-items-center rounded-lg bg-[var(--violet-wash)] text-[var(--violet-strong)]">
                <Smartphone className="size-7" aria-hidden="true" />
              </span>
            ) : (
              <ProductVisual tone="violet" compact className="shrink-0 bg-[var(--violet-wash)]" />
            )}
            <div className="min-w-0 flex-1">
              <p className="break-words text-sm font-semibold">{product.name}</p>
              <div className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <p className="text-sm font-semibold tabular-nums">{formatCny(product.price)}</p>
                <p className="text-[11px] text-[var(--muted-foreground)]">{product.sku}</p>
              </div>
              <p className={cn("mt-1 text-xs font-medium", product.stock > 0
                ? "text-[var(--success)]" : "text-[var(--warning)]")}>
                模拟库存 {product.stock} 件
              </p>
              {outsideBudget && (
                <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
                  {product.price > outsideBudget.max ? "高于首选预算区间" : "低于首选预算区间"}
                </p>
              )}
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-end gap-1 border-t px-2 py-2">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={busy}
              onClick={() => onPrompt(`帮我再查一下 ${product.name}（${product.sku}）的库存`)}
            >
              查库存 <ArrowUpRight aria-hidden="true" />
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={busy || product.stock === 0}
              onClick={() => onPrompt(`我想买 1 台 ${product.name}（${product.sku}）`)}
            >
              <ShoppingBag aria-hidden="true" /> 准备下单
            </Button>
          </div>
        </li>
      ))}
    </ul>
  );
}

export function ShoppingResults({
  activity, preview, busy, visible, onPrompt, purchaseSpec, recommendationTrace, recommendationPlan,
  preferredBudget, agentHealth, userId,
}: {
  activity?: ShoppingActivity[];
  preview?: OrderPreview;
  busy: boolean;
  visible: boolean;
  onPrompt: (prompt: string) => void;
  purchaseSpec: ReactNode;
  recommendationTrace?: ReactNode;
  recommendationPlan?: ReactNode;
  preferredBudget?: PreferredBudget;
  agentHealth: AgentHealth | null | undefined;
  userId: string;
}) {
  const latest = activity?.at(-1);
  const products = latest?.products ?? [];
  const budget = latest?.name === "search_products" ? preferredBudget : undefined;
  const visibleProducts = budget
    ? products.filter((product) => isWithinPreferredBudget(product.price, budget))
    : products;
  const outsideBudget = budget
    ? products.filter((product) => !isWithinPreferredBudget(product.price, budget))
    : [];

  return (
    <aside
      id="chat-results"
      aria-labelledby="chat-results-heading"
      className={cn(
        "min-h-0 min-w-0 flex-col border-[var(--line)] bg-[var(--paper)] lg:flex lg:border-l",
        visible ? "flex" : "hidden",
      )}
    >
      <div className="flex shrink-0 items-center justify-between gap-3 border-b px-5 py-5 xl:px-6">
        <div>
          <h2 id="chat-results-heading" className="text-sm font-semibold">采购需求与候选</h2>
          <p className="mt-1 text-xs text-[var(--muted-foreground)]">SPEC 先保存，再用于选品</p>
        </div>
        <span className="grid size-9 place-items-center rounded-xl border bg-[var(--surface)] text-[var(--violet-strong)]">
          <Bot className="size-4" aria-hidden="true" />
        </span>
      </div>
      <div className="min-h-0 flex-1 space-y-6 overflow-y-auto px-5 py-5 xl:px-6">
        {recommendationTrace}
        {purchaseSpec}
        {recommendationPlan}
        <section aria-labelledby="chat-products-heading">
          <div className="mb-3 flex items-start justify-between gap-2">
            <div>
              <h3 id="chat-products-heading" className="text-sm font-semibold">
                {budget ? "首选预算内的候选"
                  : latest?.name === "get_product_inventory" ? "库存查询结果"
                  : latest?.name === "search_products" ? "通过硬约束校验的候选" : "商品查询结果"}
              </h3>
              <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                {budget ? `${formatCny(budget.min)}–${formatCny(budget.max)} · 模拟价格与库存`
                  : "来自 mall-service · 模拟价格与库存"}
              </p>
            </div>
            {latest && (
              <span className="shrink-0 rounded-full bg-[var(--violet-wash)] px-2 py-1 text-xs font-medium text-[var(--violet-strong)]">
                {visibleProducts.length} 款
              </span>
            )}
          </div>
          {latest ? (
            products.length ? (
              <>
                {visibleProducts.length ? (
                  <ProductCards products={visibleProducts} busy={busy} onPrompt={onPrompt} />
                ) : (
                  <p className="rounded-xl border border-dashed px-3 py-4 text-xs leading-5 text-[var(--muted-foreground)]">
                    首选预算内没有通过硬约束校验的商品。
                  </p>
                )}
                {budget && outsideBudget.length > 0 && (
                  <details key={`${budget.min}:${budget.max}`} className="mt-3 rounded-xl border bg-[var(--surface)] p-3">
                    <summary className="cursor-pointer text-xs font-medium">
                      查看首选预算区间外的备选 · {outsideBudget.length} 款
                    </summary>
                    <div className="mt-3">
                      <ProductCards products={outsideBudget} outsideBudget={budget} busy={busy} onPrompt={onPrompt} />
                    </div>
                  </details>
                )}
              </>
            ) : (
              <p className="rounded-xl border border-dashed px-3 py-4 text-xs leading-5 text-[var(--muted-foreground)]">
                没有符合条件的商品。可以调整预算或试试其他关键词。
              </p>
            )
          ) : preview ? (
            <div className="flex items-center gap-3 rounded-xl border bg-[var(--surface)] p-3">
              <ProductVisual tone="violet" compact className="shrink-0 bg-[var(--violet-wash)]" />
              <div className="min-w-0">
                <p className="break-words text-sm font-semibold">{preview.name}</p>
                <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                  确认卡 · {preview.sku} · {formatCny(preview.unit_price)}
                </p>
              </div>
            </div>
          ) : (
            <p className="rounded-xl border border-dashed px-3 py-4 text-xs leading-5 text-[var(--muted-foreground)]">
              发起商品或库存查询后，结果会显示在这里。
            </p>
          )}
        </section>

        {Boolean(activity?.length || !recommendationPlan) && (
          <section aria-labelledby="chat-activity-heading">
            <h3 id="chat-activity-heading" className="mb-3 text-sm font-semibold">最近商品操作</h3>
            {activity?.length ? (
              <ul className="space-y-2">
                {activity.slice().reverse().map((entry, index) => (
                  <li key={index} className="flex items-start gap-2.5 rounded-xl border bg-[var(--surface)] px-3 py-2.5">
                    <Database className="mt-0.5 size-4 shrink-0 text-[var(--blue)]" aria-hidden="true" />
                    <div className="min-w-0">
                      <p className="text-xs font-medium">{chatStepLabels[entry.name]}</p>
                      <p className="mt-1 text-xs leading-5 text-[var(--muted-foreground)]">
                        {entry.name === "search_products"
                          ? `${entry.products.length} 款通过硬约束校验`
                          : entry.products[0]?.name}
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-[var(--muted-foreground)]">暂无商品操作记录</p>
            )}
          </section>
        )}
      </div>
      <footer className="shrink-0 space-y-1.5 border-t px-5 py-3 xl:px-6">
        <div aria-live="polite" className="flex items-start gap-2 rounded-xl border bg-[var(--surface)] px-3 py-2.5 text-xs leading-5">
          <Cpu className="mt-0.5 size-4 shrink-0 text-[var(--blue)]" aria-hidden="true" />
          <p className="min-w-0 flex-1 break-words font-medium">{agentHealth ? `DeepSeek / ${agentHealth.model}` : "Agent 模型"}</p>
          <p className="shrink-0 text-[var(--muted-foreground)]">
            {agentHealth ? (agentHealth.configured ? "已配置" : "未配置") : agentHealth === null ? "状态不可用" : "正在检查"}
          </p>
        </div>
        <p className="flex items-start gap-1.5 px-1 text-[11px] leading-4 text-[var(--muted-foreground)]">
          <Database className="mt-0.5 size-3 shrink-0" aria-hidden="true" />
          <span>模拟用户 {userId} · Plan、SPEC 和 Tool 记录保存在 SQLite</span>
        </p>
      </footer>
    </aside>
  );
}
