"use client";

import { ClipboardList } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";

type Fact<T> = {
  value: T;
  origin: "confirmed" | "inferred" | "derived";
  constraint: "hard" | "soft" | "unknown";
};
export type PreferredBudget = { min: number; max: number };
type Budget = {
  currency: string;
  target_price: Fact<number> | null;
  preferred_range: Fact<PreferredBudget> | null;
  min_price: Fact<number> | null;
  max_price: Fact<number> | null;
};
type AttributeValue = string | number | boolean;
type AttributeCondition = {
  operator: "eq" | "gt" | "gte" | "lt" | "lte" | "contains" | "one_of" | "exclude";
  value: AttributeValue | AttributeValue[];
};
type SpecAttribute = {
  label: string;
  unit: string | null;
  preference: Fact<AttributeCondition> | null;
};
type RequirementBasis = { kind: string; evidence: string };
type PurchaseSpec = {
  recommendation_requirements?: Record<string, RequirementBasis>;
  candidate_product_ids?: string[] | null;
  category: Fact<string> | null;
  attributes?: Record<string, SpecAttribute>;
  budget: Budget;
  use_cases: Fact<{ scenario: string; priority: "primary" | "secondary" }>[];
  brands: { only: Fact<string[]> | null; preferred: Fact<string[]> | null; excluded: Fact<string[]> | null };
  requirements: Fact<{
    attribute: string;
    operator: "eq" | "gte" | "lte" | "contains";
    value: string | number | boolean;
    unit: string | null;
  }>[];
  priorities: Fact<string>[];
  recommendation_count?: Fact<number> | null;
  recommendation_format?: Fact<"paragraphs" | "list" | "table"> | null;
  output_instructions?: Fact<string> | null;
  quantity: Fact<number> | null;
  delivery: Fact<string> | null;
  condition?: Fact<string> | null;
  warranty?: Fact<string> | null;
  urgency?: Fact<string> | null;
};
export type PurchaseSpecSnapshot = {
  purchase_task_id: string | null;
  version: number | null;
  spec: PurchaseSpec;
};

export function getPreferredBudget(snapshot: PurchaseSpecSnapshot | undefined) {
  const budget = snapshot?.spec.budget;
  return budget?.currency === "CNY" ? budget.preferred_range?.value : undefined;
}

export function isWithinPreferredBudget(price: number, budget: PreferredBudget) {
  return price >= budget.min && price <= budget.max;
}
export type PurchaseTask = { id: string; title: string; current_version: number };
export type PurchaseTaskDetail = PurchaseTask & { versions: { version: number; spec: PurchaseSpec }[] };

type SpecRow = { label: string; text: string; tag?: string };
const compare = { eq: "", gt: "大于 ", lt: "小于 ", gte: "至少 ", lte: "至多 ", contains: "包含 ", one_of: "任选 ", exclude: "排除 " };

export function formatAttributeCondition({ operator, value }: AttributeCondition, unit?: string | null) {
  const values = Array.isArray(value) ? value : [value];
  const text = values.map((item) => {
    if (typeof item === "boolean") return item ? "需要" : "不需要";
    return typeof item === "number" && unit ? `${item} ${unit}` : String(item);
  }).join("、");
  return compare[operator] + text;
}

function factRow<T>(label: string, fact: Fact<T>, text: string): SpecRow {
  const tag = fact.origin === "inferred" ? "待确认" : fact.constraint === "hard" ? "必须满足" : undefined;
  return { label, text, tag };
}

function budgetRows(budget: Budget): SpecRow[] {
  const price = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
  const suffix = budget.currency === "CNY" ? "元" : budget.currency;
  const money = (amount: number) => `${price.format(amount)} ${suffix}`;
  const { preferred_range: range, target_price: target, min_price: min, max_price: max } = budget;
  const rows: SpecRow[] = [];
  if (range) {
    rows.push({
      label: "首选预算",
      text: `${price.format(range.value.min)}–${money(range.value.max)}`,
    });
  }
  if (target) rows.push(factRow("目标价", target, money(target.value)));
  if (min) rows.push(factRow("最低预算", min, money(min.value)));
  if (max) rows.push(factRow("预算上限", max, money(max.value)));
  return rows.length ? rows : [{ label: "预算", text: "未说明" }];
}

function specRows(spec: PurchaseSpec): SpecRow[] {
  const rows: SpecRow[] = [spec.category
    ? factRow("商品品类", spec.category, spec.category.value)
    : { label: "商品品类", text: "未说明" }, ...(spec.recommendation_requirements?.budget?.kind === "unlimited"
    ? [{ label: "预算", text: "不限" }]
    : budgetRows(spec.budget))];
  if (spec.candidate_product_ids?.length) {
    rows.push({ label: "候选范围", text: spec.candidate_product_ids.join("、"), tag: "必须满足" });
  }
  if (spec.recommendation_requirements?.use_cases?.kind === "unlimited") {
    rows.push({ label: "使用场景", text: "不限" });
  } else if (spec.use_cases.length) {
    for (const item of spec.use_cases) {
      rows.push(factRow(item.value.priority === "primary" ? "主要用途" : "次要用途", item, item.value.scenario));
    }
  } else {
    rows.push({ label: "使用场景", text: "未说明" });
  }
  const brands = ["only", "preferred", "excluded"] as const;
  const brandLabels = { only: "限定品牌", preferred: "优先品牌", excluded: "排除品牌" };
  if (brands.some((key) => spec.brands[key]?.value.length)) {
    for (const key of brands) {
      const fact = spec.brands[key];
      if (fact?.value.length) rows.push(factRow(brandLabels[key], fact, fact.value.join("、")));
    }
  } else {
    const unrestricted = brands.every((key) => spec.brands[key]?.value.length === 0);
    rows.push({ label: "品牌", text: unrestricted ? "品牌不限" : "未说明" });
  }
  return rows;
}

function additionalRows(spec: PurchaseSpec): SpecRow[] {
  const rows: SpecRow[] = [];
  for (const item of spec.requirements) {
    const { attribute, operator, value, unit } = item.value;
    const display = typeof value === "boolean" ? (value ? "需要" : "不需要") : String(value);
    const label = attribute === "product_model" ? "商品型号" : attribute === "product_tag" ? "商品标签" : attribute;
    rows.push(factRow(label, item, compare[operator] + display + (unit ? " " + unit : "")));
  }
  if (spec.priorities.length) {
    rows.push({ label: "取舍顺序", text: spec.priorities.map((item) => item.value).join(" → ") });
  }
  if (spec.quantity) rows.push(factRow("采购数量", spec.quantity, `${spec.quantity.value} 件`));
  if (spec.recommendation_count) rows.push(factRow("推荐数量", spec.recommendation_count, `${spec.recommendation_count.value} 款`));
  if (spec.recommendation_format) {
    const formats = { paragraphs: "分段", list: "列表", table: "表格" };
    rows.push(factRow("回答格式", spec.recommendation_format, formats[spec.recommendation_format.value]));
  }
  if (spec.output_instructions) rows.push(factRow("输出要求", spec.output_instructions, spec.output_instructions.value));
  if (spec.condition) rows.push(factRow("商品新旧", spec.condition, spec.condition.value));
  if (spec.warranty) rows.push(factRow("保修要求", spec.warranty, spec.warranty.value));
  if (spec.urgency) rows.push(factRow("采购时间", spec.urgency, spec.urgency.value));
  if (spec.delivery) rows.push(factRow("到货要求", spec.delivery, spec.delivery.value));
  return rows;
}

function SpecRows({ rows }: { rows: SpecRow[] }) {
  return (
    <dl className="divide-y">
      {rows.map(({ label, text, tag }, index) => (
        <div key={index} className="grid grid-cols-[4.25rem_minmax(0,1fr)] gap-2 py-2 text-xs leading-5">
          <dt className="text-[var(--muted-foreground)]">{label}</dt>
          <dd className="min-w-0 break-words font-medium">
            {text}
            {tag && (
              <span className="ml-1.5 inline-block whitespace-nowrap text-[10px] font-normal text-[var(--muted-foreground)]">
                {tag}
              </span>
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function CategoryAttributes({ attributes, requirements }: {
  attributes: Record<string, SpecAttribute>;
  requirements?: Record<string, RequirementBasis>;
}) {
  const rows: SpecRow[] = [];
  const missing: string[] = [];
  for (const [key, { label, unit, preference }] of Object.entries(attributes)) {
    if (requirements?.[key]?.kind === "unlimited") {
      rows.push({ label, text: "不限" });
      continue;
    }
    if (requirements?.[key]?.kind === "unclear") {
      rows.push({ label, text: "待确认" });
      continue;
    }
    if (!preference) {
      missing.push(label);
      continue;
    }
    rows.push(factRow(label, preference, formatAttributeCondition(preference.value, unit)));
  }

  return (
    <section aria-labelledby="spec-attributes-heading" className="rounded-lg border bg-[var(--paper)] px-3 py-2.5">
      <h4 id="spec-attributes-heading" className="text-xs font-semibold">商品属性</h4>
      {rows.length > 0 && <SpecRows rows={rows} />}
      {missing.length > 0 && (
        <p className="mt-1.5 text-[11px] leading-5 text-[var(--muted-foreground)]">
          可补充：{missing.join("、")}
        </p>
      )}
    </section>
  );
}

export function PurchaseSpecPanel({ snapshot, tasks, task, selection, busy, onSelect, onRestore }: {
  snapshot?: PurchaseSpecSnapshot;
  tasks: PurchaseTask[];
  task?: PurchaseTaskDetail;
  selection: string | null | undefined;
  busy: boolean;
  onSelect: (taskId: string | null | undefined) => void;
  onRestore: (taskId: string, version: number) => void;
}) {
  const [viewVersion, setViewVersion] = useState<number | null>(null);
  const latest = task?.versions[0];
  const viewed = task?.versions.find(({ version }) => version === viewVersion);
  const displayed = viewed ?? (selection ? latest : snapshot?.version ? snapshot : undefined);
  const extraRows = displayed ? additionalRows(displayed.spec) : [];
  const selectedTask = tasks.find(({ id }) => id === (selection ?? snapshot?.purchase_task_id));
  const selectValue = selection === undefined ? "current" : selection ?? "new";

  return (
    <section aria-labelledby="purchase-spec-heading" className="rounded-xl border bg-[var(--surface)]">
      <div className="flex items-center justify-between gap-3 border-b px-3.5 py-3">
        <h3 id="purchase-spec-heading" className="flex items-center gap-2 text-sm font-semibold">
          <ClipboardList className="size-4 text-[var(--violet-strong)]" aria-hidden="true" />
          采购需求 <span className="text-xs font-medium text-[var(--muted-foreground)]">SPEC</span>
        </h3>
        {displayed && (
          <span className="rounded-full bg-[var(--violet-wash)] px-2 py-0.5 text-xs font-medium text-[var(--violet-strong)]">
            第 {displayed.version} 版
          </span>
        )}
      </div>
      <div className="space-y-3 px-3.5 py-3">
        <label className="block min-w-0 text-xs font-medium">
          采购任务
          <select
            aria-label="采购任务"
            className="mt-1.5 w-full truncate rounded-lg border bg-[var(--paper)] px-2 py-2 text-xs"
            value={selectValue}
            disabled={busy}
            onChange={(event) => {
              setViewVersion(null);
              const { value } = event.target;
              onSelect(value === "current" ? undefined : value === "new" ? null : value);
            }}
          >
            <option value="current">{snapshot?.purchase_task_id ? "继续本次采购" : "随对话建立采购任务"}</option>
            <option value="new">另开采购任务</option>
            {tasks.map((item) => (
              <option key={item.id} value={item.id}>{item.title} · 第 {item.current_version} 版</option>
            ))}
          </select>
        </label>
        {viewed && task && (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[var(--muted-foreground)]">
            <button type="button" className="underline" onClick={() => setViewVersion(null)}>返回对话快照</button>
            {viewed.version !== task.current_version && (
              <Button size="sm" variant="outline" disabled={busy} onClick={() => onRestore(task.id, viewed.version)}>
                恢复此版本
              </Button>
            )}
          </div>
        )}
        {!viewed && selection === undefined && displayed && selectedTask && (
          selectedTask.current_version > (displayed.version ?? 0) && (
            <p className="text-xs leading-5 text-[var(--muted-foreground)]">
              其他对话已更新到第 {selectedTask.current_version} 版。下次发消息会读取最新版。
            </p>
          )
        )}
        {displayed ? (
          <div className="space-y-2" aria-live="polite">
            <SpecRows rows={specRows(displayed.spec)} />
            {displayed.spec.attributes && Object.keys(displayed.spec.attributes).length > 0 && (
              <CategoryAttributes attributes={displayed.spec.attributes} requirements={displayed.spec.recommendation_requirements} />
            )}
            {extraRows.length > 0 && <SpecRows rows={extraRows} />}
          </div>
        ) : (
          <p className="text-xs leading-5 text-[var(--muted-foreground)]">
            {selection ? "正在读取采购需求…" : "说说想买什么、预算和用途，已保存的需求会显示在这里。"}
          </p>
        )}
        {task && task.versions.length > 1 && (
          <label className="block text-xs text-[var(--muted-foreground)]">
            查看历史版本
            <select
              aria-label="查看历史版本"
              className="mt-1 w-full rounded-lg border bg-[var(--paper)] px-2 py-1.5"
              value={viewVersion ?? ""}
              onChange={(event) => setViewVersion(event.target.value ? Number(event.target.value) : null)}
            >
              <option value="">选择版本</option>
              {task.versions.map(({ version }) => <option key={version} value={version}>第 {version} 版</option>)}
            </select>
          </label>
        )}
      </div>
    </section>
  );
}
