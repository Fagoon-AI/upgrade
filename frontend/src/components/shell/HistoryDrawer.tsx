"use client";

// The list beside a conversation: your chats on the chat pages, an agent's
// conversations on its chat pages. It replaces the lists of the old sidebar.

import React, { useState } from "react";
import { useParams, usePathname, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Loader2, MessageSquare, Plus, Trash2 } from "lucide-react";
import { useDeleteChat } from "@/app/(chat1)/hooks/useUpgradeChat";
import { DeleteModal } from "@/components/common/DeleteModal";
import { getMyAgents } from "@/lib/api/agent";
import axios from "@/lib/api/axios";
import { getUpgradeChatIds } from "@/lib/api/chat";
import { cn } from "@/lib/utils";
import { API_ENDPOINTS } from "@/utils/api/api";
import { showErrorToast } from "@/utils/toast";
import { startNewChat } from "./nav";

interface ChatSummary {
  conversation_id: string;
  title?: string;
  last_message?: string;
}

interface AgentChat {
  id: string;
  title?: string;
  created_at?: string;
  updated_at?: string;
}

interface AgentSummary {
  id?: string;
  _id?: string;
  name?: string;
  profile?: { agent_name?: string };
}

/** Which list, if any, belongs beside this page. */
export function drawerKind(pathname: string): "chat" | "agent" | null {
  if (pathname === "/chat" || pathname.startsWith("/c/")) return "chat";
  if (/^\/agents\/[^/]+\/chat/.test(pathname)) return "agent";
  return null;
}

const row = "group flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[13px] transition-colors";
const rowIdle = "text-muted-foreground hover:bg-foreground/5 hover:text-foreground";
const rowActive = "bg-glow/10 text-foreground ring-1 ring-inset ring-glow/20";

function NewButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex w-full items-center justify-center gap-2 rounded-lg border border-dashed border-hairline/20 px-3 py-2 text-[13px] font-medium text-foreground transition hover:border-glow/50 hover:bg-glow/5"
    >
      <Plus className="h-4 w-4" /> {label}
    </button>
  );
}

function ChatList({ onNavigate }: { onNavigate: () => void }) {
  const router = useRouter();
  const { historyId } = useParams();
  const { data, isLoading } = useQuery({ queryKey: ["chat-ids"], queryFn: getUpgradeChatIds });
  const { mutateAsync: deleteChat, isPending } = useDeleteChat();
  const [toDelete, setToDelete] = useState<string | null>(null);
  const chats: ChatSummary[] = data?.data?.conversations ?? [];

  return (
    <>
      <div className="p-3">
        <NewButton
          label="New chat"
          onClick={() => {
            startNewChat(router.push);
            onNavigate();
          }}
        />
      </div>
      <div className="label-tech px-4 pb-1">History</div>
      <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
        {isLoading && (
          <div className="flex items-center gap-2 px-2.5 py-2 text-xs text-muted-foreground">
            <Loader2 className="h-3 w-3 animate-spin" /> Loading…
          </div>
        )}
        {!isLoading && chats.length === 0 && <div className="px-2.5 py-2 text-xs text-muted-foreground">No conversations yet.</div>}
        {chats.map((chat) => {
          const active = historyId === chat.conversation_id;
          return (
            <div key={chat.conversation_id} className={cn(row, "pr-1", active ? rowActive : rowIdle)}>
              <button
                type="button"
                onClick={() => {
                  router.push(`/c/${chat.conversation_id}`);
                  onNavigate();
                }}
                aria-current={active ? "page" : undefined}
                className="flex min-w-0 flex-1 items-center gap-2 text-left"
              >
                <MessageSquare className="h-3.5 w-3.5 shrink-0 opacity-60" />
                <span className="truncate">{chat.last_message || chat.title || "Untitled chat"}</span>
              </button>
              <button
                type="button"
                onClick={() => setToDelete(chat.conversation_id)}
                aria-label="Delete this conversation"
                className="rounded p-1 text-muted-foreground opacity-0 transition hover:text-red-500 focus-visible:opacity-100 group-hover:opacity-100"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          );
        })}
      </div>
      <DeleteModal
        open={!!toDelete}
        onOpenChange={(open) => {
          if (!open) setToDelete(null);
        }}
        title="Delete Conversation"
        description="This conversation will be permanently removed from your history."
        confirmText="Delete"
        isLoading={isPending}
        onConfirm={async () => {
          if (!toDelete) return;
          try {
            await deleteChat(toDelete);
          } catch {
            showErrorToast("Error deleting conversation!");
          }
          setToDelete(null);
        }}
      />
    </>
  );
}

function AgentList({ onNavigate }: { onNavigate: () => void }) {
  const router = useRouter();
  const pathname = usePathname() || "";
  const params = useParams();
  const agentId = params.agentId as string | undefined;
  const chatId = params.chatId as string | undefined;

  const { data: mine } = useQuery({ queryKey: ["my_agents"], queryFn: getMyAgents });
  const agents: AgentSummary[] = mine?.data?.agents ?? [];
  const agent = agents.find((entry) => entry.id === agentId || entry._id === agentId);
  const agentName = agent?.name || agent?.profile?.agent_name || "Agent";

  const { data: history, isLoading } = useQuery({
    queryKey: ["agent-conversations", agentId],
    queryFn: async (): Promise<AgentChat[]> => {
      const response = await axios.get(`${API_ENDPOINTS.AGENT}/agent/chat/${agentId}/conversations`);
      return response.data.data.history || [];
    },
    enabled: !!agentId,
  });
  const chats = [...(history ?? [])].sort(
    (a, b) => new Date(b.updated_at || b.created_at || 0).getTime() - new Date(a.updated_at || a.created_at || 0).getTime(),
  );

  const go = (href: string) => {
    router.push(href);
    onNavigate();
  };

  return (
    <>
      <div className="space-y-2 p-3">
        <button type="button" onClick={() => go("/agents")} className={cn(row, rowIdle, "px-1.5")}>
          <ArrowLeft className="h-3.5 w-3.5" /> All agents
        </button>
        <NewButton label="New chat" onClick={() => go(`/agents/${agentId}/chat`)} />
      </div>
      <div className="flex items-center gap-2 px-4 pb-1">
        <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
        <span className="label-tech truncate">{agentName}</span>
      </div>
      <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
        {isLoading && (
          <div className="flex items-center gap-2 px-2.5 py-2 text-xs text-muted-foreground">
            <Loader2 className="h-3 w-3 animate-spin" /> Loading history…
          </div>
        )}
        {!isLoading && chats.length === 0 && <div className="px-2.5 py-2 text-xs text-muted-foreground">No conversations yet.</div>}
        {chats.map((chat) => {
          const active = chatId === chat.id || pathname.endsWith(`/chat/${chat.id}`);
          return (
            <button
              key={chat.id}
              type="button"
              onClick={() => go(`/agents/${agentId}/chat/${chat.id}`)}
              aria-current={active ? "page" : undefined}
              className={cn(row, active ? rowActive : rowIdle)}
            >
              <MessageSquare className="h-3.5 w-3.5 shrink-0 opacity-60" />
              <span className="truncate">{chat.title || "Untitled conversation"}</span>
            </button>
          );
        })}
      </div>
    </>
  );
}

export default function HistoryDrawer({ kind, onNavigate }: { kind: "chat" | "agent"; onNavigate: () => void }) {
  return (
    <div className="flex h-full w-[264px] flex-col" data-testid="history-drawer">
      {kind === "chat" ? <ChatList onNavigate={onNavigate} /> : <AgentList onNavigate={onNavigate} />}
    </div>
  );
}
