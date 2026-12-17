"use client";

// Ctrl/Cmd+K: go to any page, run a common action, or hand the words typed
// to the assistant.

import React, { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import * as Dialog from "@radix-ui/react-dialog";
import { useQuery } from "@tanstack/react-query";
import {
  Bot,
  CornerDownLeft,
  Cpu,
  Ear,
  EarOff,
  LogOut,
  type LucideIcon,
  MessageSquare,
  MessageSquarePlus,
  Moon,
  Search,
  Smartphone,
  Sparkles,
  Sun,
  UserRound,
  Volume2,
  VolumeX,
  Workflow,
} from "lucide-react";
import { useTheme } from "next-themes";
import { useLive } from "@/components/assistant/LiveProvider";
import { getUpgradeChatIds } from "@/lib/api/chat";
import { useLogout } from "@/lib/store/user";
import { cn } from "@/lib/utils";
import { NAV, startNewChat } from "./nav";
import { useShell } from "./ShellContext";

interface Command {
  id: string;
  group: "Assistant" | "Go to" | "Actions" | "Recent chats";
  label: string;
  hint?: string;
  keywords?: string;
  icon: LucideIcon;
  run: () => void;
}

interface ChatSummary {
  conversation_id: string;
  title?: string;
  last_message?: string;
}

const GROUPS: Command["group"][] = ["Go to", "Actions", "Recent chats", "Assistant"];

/** Every word of the query must be somewhere in the command's text. */
function matches(command: Command, words: string[]): boolean {
  const text = `${command.label} ${command.keywords ?? ""} ${command.group}`.toLowerCase();
  return words.every((word) => text.includes(word));
}

export default function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const router = useRouter();
  const { replaySetup, setIntent } = useShell();
  const live = useLive();
  const logout = useLogout();
  const { resolvedTheme, setTheme } = useTheme();
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);

  const { data: chats } = useQuery({ queryKey: ["chat-ids"], queryFn: getUpgradeChatIds, enabled: open });

  useEffect(() => {
    if (open) {
      setQuery("");
      setCursor(0);
    }
  }, [open]);

  const { state, name, ask, setHandsFree, setSpeak } = live;
  const connected = state.connection === "open";

  const commands = useMemo<Command[]>(() => {
    const go = (href: string) => () => router.push(href);
    const dark = resolvedTheme !== "light";
    const computerListening = state.listening.source === "computer" && state.listening.mode !== "off";
    const list: Command[] = NAV.map((item) => ({
      id: `go:${item.href}`,
      group: "Go to",
      label: item.label,
      keywords: item.keywords,
      icon: item.icon,
      run: go(item.href),
    }));
    list.push({ id: "go:/profile", group: "Go to", label: "Profile", keywords: "account settings api key", icon: UserRound, run: go("/profile") });
    list.push(
      { id: "new-chat", group: "Actions", label: "New chat", keywords: "conversation start", icon: MessageSquarePlus, run: () => startNewChat(router.push) },
      { id: "new-agent", group: "Actions", label: "Create an agent", keywords: "new bot", icon: Bot, run: go("/agents") },
      { id: "new-workflow", group: "Actions", label: "New workflow", keywords: "create automation", icon: Workflow, run: go("/workflow/new") },
      { id: "add-model", group: "Actions", label: "Add a model", keywords: "provider api key claude openai gemini brain", icon: Cpu, run: () => { setIntent("add-model"); router.push("/manage-models"); } },
    );
    if (connected && state.speech.stt && !computerListening) {
      list.push({
        id: "hands-free",
        group: "Actions",
        label: state.handsFree ? "Turn hands-free off" : "Turn hands-free on",
        hint: state.handsFree ? undefined : `Then say “Hey ${name}”`,
        keywords: "wake word standby listen microphone",
        icon: state.handsFree ? EarOff : Ear,
        run: () => void setHandsFree(!state.handsFree),
      });
    }
    if (connected && state.speech.tts) {
      list.push({
        id: "speak",
        group: "Actions",
        label: state.speak ? "Mute voice replies" : "Unmute voice replies",
        keywords: "sound speak quiet",
        icon: state.speak ? VolumeX : Volume2,
        run: () => setSpeak(!state.speak),
      });
    }
    if (connected && state.version >= 2) {
      list.push({ id: "pair", group: "Actions", label: "Pair a phone", keywords: "iphone mobile qr device", icon: Smartphone, run: () => { setIntent("pair"); router.push("/live"); } });
    }
    list.push({
      id: "theme",
      group: "Actions",
      label: dark ? "Switch to the light theme" : "Switch to the dark theme",
      keywords: "appearance colour color mode",
      icon: dark ? Sun : Moon,
      run: () => setTheme(dark ? "light" : "dark"),
    });
    if (state.profile) {
      list.push({ id: "setup", group: "Actions", label: "Set up the assistant again", keywords: "onboarding name voice wake", icon: Sparkles, run: replaySetup });
    }
    list.push({
      id: "logout",
      group: "Actions",
      label: "Log out",
      keywords: "sign out",
      icon: LogOut,
      run: () => {
        logout.mutate();
        router.push("/login");
      },
    });
    const conversations: ChatSummary[] = chats?.data?.conversations ?? [];
    for (const chat of conversations.slice(0, 30)) {
      list.push({
        id: `chat:${chat.conversation_id}`,
        group: "Recent chats",
        label: chat.title || chat.last_message || "Untitled chat",
        icon: MessageSquare,
        run: go(`/c/${chat.conversation_id}`),
      });
    }
    return list;
  }, [chats, connected, logout, name, replaySetup, resolvedTheme, router, setHandsFree, setIntent, setSpeak, setTheme, state]);

  const trimmed = query.trim();
  const results = useMemo(() => {
    const words = trimmed.toLowerCase().split(/\s+/).filter(Boolean);
    let list = commands.filter((command) => matches(command, words));
    // Recent chats are only shown a few at a time unless searched for.
    let shown = 0;
    list = list.filter((command) => command.group !== "Recent chats" || shown++ < (words.length ? 8 : 4));
    if (trimmed && connected) {
      list.push({
        id: "ask",
        group: "Assistant",
        label: `Ask ${name}: “${trimmed}”`,
        icon: Sparkles,
        run: () => void ask(trimmed),
      });
    }
    return GROUPS.flatMap((group) => list.filter((command) => command.group === group));
  }, [ask, commands, connected, name, trimmed]);

  useEffect(() => {
    setCursor(0);
  }, [trimmed]);

  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView({ block: "nearest" });
  }, [cursor]);

  const run = (command: Command | undefined) => {
    if (!command) return;
    onOpenChange(false);
    command.run();
  };

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setCursor((value) => (results.length ? (value + 1) % results.length : 0));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setCursor((value) => (results.length ? (value - 1 + results.length) % results.length : 0));
    } else if (event.key === "Enter" && !event.nativeEvent.isComposing) {
      event.preventDefault();
      run(results[cursor]);
    }
  };

  let lastGroup = "";
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[80] bg-black/55 backdrop-blur-sm data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=closed]:animate-out data-[state=closed]:fade-out-0" />
        <Dialog.Content
          aria-describedby={undefined}
          onKeyDown={onKeyDown}
          data-testid="command-palette"
          className="glass-solid lum-edge fixed left-1/2 top-[12vh] z-[81] flex max-h-[70vh] w-[min(640px,calc(100vw-24px))] -translate-x-1/2 flex-col overflow-hidden rounded-2xl outline-none data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95 data-[state=closed]:animate-out data-[state=closed]:fade-out-0"
        >
          <Dialog.Title className="sr-only">Search, go to a page or ask the assistant</Dialog.Title>
          <div className="flex items-center gap-3 border-b border-hairline/10 px-4">
            <Search className="h-4 w-4 shrink-0 text-muted-foreground" />
            <input
              autoFocus
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={connected ? `Go to a page, run an action, or ask ${name}…` : "Go to a page or run an action…"}
              aria-label="Command"
              role="combobox"
              aria-expanded="true"
              aria-controls="command-list"
              aria-activedescendant={results[cursor] ? `command-${results[cursor].id}` : undefined}
              className="h-14 min-w-0 flex-1 border-0 bg-transparent text-[15px] text-foreground outline-none ring-0 placeholder:text-muted-foreground focus:outline-none focus:ring-0 focus-visible:outline-none focus-visible:ring-0 focus-visible:ring-offset-0"
            />
            <kbd className="rounded border border-hairline/15 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">Esc</kbd>
          </div>
          <div ref={listRef} id="command-list" role="listbox" aria-label="Commands" className="min-h-0 flex-1 overflow-y-auto p-2">
            {results.length === 0 && <div className="px-3 py-8 text-center text-sm text-muted-foreground">Nothing matches “{trimmed}”.</div>}
            {results.map((command, index) => {
              const heading = command.group !== lastGroup ? command.group : null;
              lastGroup = command.group;
              const active = index === cursor;
              return (
                <React.Fragment key={command.id}>
                  {heading && <div className="label-tech px-3 pb-1 pt-3">{heading}</div>}
                  <button
                    type="button"
                    id={`command-${command.id}`}
                    role="option"
                    aria-selected={active}
                    data-active={active}
                    tabIndex={-1}
                    onMouseMove={() => setCursor(index)}
                    onClick={() => run(command)}
                    className={cn(
                      "flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-sm transition-colors",
                      active ? "bg-glow/10 text-foreground" : "text-muted-foreground",
                    )}
                  >
                    <command.icon className={cn("h-4 w-4 shrink-0", active && "text-glow")} strokeWidth={1.75} />
                    <span className="min-w-0 flex-1 truncate">{command.label}</span>
                    {command.hint && <span className="hidden shrink-0 text-xs text-muted-foreground sm:inline">{command.hint}</span>}
                    {active && <CornerDownLeft className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />}
                  </button>
                </React.Fragment>
              );
            })}
          </div>
          <div className="flex items-center gap-4 border-t border-hairline/10 px-4 py-2 font-mono text-[10px] uppercase tracking-[0.14em] text-muted-foreground">
            <span>↑↓ move</span>
            <span>↵ run</span>
            <span className="ml-auto hidden sm:inline">Anything else you type goes to {name}</span>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
