"use client";

import { ArrowRight, Bot, ChevronRight, LoaderCircle, MessageSquare, Plus, Send } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import { ChatMarkdown } from "./chat-markdown";
import { chatStepLabels, streamChat, type ChatStep } from "./chat-stream";

type ChatMessage = { role: "user" | "assistant"; content: string; steps?: ChatStep[] };

type ConversationSummary = { id: string; title: string; updated_at: string };
type ConversationDetail = ConversationSummary & { messages: ChatMessage[] };

const conversationDate = new Intl.DateTimeFormat("zh-CN", {
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});
const MESSAGE_LIMIT = 4_000;
const suggestions = [
  "帮我找一台 9000 元以内的笔记本",
  "星河 Pro 14 还有库存吗？",
  "对比星河 Pro 14 和极光 Studio 16 的价格",
];

async function fetchChatJson<T>(path: string, errorMessage: string, init?: RequestInit): Promise<T> {
  const response = await fetch("/api/agent" + path, init);
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(typeof payload.detail === "string" ? payload.detail : errorMessage);
  }
  return payload as T;
}

export function ShoppingChat() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [openingId, setOpeningId] = useState<string | null>(null);
  const [historyRevision, setHistoryRevision] = useState(0);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState("");
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState("");
  const [streamedReply, setStreamedReply] = useState("");
  const [streamedSteps, setStreamedSteps] = useState<ChatStep[]>([]);
  const [error, setError] = useState("");
  const textarea = useRef<HTMLTextAreaElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const activeStream = useRef<AbortController | null>(null);

  useEffect(() => {
    if (transcript.current) {
      transcript.current.scrollTop = transcript.current.scrollHeight;
    }
  }, [messages, pending, streamedReply, streamedSteps]);

  useEffect(() => () => activeStream.current?.abort(), []);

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

  const busy = Boolean(pending || openingId);

  async function openConversation(id: string) {
    if (busy) return;
    setOpeningId(id);
    setError("");
    try {
      const conversation = await fetchChatJson<ConversationDetail>(
        "/conversations/" + encodeURIComponent(id),
        "无法打开这条对话，请重试。",
      );
      setConversationId(conversation.id);
      setMessages(conversation.messages);
      if (conversationId !== id) setDraft("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "无法打开这条对话，请重试。");
    } finally {
      setOpeningId(null);
    }
  }

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const message = draft.trim();
    if (!message || busy || activeStream.current) return;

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
          expected_message_count: conversationId ? messages.length : undefined,
        },
        {
          onDelta: (text, replace) => setStreamedReply((previous) => replace ? text : previous + text),
          onStep: (step) => setStreamedSteps((previous) => [...previous, step]),
        },
        controller.signal,
      );

      setConversationId(payload.conversation_id);
      setHistoryRevision((revision) => revision + 1);
      setMessages((previous) => [
        ...previous,
        { role: "user", content: message },
        { role: "assistant", content: payload.output, steps: payload.steps },
      ]);
    } catch (err) {
      if (!controller.signal.aborted) {
        setError(err instanceof Error && err.name === "Error" ? err.message : "发送失败，请重试。");
        setDraft(message);
      }
    } finally {
      activeStream.current = null;
      setPending("");
      setStreamedReply("");
      setStreamedSteps([]);
    }
  }

  const visibleMessages: ChatMessage[] = pending
    ? [
        ...messages,
        { role: "user", content: pending },
        ...(streamedReply || streamedSteps.length
          ? [{ role: "assistant" as const, content: streamedReply, steps: streamedSteps }]
          : []),
      ]
    : messages;

  return (
    <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col px-4 pb-5 pt-7 sm:px-8 sm:pb-8 sm:pt-10">
      <div className="mb-4 flex items-center justify-between gap-4 sm:mb-5">
        <h1 className="text-2xl font-semibold tracking-tight sm:text-[28px]">导购对话</h1>
        <Button
          type="button"
          variant="outline"
          disabled={busy || (!conversationId && !draft && !error)}
          onClick={() => {
            setConversationId(null);
            setMessages([]);
            setDraft("");
            setError("");
            textarea.current?.focus();
          }}
        >
          <Plus aria-hidden="true" /> 新对话
        </Button>
      </div>

      <div className="grid flex-1 gap-4 md:grid-cols-[14rem_minmax(0,1fr)] md:gap-5">
        <aside className="panel min-w-0 self-start px-3 py-3" aria-labelledby="chat-history-heading">
          <h2 id="chat-history-heading" className="px-2 py-1 text-sm font-semibold">
            历史对话
          </h2>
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
            <p role="status" className="px-2 py-2 text-xs text-[var(--muted-foreground)]">
              {historyLoading ? "正在加载…" : "暂无历史对话"}
            </p>
          )}
          {conversations.length > 0 && (
            <ul className="max-h-40 space-y-1 overflow-y-auto md:max-h-[calc(100dvh-15rem)]">
              {conversations.map((conversation) => (
                <li key={conversation.id}>
                  <button
                    type="button"
                    title={conversation.title}
                    aria-current={conversationId === conversation.id ? "true" : undefined}
                    disabled={busy}
                    onClick={() => void openConversation(conversation.id)}
                    className={cn(
                      "flex w-full items-start gap-2 rounded-lg px-2 py-2 text-left hover:bg-[var(--violet-wash)]",
                      "disabled:cursor-wait",
                      conversationId === conversation.id && "bg-[var(--violet-wash)]",
                    )}
                  >
                    <MessageSquare className="mt-0.5 size-4 shrink-0 text-[var(--violet-strong)]" aria-hidden="true" />
                    <span className="min-w-0">
                      <span className="block truncate text-sm">{conversation.title}</span>
                      <time dateTime={conversation.updated_at} className="block text-xs text-[var(--muted-foreground)]">
                        {conversationDate.format(new Date(conversation.updated_at))}
                      </time>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>

        <section className="panel flex min-h-[440px] min-w-0 flex-col overflow-hidden" aria-label="购物助理对话">
          <div
            className="flex max-h-[max(23rem,calc(100dvh-18rem))] min-h-[320px] flex-1 flex-col overflow-y-auto"
            ref={transcript}
          >
            {openingId && (
              <p role="status" className="px-4 pt-4 text-xs text-[var(--muted-foreground)]">
                正在打开历史对话…
              </p>
            )}
            {visibleMessages.length === 0 && !openingId && (
              <div className="m-auto w-full max-w-xl px-5 py-8 sm:px-8">
                <span className="mb-4 grid size-11 place-items-center rounded-[13px] bg-[var(--violet-wash)] text-[var(--violet-strong)]">
                  <Bot className="size-5" aria-hidden="true" />
                </span>
                <h2 className="text-xl font-semibold tracking-tight">想买什么？</h2>
                <p className="mt-2 text-sm leading-6 text-[var(--muted-foreground)]">
                  告诉我你的预算和用途，我可以帮你挑选笔记本、比较价格和查询库存。
                </p>
                <ul className="mt-5 space-y-2">
                  {suggestions.map((suggestion) => (
                    <li key={suggestion}>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          setDraft(suggestion);
                          setError("");
                          textarea.current?.focus();
                        }}
                        className="flex w-full items-center justify-between gap-3 rounded-lg border bg-white px-3 py-2.5 text-left text-[13px] transition-colors hover:border-[var(--violet-line)] hover:bg-[var(--violet-wash)]"
                      >
                        {suggestion}
                        <ArrowRight className="size-3.5 shrink-0 text-[var(--violet-strong)]" aria-hidden="true" />
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div role="log" aria-label="消息记录" className="mx-auto w-full max-w-3xl space-y-5 px-4 sm:px-8">
              {visibleMessages.map((message, index) => (
                <div key={index} className={cn("flex first:pt-6", message.role === "user" && "justify-end")}>
                  <div className="max-w-[92%] min-w-0 last:mb-1 sm:max-w-[85%]">
                    <p className={cn("mb-1.5 text-xs text-[var(--muted-foreground)]", message.role === "user" && "text-right")}>
                      {message.role === "user" ? "你" : "购物助理"}
                    </p>
                    {message.role === "user" ? (
                      <p className="whitespace-pre-wrap break-words rounded-[13px] border border-[var(--violet-line)] bg-[var(--violet-wash)] px-4 py-3 text-sm leading-7">
                        {message.content}
                      </p>
                    ) : (
                      <div className="rounded-[13px] border bg-white px-4 py-3 text-sm leading-7">
                        {message.steps && message.steps.length > 0 && (
                          <ol
                            aria-label="导购步骤"
                            className={cn(
                              "flex flex-wrap items-center gap-x-2 gap-y-1 text-xs leading-5",
                              message.content && "mb-2.5 border-b pb-2.5",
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
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
            {pending && streamedSteps.length === 0 && (
              <p role="status" className="mx-auto w-full max-w-3xl px-4 py-4 text-xs text-[var(--muted-foreground)] sm:px-8">
                购物助理正在回复…
              </p>
            )}
            {visibleMessages.length > 0 && !pending && <div className="shrink-0 pb-5" />}
          </div>

          <form onSubmit={send} className="mt-auto border-t bg-[var(--surface)] px-4 py-3 sm:px-6">
            {error && <p role="alert" className="mb-2 text-sm text-[var(--danger)]">{error}</p>}
            <label htmlFor="chat-message" className="sr-only">给购物助理发消息</label>
            <div className="flex items-end gap-3">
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
                className="min-w-0 flex-1 resize-none rounded-lg border bg-white px-3 py-2 text-sm leading-6 placeholder:text-[var(--muted-foreground)]"
              />
              <Button type="submit" variant="accent" disabled={busy || !draft.trim()} className="h-10">
                <Send aria-hidden="true" /> 发送
              </Button>
            </div>
          </form>
        </section>
      </div>
    </main>
  );
}
