// The places of the app, shared by the rail, the phone tab bar and the
// command palette.

import {
  AudioWaveform,
  Bot,
  Code2,
  Cpu,
  Database,
  MessagesSquare,
  type LucideIcon,
  Workflow,
} from "lucide-react";

export interface NavItem {
  label: string;
  /** Short label under the rail icon */
  short: string;
  href: string;
  icon: LucideIcon;
  /** Is `pathname` inside this place? */
  match: (pathname: string) => boolean;
  /** Words the command palette also finds it by */
  keywords: string;
}

const under = (prefix: string) => (pathname: string) => pathname === prefix || pathname.startsWith(`${prefix}/`);

export const NAV: NavItem[] = [
  { label: "Live", short: "Live", href: "/live", icon: AudioWaveform, match: under("/live"), keywords: "assistant voice talk home computer control" },
  { label: "Chat", short: "Chat", href: "/chat", icon: MessagesSquare, match: (p) => p === "/chat" || p.startsWith("/c/"), keywords: "conversation message ask" },
  { label: "Agents", short: "Agents", href: "/agents", icon: Bot, match: under("/agents"), keywords: "agent bot deploy whatsapp" },
  { label: "Workflows", short: "Flows", href: "/workflow", icon: Workflow, match: under("/workflow"), keywords: "workflow automation nodes builder" },
  { label: "Knowledge Base", short: "Knowledge", href: "/knowledge-base", icon: Database, match: under("/knowledge-base"), keywords: "documents files rag upload" },
  { label: "Vibe Coder", short: "Coder", href: "/coder", icon: Code2, match: under("/coder"), keywords: "code app build generate" },
  { label: "Manage Models", short: "Models", href: "/manage-models", icon: Cpu, match: under("/manage-models"), keywords: "model provider api key brain llm" },
];

/** Pages that stand alone: no rail, no status bar, no assistant. */
const BARE = ["/", "/login", "/signup", "/forgot", "/privacy-policy", "/terms-and-conditions", "/deploy", "/subscribe"];

export function isBarePage(pathname: string): boolean {
  return (
    BARE.includes(pathname) ||
    pathname.startsWith("/workflow/app") ||
    pathname.includes("verifyEmail") ||
    pathname.includes("resetPassword")
  );
}

/** The name of the place `pathname` is in, for the status bar. */
export function placeName(pathname: string): string {
  const item = NAV.find((entry) => entry.match(pathname));
  if (item) return item.label;
  if (pathname.startsWith("/profile")) return "Profile";
  if (pathname.startsWith("/explore")) return "Explore";
  if (pathname.startsWith("/pricing")) return "Pricing";
  return "Upgrade";
}

export function startNewChat(push: (href: string) => void): void {
  try {
    sessionStorage.removeItem("chatMessages");
    localStorage.removeItem("chat");
  } catch {
    // storage is unavailable: the chat page starts empty anyway
  }
  push("/chat");
}
