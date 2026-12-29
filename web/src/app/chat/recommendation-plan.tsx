import { CircleCheck, CircleDashed, CircleHelp, CircleMinus, ListChecks, LoaderCircle, Route } from "lucide-react";

import { cn } from "@/lib/utils";

import { chatStepLabels, type ChatStep } from "./chat-stream";
import { formatAttributeCondition, type PurchaseSpecSnapshot } from "./purchase-spec";

type PlanProduct = { sku: string; name: string };
type CheckEvidence = {
  evidence?: string;
  user?: { evidence?: string };
  source?: string;
  purchased_ram_gb?: number;
  value?: unknown;
};
type BudgetPreference = {
  target_price: number | null;
  preferred_range: { min: number; max: number } | null;
  max_price: number | null;
};
type FieldCheck = {
  field: string;
  state: "confirmed" | "unlimited" | "pending";
  required: boolean;
  passed: boolean;
  skipped?: boolean;
  value: string | number | boolean | (string | { scenario: string })[]
    | Parameters<typeof formatAttributeCondition>[0] | BudgetPreference | null;
  evidence: CheckEvidence | CheckEvidence[] | null;
  question: string | null;
};
type PlanCheckpoint = {
  checkpoint_id: string;
  turn_id: string;
  spec_version: number;
  passed: boolean;
  checks: FieldCheck[];
  unmet_requirements: string[];
  direct_recommendation?: { evidence: string } | null;
};
type PlanToolCall = {
  turn_id: string;
  name: "get_user_orders" | "get_browsing_history" | "search_products";
  path: string;
  arguments: Record<string, unknown>;
  result: Record<string, unknown>[];
  error?: string | null;
};

type PlanStep = {
  step_id: string;
  turn_id: string;
  target_field: string;
  status: "waiting" | "completed" | "superseded" | "skipped" | "failed";
} & (
  | { action: "get_user_orders" | "get_browsing_history"; result: { product_id: string }[] | { error: string } }
  | { action: "ask_user"; result: { question?: string; answer?: string; reason?: string } }
  | { action: "search_products"; result: { products: PlanProduct[] } }
  | { action: "recommend"; result: { sku: string | null; explanation: string } }
);

export type RecommendationPlan = {
  plan_id: string;
  status: "executing" | "waiting_for_user" | "waiting_for_tool" | "completed" | "cancelled";
  goal: { objective: string; completion_criteria: string[] };
  spec: PurchaseSpecSnapshot;
  context: {
    turn_id: string;
    orders: Record<string, unknown>[] | null;
    browsing_history: Record<string, unknown>[] | null;
    tool_calls: PlanToolCall[];
  };
  steps: PlanStep[];
  checkpoints: PlanCheckpoint[];
};

const planStatus = {
  executing: "执行中",
  waiting_for_user: "等待用户回复",
  waiting_for_tool: "等待重试查询",
  completed: "已完成",
  cancelled: "已取消",
};

const fieldLabels: Record<string, string> = {
  category: "商品类目",
  budget: "预算",
  candidate_scope: "候选范围",
  ram_size: "运行内存",
  use_cases: "使用场景",
  shopping_preference: "选购取舍",
  weight: "重量",
  quantity: "采购数量",
  product_model: "商品型号",
  condition: "商品新旧",
};

const searchTitle = "按当前 SPEC 搜索候选商品";
const recommendTitle = "比较实际候选并给出推荐";
const amount = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

const rowStatus = {
  completed: { label: "已完成", icon: CircleCheck, tone: "text-[var(--success)]" },
  waiting: { label: "待回复", icon: CircleHelp, tone: "text-[var(--warning)]" },
  superseded: { label: "已失效", icon: CircleMinus, tone: "text-[var(--muted-foreground)]" },
  skipped: { label: "已跳过", icon: CircleMinus, tone: "text-[var(--muted-foreground)]" },
  failed: { label: "查询失败", icon: CircleMinus, tone: "text-[var(--warning)]" },
  passed: { label: "通过", icon: CircleCheck, tone: "text-[var(--success)]" },
  unmet: { label: "未通过", icon: CircleDashed, tone: "text-[var(--warning)]" },
  running: { label: "执行中", icon: LoaderCircle, tone: "text-[var(--violet-strong)]" },
};

type TimelineRow = {
  id: string;
  title: string;
  summary?: string;
  explanation?: string;
  status: keyof typeof rowStatus;
};

function labelForField(plan: RecommendationPlan, field: string) {
  return fieldLabels[field] ?? plan.spec.spec.attributes?.[field]?.label ?? field;
}

function describeCheck(plan: RecommendationPlan, check: FieldCheck) {
  const { field, state, value, question, required } = check;
  const evidence = Array.isArray(check.evidence) ? undefined : check.evidence;
  const quote = evidence?.user?.evidence ?? evidence?.evidence;
  const userWords = quote ? `用户原话「${quote}」` : undefined;
  if (check.skipped) return { condition: "未指定 · 已跳过追问" };
  if (state === "unlimited") return { condition: "明确不限", basis: userWords };
  if (state === "pending") {
    return {
      condition: required ? "待确认" : "未指定 · 可选",
      basis: [question, userWords].filter(Boolean).join(" · "),
    };
  }

  if (field === "category" && typeof evidence?.value === "string") {
    return { condition: evidence.value, basis: userWords };
  }
  if (field === "budget" && typeof value === "number") {
    return { condition: `不超过 ${amount.format(value)} 元`, basis: userWords };
  }
  if (field === "budget" && value && typeof value === "object" && "preferred_range" in value) {
    const { target_price: target, preferred_range: range, max_price: cap } = value;
    const targetText = target === null ? undefined : `目标价 ${amount.format(target)} 元`;
    return {
      condition: [
        range ? `首选 ${amount.format(range.min)}–${amount.format(range.max)} 元` : targetText,
        cap !== null ? `上限 ${amount.format(cap)} 元` : undefined,
      ].filter(Boolean).join(" · "),
      basis: [range && targetText, userWords].filter(Boolean).join(" · "),
    };
  }
  if (Array.isArray(value)) {
    const items = value.map((item) => typeof item === "string" ? item : item.scenario).join("、");
    if (field === "candidate_scope") {
      return {
        condition: evidence?.source === "browsing_history" ? "仅限最近浏览" : "限定商品范围",
        basis: [`候选 ID ${items}`, userWords].filter(Boolean).join(" · "),
      };
    }
    return { condition: items, basis: userWords };
  }
  if (value && typeof value === "object" && "operator" in value) {
    return {
      condition: formatAttributeCondition(value, plan.spec.spec.attributes?.[field]?.unit),
      basis: evidence?.purchased_ram_gb !== undefined
        ? [`历史订单记录上一台内存为 ${evidence.purchased_ram_gb} GB`, userWords].filter(Boolean).join(" · ")
        : userWords,
    };
  }
  return { condition: value === null ? "已确认" : String(value), basis: userWords };
}

function CheckpointDetails({ plan, checkpoint }: {
  plan: RecommendationPlan;
  checkpoint: PlanCheckpoint;
}) {
  return (
    <div>
      <h4 className="flex items-center gap-2 text-xs font-semibold">
        <ListChecks className="size-4" aria-hidden="true" /> Checkpoint · SPEC v{checkpoint.spec_version}
      </h4>
      {checkpoint.direct_recommendation && (
        <p className="mt-1 break-words text-[11px] text-[var(--muted-foreground)]">
          直接推荐 · 「{checkpoint.direct_recommendation.evidence}」
        </p>
      )}
      <ul className="mt-2.5 space-y-2.5">
        {checkpoint.checks.map((check) => {
          const { condition, basis } = describeCheck(plan, check);
          const label = check.field === "budget" && typeof check.value === "number"
            ? "预算上限" : labelForField(plan, check.field);
          const status = check.skipped ? "skipped"
            : check.state === "pending" && !check.required ? "superseded"
            : check.passed ? "passed" : "unmet";
          const { icon: Icon, tone } = rowStatus[status];
          return (
            <li key={check.field} className="flex items-start gap-2">
              <Icon className={cn("mt-0.5 size-3.5 shrink-0", tone)} aria-hidden="true" />
              <div className="min-w-0 text-xs leading-5">
                <p className="break-words font-medium">{label} · {condition}</p>
                {basis && <p className="break-words text-[11px] text-[var(--muted-foreground)]">{basis}</p>}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function describeStep(plan: RecommendationPlan, step: PlanStep, products: PlanProduct[]): TimelineRow {
  const row = { id: step.step_id, status: step.status };
  switch (step.action) {
    case "get_user_orders":
      return {
        ...row,
        title: "查询上次购买配置",
        summary: Array.isArray(step.result) ? `取得 ${step.result.length} 条历史订单` : step.result.error,
      };
    case "get_browsing_history":
      return {
        ...row,
        title: step.target_field === "candidate_scope" ? "解析最近浏览范围" : "查询最近浏览记录",
        summary: Array.isArray(step.result) ? `取得 ${step.result.length} 条浏览记录` : step.result.error,
      };
    case "ask_user":
      return {
        ...row,
        title: `确认${labelForField(plan, step.target_field)}`,
        summary: step.result.answer ?? step.result.question ?? step.result.reason,
      };
    case "search_products": {
      const candidates = step.result.products;
      const ids = candidates.slice(0, 3).map((product) => product.sku).join("、");
      return {
        ...row,
        title: searchTitle,
        summary: candidates.length === 0
          ? "没有符合条件的候选商品"
          : `符合 SPEC 的候选 ${candidates.length} 款 · ${ids}${candidates.length > 3 ? " 等" : ""}`,
      };
    }
    case "recommend": {
      const sku = step.result.sku;
      const product = products.find((candidate) => candidate.sku === sku);
      return {
        ...row,
        title: recommendTitle,
        summary: product ? `推荐 ${product.name}（${product.sku}）` : sku ? `推荐 ${sku}` : "没有可推荐的商品",
        explanation: step.result.explanation,
      };
    }
  }
}

function timeline(plan: RecommendationPlan, currentCheckpoint: PlanCheckpoint | undefined): TimelineRow[] {
  return plan.checkpoints.flatMap((checkpoint): TimelineRow[] => {
    const steps = plan.steps.filter((step) => step.turn_id === checkpoint.turn_id);
    const search = steps.find((step) => step.action === "search_products");
    const products = search?.result.products ?? [];
    const lookups = steps.filter((step) => step.action === "get_user_orders" || step.action === "get_browsing_history");
    const remaining = steps.filter((step) => step.action !== "get_user_orders" && step.action !== "get_browsing_history");
    const rows = lookups.map((step) => describeStep(plan, step, products));
    if (checkpoint === currentCheckpoint) {
      rows.push({
        id: checkpoint.checkpoint_id,
        title: "执行 SPEC 推荐条件检查",
        summary: checkpoint.passed
          ? `SPEC v${checkpoint.spec_version} 检查通过`
          : `SPEC v${checkpoint.spec_version} 待确认${checkpoint.unmet_requirements.map((field) => labelForField(plan, field)).join("、")}`,
        status: checkpoint.passed ? "passed" : "unmet",
      });
    }
    return [...rows, ...remaining.map((step) => describeStep(plan, step, products))];
  });
}

function ContextStatus({ context }: { context: RecommendationPlan["context"] }) {
  const queries = [
    { label: "订单", name: "get_user_orders", records: context.orders },
    { label: "浏览", name: "get_browsing_history", records: context.browsing_history },
  ];
  return (
    <section aria-labelledby="recommendation-context-heading" className="border-t px-3.5 py-3">
      <h4 id="recommendation-context-heading" className="text-xs font-semibold">Context 查询状态</h4>
      <dl className="mt-2 space-y-1 text-[11px] leading-5">
        {queries.map(({ label, name, records }) => (
          <div key={label} className="flex items-baseline gap-2">
            <dt>{label}</dt>
            <dd className="text-[var(--muted-foreground)]">
              {records !== null
                ? `查询成功 · ${records.length} 条`
                : context.tool_calls.findLast((call) => call.name === name)?.error ?? "尚未查询"}
            </dd>
          </div>
        ))}
      </dl>
      {context.tool_calls.length > 0 && (
        <details className="mt-3 rounded-lg border bg-[var(--paper)] px-2.5 py-2 text-xs">
          <summary className="cursor-pointer font-medium">Tool 调用记录 · {context.tool_calls.length} 次</summary>
          <ol className="mt-2 space-y-2.5">
            {context.tool_calls.map((call, index) => (
              <li key={`${call.turn_id}:${call.name}:${index}`} className="border-t pt-2 text-[11px] leading-5">
                <p className="font-medium">
                  {chatStepLabels[call.name]} · {call.error ?? `接口返回 ${call.result.length} 条`}
                </p>
                <p className="break-all font-mono text-[var(--muted-foreground)]">{call.path}</p>
                <dl className="text-[var(--muted-foreground)]">
                  {Object.entries(call.arguments).map(([key, value]) => (
                    <div key={key} className="flex flex-wrap items-baseline gap-x-2">
                      <dt className="font-mono">{key}</dt>
                      <dd className="break-all font-mono">{JSON.stringify(value)}</dd>
                    </div>
                  ))}
                </dl>
              </li>
            ))}
          </ol>
        </details>
      )}
    </section>
  );
}

export function RecommendationPlanPanel({ plan, activeStep }: {
  plan: RecommendationPlan;
  activeStep?: ChatStep;
}) {
  const checkpoint = plan.checkpoints.at(-1);
  const rows = timeline(plan, checkpoint);
  const search = plan.steps.find((step) => step.action === "search_products" && step.turn_id === checkpoint?.turn_id);
  const checkpointStatus = checkpoint ? (checkpoint.passed ? "通过" : "未通过") : "未检查";
  const summary = [
    { label: "SPEC", value: plan.spec.version === null ? "未保存" : `v${plan.spec.version}` },
    { label: "Checkpoint", value: checkpointStatus },
    { label: "候选", value: search?.action === "search_products" ? search.result.products.length : "未搜索" },
  ];
  if (
    plan.status === "executing"
    && (activeStep === "search_products" || activeStep === "recommend")
    && !plan.steps.some((step) => step.turn_id === plan.context.turn_id && step.action === activeStep)
  ) {
    rows.push({
      id: activeStep,
      title: activeStep === "search_products" ? searchTitle : recommendTitle,
      status: "running",
    });
  }

  return (
    <section aria-labelledby="recommendation-plan-heading" className="rounded-xl border bg-[var(--surface)]">
      <header className="border-b px-3.5 py-3">
        <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
          <h3 id="recommendation-plan-heading" className="flex items-center gap-2 text-sm font-semibold">
            <Route className="size-4 text-[var(--violet-strong)]" aria-hidden="true" />
            推荐 Plan
          </h3>
          <span className={cn(
            "rounded-full px-2 py-0.5 text-xs font-medium",
            plan.status === "waiting_for_user" || plan.status === "waiting_for_tool"
              ? "bg-[var(--paper)] text-[var(--warning)]"
              : "bg-[var(--violet-wash)] text-[var(--violet-strong)]",
          )}>
            {planStatus[plan.status]}
          </span>
        </div>
        <p className="mt-1.5 break-all font-mono text-[11px] leading-4 text-[var(--muted-foreground)]">
          {plan.plan_id}
        </p>
        <p className="mt-2 text-xs leading-5 text-[var(--muted-foreground)]">{plan.goal.objective}</p>
        <details className="mt-1.5 text-[11px] leading-5 text-[var(--muted-foreground)]">
          <summary className="cursor-pointer">完成标准</summary>
          <ul className="list-disc pl-4">
            {plan.goal.completion_criteria.map((criterion) => <li key={criterion}>{criterion}</li>)}
          </ul>
        </details>
      </header>
      <dl className="grid grid-cols-3 divide-x border-b">
        {summary.map(({ label, value }) => (
          <div key={label} className="min-w-0 px-2.5 py-2.5 sm:px-3.5">
            <dt className="text-[11px] text-[var(--muted-foreground)]">{label}</dt>
            <dd className="mt-0.5 text-xs font-semibold tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      {checkpoint && (
        <div className="border-b px-3.5 py-3">
          <CheckpointDetails plan={plan} checkpoint={checkpoint} />
        </div>
      )}
      <div className="px-3.5 py-3">
        <h4 className="mb-2.5 text-xs font-semibold">执行步骤</h4>
        <ol className="space-y-2">
          {rows.map((row) => {
            const { icon: Icon, label, tone } = rowStatus[row.status];
            return (
              <li key={row.id} className="flex items-start gap-2 rounded-lg bg-[var(--paper)] px-2.5 py-2">
                <Icon className={cn("mt-0.5 size-3.5 shrink-0", tone, row.status === "running" && "motion-safe:animate-spin")} aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-start justify-between gap-x-2 gap-y-0.5">
                    <p className="text-xs font-medium leading-5">{row.title}</p>
                    <span className={cn("shrink-0 text-[11px] leading-5", tone)}>{label}</span>
                  </div>
                  {row.summary && <p className="break-words text-[11px] leading-5 text-[var(--muted-foreground)]">{row.summary}</p>}
                  {row.explanation && <p className="mt-1 break-words text-[11px] leading-5 text-[var(--muted-foreground)]">{row.explanation}</p>}
                </div>
              </li>
            );
          })}
        </ol>
      </div>
      <ContextStatus context={plan.context} />
    </section>
  );
}
