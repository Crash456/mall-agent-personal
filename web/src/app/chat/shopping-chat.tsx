"use client";

import {
  ArrowRight, ArrowUpRight, ChevronRight, History, LayoutList, LoaderCircle,
  MessageSquare, Plus, Send, ShoppingBag, Sparkles, UserRound,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { OrderPreview } from "@/lib/orders";
import { cn } from "@/lib/utils";

import { ChatMarkdown } from "./chat-markdown";
import {
  chatStepLabels,
  streamChat,
  type ChatStep,
  type MallTransport,
  type ShoppingActivity,
} from "./chat-stream";
import { OrderConfirmation } from "./order-confirmation";
import {
  getPreferredBudget,
  PurchaseSpecPanel,
  type PurchaseSpecSnapshot,
  type PurchaseTask,
  type PurchaseTaskDetail,
} from "./purchase-spec";
import { RecommendationPlanPanel, RecommendationTracePanel, type RecommendationPlan } from "./recommendation-plan";
import { ShoppingResults, type AgentHealth } from "./shopping-results";

type ChatMessage = {
  role: "user" | "assistant";
  content: string;
  steps?: ChatStep[];
  order_preview?: OrderPreview;
  shopping_activity?: ShoppingActivity[];
  purchase_spec?: PurchaseSpecSnapshot;
  turn_id?: string;
  transient?: boolean;
};

type ConversationSummary = {
  id: string;
  title: string;
  updated_at: string;
  last_message?: string;
  message_count?: number;
};
type ConversationDetail = ConversationSummary & {
  messages: ChatMessage[];
  user_id: string;
  recommendation_plans?: RecommendationPlan[];
};

const panes = [
  { key: "history", label: "对话记录", icon: History },
  { key: "messages", label: "导购对话", icon: MessageSquare },
  { key: "results", label: "采购与选品", icon: LayoutList },
] as const;

const conversationDate = new Intl.DateTimeFormat("zh-CN", {
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});
const DEMO_USER_ID = "demo_001";
const MESSAGE_LIMIT = 4_000;
const suggestions = [
  "帮我找一台 9000 元以内的笔记本",
  "星河 Pro 14 还有库存吗？",
  "对比星河 Pro 14 和极光 Studio 16 的价格",
  "想买全新手机，土豪金，存储至少 256 GB",
];

async function fetchChatJson<T>(path: string, errorMessage: string, init?: RequestInit): Promise<T> {
  const response = await fetch("/api/agent" + path, init);
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(typeof payload.detail === "string" ? payload.detail : errorMessage);
  }
  return payload as T;
}

function syncConversationUrl(conversationId: string | null) {
  const url = new URL(window.location.href);
  if (conversationId) {
    url.searchParams.set("conversation", conversationId);
  } else {
    url.searchParams.delete("conversation");
  }
  if (url.href !== window.location.href) window.history.replaceState(null, "", url);
}

export function ShoppingChat({ initialConversationId }: { initialConversationId: string | null }) {
  const [pane, setPane] = useState<(typeof panes)[number]["key"]>("messages");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [userId, setUserId] = useState(DEMO_USER_ID);
  const [agentHealth, setAgentHealth] = useState<AgentHealth | null>();
  const showLearningPanel = agentHealth?.show_learning_panel === true;
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [openingId, setOpeningId] = useState(initialConversationId);
  const [historyRevision, setHistoryRevision] = useState(0);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState("");
  const [draft, setDraft] = useState("");
  const [mallTransport, setMallTransport] = useState<MallTransport>("rest");
  const [pending, setPending] = useState("");
  const [pendingAccepted, setPendingAccepted] = useState(false);
  const [plans, setPlans] = useState<RecommendationPlan[]>([]);
  const [tasks, setTasks] = useState<PurchaseTask[]>([]);
  const [taskSelection, setTaskSelection] = useState<string | null | undefined>();
  const [taskDetail, setTaskDetail] = useState<PurchaseTaskDetail>();
  const [tasksError, setTasksError] = useState("");
  const [taskDetailError, setTaskDetailError] = useState("");
  const [streamedSteps, setStreamedSteps] = useState<ChatStep[]>([]);
  const [error, setError] = useState("");
  const textarea = useRef<HTMLTextAreaElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const activeStream = useRef<AbortController | null>(null);
  const lastAttempt = useRef<{
    id: string;
    message: string;
    taskId?: string | null;
    restoreVersion?: number;
  } | null>(null);
  const snapshot = messages.findLast((message) => message.purchase_spec)?.purchase_spec;
  const taskId = taskSelection === undefined ? snapshot?.purchase_task_id : taskSelection;
  const plan = plans.find((item) => item.spec.purchase_task_id === taskId);

  useEffect(() => {
    if (transcript.current) {
      transcript.current.scrollTop = transcript.current.scrollHeight;
    }
  }, [messages, pending, streamedSteps, pane]);

  useEffect(() => () => activeStream.current?.abort(), []);

  useEffect(() => {
    const controller = new AbortController();
    fetchChatJson<AgentHealth>("/health", "无法读取模型配置。", { signal: controller.signal })
      .then((health) => {
        if (!controller.signal.aborted) setAgentHealth(health);
      }).catch(() => {
        if (!controller.signal.aborted) setAgentHealth(null);
      });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setHistoryLoading(true);
    setHistoryError("");
    fetchChatJson<ConversationSummary[]>("/conversations", "无法加载历史对话。", {
      signal: controller.signal,
    }).then((result) => {
      if (!controller.signal.aborted) setConversations(result);
    }).catch(() => {
      if (!controller.signal.aborted) setHistoryError("无法加载历史对话。");
    }).finally(() => {
      if (!controller.signal.aborted) setHistoryLoading(false);
    });

    return () => controller.abort();
  }, [historyRevision]);

  useEffect(() => {
    if (!showLearningPanel) return;
    const controller = new AbortController();
    setTasksError("");
    fetchChatJson<PurchaseTask[]>("/purchase-tasks", "无法加载采购任务。", {
      signal: controller.signal,
    }).then((result) => {
      if (!controller.signal.aborted) setTasks(result);
    }).catch(() => {
      if (!controller.signal.aborted) setTasksError("无法加载采购任务。");
    });
    return () => controller.abort();
  }, [historyRevision, showLearningPanel]);

  useEffect(() => {
    setTaskDetailError("");
    if (!showLearningPanel || !taskId) return;
    const controller = new AbortController();
    fetchChatJson<PurchaseTaskDetail>(
      "/purchase-tasks/" + encodeURIComponent(taskId),
      "无法读取采购需求。",
      { signal: controller.signal },
    ).then((result) => {
      if (!controller.signal.aborted) setTaskDetail(result);
    }).catch(() => {
      if (!controller.signal.aborted) setTaskDetailError("无法读取采购需求。");
    });
    return () => controller.abort();
  }, [taskId, historyRevision, showLearningPanel]);

  const busy = Boolean(pending || openingId);

  useEffect(() => {
    if (!openingId) return;
    const controller = new AbortController();
    setError("");
    fetchChatJson<ConversationDetail>(
      "/conversations/" + encodeURIComponent(openingId),
      "无法打开这条对话，请重试。",
      { signal: controller.signal },
    ).then((conversation) => {
      if (controller.signal.aborted) return;
      syncConversationUrl(conversation.id);
      setConversationId(conversation.id);
      setUserId(conversation.user_id);
      setMessages(conversation.messages);
      setPlans(conversation.recommendation_plans ?? []);
      setTaskSelection(undefined);
      lastAttempt.current = null;
      if (conversationId !== openingId) setDraft("");
      setOpeningId(null);
    }).catch((err) => {
      if (!controller.signal.aborted) {
        setError(err instanceof Error ? err.message : "无法打开这条对话，请重试。");
        setOpeningId(null);
      }
    });
    return () => controller.abort();
  }, [openingId, conversationId]);

  function focusComposer() {
    setPane("messages");
    requestAnimationFrame(() => textarea.current?.focus());
  }

  function newChat() {
    syncConversationUrl(null);
    setConversationId(null);
    setUserId(DEMO_USER_ID);
    setMessages([]);
    setPlans([]);
    setTaskSelection(undefined);
    lastAttempt.current = null;
    setDraft("");
    setError("");
    focusComposer();
  }

  function usePrompt(prompt: string) {
    setDraft(prompt);
    setError("");
    focusComposer();
  }

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submitMessage(draft.trim());
  }

  async function submitMessage(message: string, restore?: { taskId: string; version: number }) {
    if (!message || busy || activeStream.current) return;

    const selection = restore?.taskId ?? taskSelection;
    const tail = messages.findLast((entry) => !entry.transient);
    const retry = lastAttempt.current;
    const sameAttempt = retry?.message === message && retry.taskId === selection && !restore;
    const resume = !restore && selection === undefined && tail?.role === "user" && tail.content === message
      ? tail.turn_id : undefined;
    const attempt = sameAttempt ? retry : {
      id: resume ?? crypto.randomUUID(),
      message,
      taskId: selection,
      restoreVersion: restore?.version,
    };
    lastAttempt.current = attempt;
    const controller = new AbortController();
    activeStream.current = controller;
    setError("");
    setPending(message);
    setDraft("");

    try {
      const payload = await streamChat(
        {
          message,
          conversation_id: conversationId,
          user_id: conversationId ? undefined : userId,
          expected_message_count: conversationId
            ? messages.filter((entry) => !entry.transient).length
            : undefined,
          mall_transport: mallTransport,
          purchase_task_id: attempt.taskId,
          restore_version: attempt.restoreVersion,
          turn_id: attempt.id,
        },
        {
          onStep: (step) => setStreamedSteps((previous) => [...previous, step]),
          onPlan: (item) => setPlans((previous) => [
            item, ...previous.filter((plan) => plan.plan_id !== item.plan_id),
          ]),
          onSpec: (saved) => {
            syncConversationUrl(saved.conversation_id);
            setConversationId(saved.conversation_id);
            setPendingAccepted(true);
            setTaskSelection(undefined);
            lastAttempt.current = { ...attempt, taskId: undefined };
            setHistoryRevision((revision) => revision + 1);
            setMessages((previous) => previous.some(({ turn_id }) => turn_id === saved.turn_id)
              ? previous
              : [...previous, {
                role: "user",
                content: message,
                turn_id: saved.turn_id,
                purchase_spec: saved.purchase_spec,
              }]);
          },
        },
        controller.signal,
      );

      lastAttempt.current = null;
      if (payload.conversation_id === null) {
        setMessages((previous) => [
          ...previous,
          { role: "user", content: message, transient: true },
          { role: "assistant", content: payload.output, transient: true },
        ]);
        return;
      }
      setConversationId(payload.conversation_id);
      setHistoryRevision((revision) => revision + 1);
      setMessages((previous) => previous.at(-1)?.turn_id === attempt.id
        ? [...previous, {
          role: "assistant",
          content: payload.output,
          steps: payload.steps,
          order_preview: payload.order_preview,
          shopping_activity: payload.shopping_activity,
        }]
        : previous);
    } catch (err) {
      if (!controller.signal.aborted) {
        setError(err instanceof Error && err.name === "Error" ? err.message : "发送失败，请重试。");
        setDraft(message);
      }
    } finally {
      activeStream.current = null;
      setPending("");
      setPendingAccepted(false);
      setStreamedSteps([]);
    }
  }

  const visibleMessages: ChatMessage[] = pending
    ? [
        ...messages,
        ...(!pendingAccepted ? [{ role: "user" as const, content: pending }] : []),
        ...(streamedSteps.length
          ? [{ role: "assistant" as const, content: "", steps: streamedSteps }]
          : []),
      ]
    : messages;
  const latestShoppingMessage = taskSelection === undefined
    ? messages.findLast((message, index) => {
      if (!message.shopping_activity?.length && !message.order_preview) return false;
      if (plan?.status === "cancelled" && message.shopping_activity?.some((item) => item.name === "search_products")) {
        return false;
      }
      const from = messages[index - 1]?.purchase_spec;
      return from?.purchase_task_id === snapshot?.purchase_task_id && from?.version === snapshot?.version;
    })
    : undefined;

  return (
    <div className="flex h-dvh min-h-0 flex-col bg-[var(--surface)]">
      <header className="flex min-h-16 shrink-0 items-center justify-between gap-3 border-b px-3.5 sm:px-6">
        <div className="flex min-w-0 items-center gap-2.5 sm:gap-3">
          <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-[var(--ink)] text-white">
            <ShoppingBag className="size-[18px]" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <h1 className="whitespace-nowrap text-sm font-semibold sm:text-base">AgentOS 导购台</h1>
            <p className="mt-0.5 hidden text-xs text-[var(--muted-foreground)] sm:block">多轮对话 · 实时业务查询</p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1.5 sm:gap-4">
          <div className="hidden sm:block"><Badge variant="warning">教学模拟商城</Badge></div>
          <Link
            href="/demo"
            className="inline-flex items-center gap-1 rounded-md px-1 py-2 text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--violet-strong)]"
          >
            <span className="sm:hidden">演示</span>
            <span className="hidden sm:inline">教学演示</span>
            <ArrowUpRight className="size-3" aria-hidden="true" />
          </Link>
          <Button type="button" size="sm" variant="outline" disabled={busy} onClick={newChat}>
            <Plus aria-hidden="true" /> 新对话
          </Button>
        </div>
      </header>

      <nav aria-label="导购台视图" className={cn(
        "grid shrink-0 gap-1 border-b px-3 py-2 lg:hidden",
        showLearningPanel ? "grid-cols-3" : "grid-cols-2",
      )}>
        {panes.filter(({ key }) => showLearningPanel || key !== "results").map(({ key, icon: Icon, label }) => (
          <Button
            key={key}
            type="button"
            size="sm"
            variant={pane === key ? "soft" : "ghost"}
            aria-pressed={pane === key}
            aria-controls={`chat-${key}`}
            onClick={() => setPane(key)}
          >
            <Icon aria-hidden="true" /> {label}
          </Button>
        ))}
      </nav>

      <main className={cn(
        "grid min-h-0 flex-1 grid-cols-1 grid-rows-[minmax(0,1fr)]",
        showLearningPanel
          ? "lg:grid-cols-[13.5rem_minmax(0,1fr)_18.75rem] xl:grid-cols-[16rem_minmax(0,1fr)_23rem] 2xl:grid-cols-[18rem_minmax(0,1fr)_27rem]"
          : "lg:grid-cols-[13.5rem_minmax(0,1fr)] xl:grid-cols-[16rem_minmax(0,1fr)] 2xl:grid-cols-[18rem_minmax(0,1fr)]",
      )}>
        <aside
          id="chat-history"
          aria-labelledby="chat-history-heading"
          className={cn(
            "min-h-0 min-w-0 flex-col bg-[var(--paper)] lg:flex lg:border-r",
            pane === "history" ? "flex" : "hidden",
          )}
        >
          <div className="shrink-0 border-b px-4 py-5 xl:px-5">
            <div className="flex items-center gap-2">
              <h2 id="chat-history-heading" className="text-sm font-semibold">对话记录</h2>
              {conversations.length > 0 && (
                <span className="rounded-full border bg-[var(--surface)] px-1.5 text-[11px] text-[var(--muted-foreground)]">
                  {conversations.length}
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-[var(--muted-foreground)]">自动保存，可随时继续</p>
            <Button type="button" variant="soft" disabled={busy} onClick={newChat} className="mt-4 w-full border border-[var(--violet-line)]">
              <Plus aria-hidden="true" /> 新建对话
            </Button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3">
            {historyError && (
              <div className="px-2 py-2 text-xs text-[var(--danger)]">
                <p role="status">{historyError}</p>
                <button
                  type="button"
                  onClick={() => setHistoryRevision((revision) => revision + 1)}
                  className="mt-1 font-medium underline underline-offset-2"
                >
                  重试
                </button>
              </div>
            )}
            {conversations.length === 0 && !historyError && (
              <p role="status" className="px-2 py-3 text-xs text-[var(--muted-foreground)]">
                {historyLoading ? "正在加载…" : "暂无历史对话"}
              </p>
            )}
            {conversations.length > 0 && (
              <ul className="space-y-1.5">
                {conversations.map((conversation) => (
                  <li key={conversation.id}>
                    <button
                      type="button"
                      title={conversation.title}
                      aria-current={conversationId === conversation.id ? "true" : undefined}
                      disabled={busy}
                      onClick={() => {
                        setPane("messages");
                        setOpeningId(conversation.id);
                      }}
                      className={cn(
                        "relative flex w-full items-start gap-2.5 overflow-hidden rounded-xl border border-transparent px-2.5 py-3 text-left hover:bg-[var(--surface)] disabled:cursor-wait",
                        conversationId === conversation.id &&
                          "border-[var(--violet-line)] bg-[var(--surface)] shadow-sm before:absolute before:inset-y-3 before:left-0 before:w-0.5 before:rounded-r before:bg-[var(--violet)]",
                      )}
                    >
                      <span className={cn(
                        "grid size-7 shrink-0 place-items-center rounded-lg bg-[var(--surface-subtle)] text-[var(--muted-foreground)]",
                        conversationId === conversation.id && "bg-[var(--violet-wash)] text-[var(--violet-strong)]",
                      )}>
                        <MessageSquare className="size-3.5" aria-hidden="true" />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[13px] font-medium">{conversation.title}</span>
                        {conversation.last_message && (
                          <span className="mt-1 line-clamp-2 break-words text-xs leading-5 text-[var(--muted-foreground)]">
                            {conversation.last_message.replace(/[*#`]/g, "")}
                          </span>
                        )}
                        <span className="mt-1.5 flex flex-wrap justify-between gap-x-2 text-[11px] text-[var(--muted-foreground)]">
                          <time dateTime={conversation.updated_at}>
                            {conversationDate.format(new Date(conversation.updated_at))}
                          </time>
                          {conversation.message_count !== undefined && <span>{conversation.message_count} 条消息</span>}
                        </span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </aside>

        <section
          id="chat-messages"
          aria-label="购物助理对话"
          className={cn("min-h-0 min-w-0 flex-col lg:flex", pane === "messages" ? "flex" : "hidden")}
        >
          <div
            className="flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain"
            ref={transcript}
          >
            {openingId && (
              <p role="status" className="px-4 pt-4 text-xs text-[var(--muted-foreground)]">
                正在打开历史对话…
              </p>
            )}
            {visibleMessages.length === 0 && !openingId && (
              <div className="m-auto w-full max-w-[42rem] px-5 py-8 sm:px-8">
                <span className="mb-4 grid size-11 place-items-center rounded-[13px] bg-[var(--violet)] text-white">
                  <Sparkles className="size-5" aria-hidden="true" />
                </span>
                <h2 className="text-2xl font-semibold tracking-tight sm:text-[28px]">想买什么？</h2>
                <p className="mt-2 text-sm leading-6 text-[var(--muted-foreground)]">
                  告诉我你的预算、用途或偏好的配置，我可以帮你挑选手机和笔记本电脑。
                </p>
                <ul className="mt-5 grid gap-2.5 sm:grid-cols-2">
                  {suggestions.map((suggestion) => (
                    <li key={suggestion}>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => usePrompt(suggestion)}
                        className="flex h-full min-h-12 w-full items-center justify-between gap-3 rounded-xl border bg-white px-3 py-2.5 text-left text-[13px] transition-colors hover:border-[var(--violet-line)] hover:bg-[var(--violet-wash)]"
                      >
                        {suggestion}
                        <ArrowRight className="size-3.5 shrink-0 text-[var(--violet-strong)]" aria-hidden="true" />
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div role="log" aria-label="消息记录" className="mx-auto w-full max-w-5xl space-y-7 px-4 empty:hidden sm:px-8">
              {visibleMessages.map((message, index) => (
                <div key={index} className={cn("flex items-start gap-3 first:pt-6 sm:gap-4", message.role === "user" && "flex-row-reverse")}>
                  <span className={cn(
                    "grid size-9 shrink-0 place-items-center rounded-xl sm:size-10",
                    message.role === "user"
                      ? "border bg-white text-[var(--muted-foreground)]"
                      : "bg-[var(--violet)] text-white",
                  )}>
                    {message.role === "user"
                      ? <UserRound className="size-4" aria-hidden="true" />
                      : <Sparkles className="size-[18px]" aria-hidden="true" />}
                  </span>
                  <div className={cn("min-w-0", message.role === "user" ? "max-w-[78%]" : "flex-1 pr-0 sm:pr-5")}>
                    <p className={message.role === "user" ? "sr-only" : "mb-1.5 text-xs font-medium text-[var(--muted-foreground)]"}>
                      {message.role === "user" ? "你" : "AgentOS 导购助理"}
                    </p>
                    {message.role === "user" ? (
                      <p className="whitespace-pre-wrap break-words rounded-2xl rounded-tr-md bg-[var(--ink)] px-4 py-2.5 text-sm leading-6 text-white">
                        {message.content}
                      </p>
                    ) : (
                      <div className="min-w-0 break-words text-sm leading-7">
                        {message.steps && message.steps.length > 0 && (
                          <ol
                            aria-label="导购步骤"
                            className={cn(
                              "flex flex-wrap items-center gap-x-2 gap-y-1 text-xs leading-5",
                              message.content && "mb-2.5",
                            )}
                          >
                            {message.steps.map((step, stepIndex, steps) => {
                              const active = Boolean(pending)
                                && index === visibleMessages.length - 1
                                && stepIndex === steps.length - 1;
                              return (
                                <li key={stepIndex} className="flex items-center gap-2">
                                  {stepIndex > 0 && (
                                    <ChevronRight className="size-3 text-[var(--faint)]" aria-hidden="true" />
                                  )}
                                  <span className={cn(
                                    "inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 font-medium",
                                    active
                                      ? "bg-[var(--violet-wash)] text-[var(--violet-strong)]"
                                      : "bg-[var(--surface-subtle)] text-[var(--muted-foreground)]",
                                  )}>
                                    {active && (
                                      <LoaderCircle className="size-3 motion-safe:animate-spin" aria-hidden="true" />
                                    )}
                                    {chatStepLabels[step]}
                                  </span>
                                </li>
                              );
                            })}
                          </ol>
                        )}
                        {message.content && <ChatMarkdown content={message.content} />}
                        {message.order_preview && conversationId && (
                          <OrderConfirmation
                            key={message.order_preview.id}
                            preview={message.order_preview}
                            conversationId={conversationId}
                          />
                        )}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
            {pending && streamedSteps.length === 0 && (
              <p role="status" className="mx-auto flex w-full max-w-5xl items-center gap-2 px-4 py-4 text-xs text-[var(--muted-foreground)] sm:px-8">
                <LoaderCircle className="size-3.5 motion-safe:animate-spin" aria-hidden="true" />
                {pendingAccepted ? "购物助理正在回复…" : "正在处理请求…"}
              </p>
            )}
            {visibleMessages.length > 0 && !pending && <div className="shrink-0 pb-5" />}
          </div>

          <form onSubmit={send} className="mx-auto mt-auto w-full max-w-5xl shrink-0 px-4 pb-3 pt-2 sm:px-8 sm:pb-4">
            {error && <p role="alert" className="mb-2 text-sm text-[var(--danger)]">{error}</p>}
            <div role="group" aria-label="商城查询方式" className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
              <span className="text-[var(--muted-foreground)]">商城查询方式</span>
              <div className="inline-flex gap-0.5 rounded-lg border bg-[var(--paper)] p-0.5">
                {(["rest", "mcp"] as const).map((mode) => (
                  <Button
                    key={mode}
                    type="button"
                    size="sm"
                    variant={mallTransport === mode ? "soft" : "ghost"}
                    aria-pressed={mallTransport === mode}
                    disabled={busy}
                    onClick={() => setMallTransport(mode)}
                    className="h-7 px-2.5 text-xs"
                  >
                    {mode === "rest" ? "REST" : "MCP"}
                  </Button>
                ))}
              </div>
              {mallTransport === "mcp" && (
                <span className="text-[var(--muted-foreground)]">本地 Demo</span>
              )}
            </div>
            <label htmlFor="chat-message" className="sr-only">给购物助理发消息</label>
            <div className="flex items-end gap-2 rounded-2xl border bg-white p-2 shadow-sm focus-within:border-[var(--violet)] sm:p-2.5">
              <textarea
                id="chat-message"
                ref={textarea}
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                    event.preventDefault();
                    event.currentTarget.form?.requestSubmit();
                  }
                }}
                readOnly={busy}
                maxLength={MESSAGE_LIMIT}
                rows={2}
                placeholder="输入预算、用途，或接着问上一款商品…"
                className="min-w-0 flex-1 resize-none rounded-lg bg-transparent px-2 py-1.5 text-base leading-6 placeholder:text-[var(--muted-foreground)] focus-visible:outline-none sm:text-sm"
              />
              <Button type="submit" variant="accent" disabled={busy || !draft.trim()} className="h-10">
                <Send aria-hidden="true" /> 发送
              </Button>
            </div>
            <p className="mt-2 text-center text-[11px] text-[var(--muted-foreground)]">模拟用户 {userId}
              {showLearningPanel && conversationId && (
                <a
                  href={`/api/agent/conversations/${encodeURIComponent(conversationId)}`}
                  className="ml-2 underline underline-offset-2"
                  target="_blank"
                  rel="noreferrer"
                >
                  查看会话执行记录
                </a>
              )}
            </p>
          </form>
        </section>
        {showLearningPanel && (
          <ShoppingResults
            activity={latestShoppingMessage?.shopping_activity}
            preview={latestShoppingMessage?.order_preview}
            agentHealth={agentHealth}
            userId={userId}
            busy={busy}
            visible={pane === "results"}
            onPrompt={usePrompt}
            preferredBudget={getPreferredBudget(snapshot)}
            recommendationTrace={plan && (
              <RecommendationTracePanel
                key={plan.plan_id}
                plan={plan}
                turnSpecs={Object.fromEntries(messages.flatMap(({ turn_id, purchase_spec }) =>
                  turn_id && purchase_spec ? [[turn_id, purchase_spec]] : []
                ))}
              />
            )}
            recommendationPlan={plan && (
              <RecommendationPlanPanel
                plan={plan}
                activeStep={streamedSteps.at(-1)}
              />
            )}
            purchaseSpec={
              <>
                <PurchaseSpecPanel
                  key={`${taskId ?? ""}:${snapshot?.version ?? ""}`}
                  snapshot={snapshot}
                  tasks={tasks}
                  task={taskDetail?.id === taskId ? taskDetail : undefined}
                  selection={taskSelection}
                  busy={busy}
                  onSelect={(id) => {
                    setTaskSelection(id);
                    lastAttempt.current = null;
                  }}
                  onRestore={(id, version) => {
                    focusComposer();
                    void submitMessage(`请恢复采购需求第 ${version} 版。`, { taskId: id, version });
                  }}
                />
                {(tasksError || taskDetailError) && (
                  <p role="status" className="text-xs text-[var(--warning)]">{tasksError || taskDetailError}</p>
                )}
              </>
            }
          />
        )}
      </main>
    </div>
  );
}
