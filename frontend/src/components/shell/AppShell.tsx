"use client";

// The frame around every signed-in page: the rail (a tab bar on phones), the
// status bar, the command palette, and the assistant with its one Live
// session. Bare pages (login, the policies, a published workflow app) get
// only the backdrop.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import AssistantDock from "@/components/assistant/AssistantDock";
import { LiveProvider, useLive } from "@/components/assistant/LiveProvider";
import { PoweredBy } from "@/components/common/PoweredBy";
import Onboarding from "@/components/onboarding/Onboarding";
import ThemeToggle from "@/components/ThemeToggle";
import { useMe } from "@/lib/store/user";
import { cn } from "@/lib/utils";
import CommandPalette from "./CommandPalette";
import HistoryDrawer, { drawerKind } from "./HistoryDrawer";
import MobileNav from "./MobileNav";
import NavRail from "./NavRail";
import { isBarePage } from "./nav";
import { type Intent, ShellContext } from "./ShellContext";
import StatusBar from "./StatusBar";

const DRAWER_KEY = "upgrade.shell.drawer";

/** A short fade and rise each time the page changes, without remounting it. */
function usePageEnter(ref: React.RefObject<HTMLElement | null>, pathname: string) {
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    const element = ref.current;
    if (!element?.animate || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    element.animate(
      [
        { opacity: 0, transform: "translateY(6px)" },
        { opacity: 1, transform: "none" },
      ],
      { duration: 240, easing: "cubic-bezier(0.2, 0.8, 0.2, 1)" },
    );
  }, [pathname, ref]);
}

function Frame({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() || "/";
  const { state, saveProfile } = useLive();
  const [command, setCommand] = useState(false);
  const [intent, setIntent] = useState<Intent>(null);
  const [replay, setReplay] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [wide, setWide] = useState(true);
  const mainRef = useRef<HTMLElement>(null);
  usePageEnter(mainRef, pathname);

  const kind = drawerKind(pathname);
  const onLive = pathname === "/live";

  // The history drawer is part of the page on wide screens and slides over it on narrow ones.
  useEffect(() => {
    const query = window.matchMedia("(min-width: 1024px)");
    const apply = () => {
      setWide(query.matches);
      let saved: string | null = null;
      try {
        saved = localStorage.getItem(DRAWER_KEY);
      } catch {
        // private mode
      }
      setDrawerOpen(query.matches ? saved !== "0" : false);
    };
    apply();
    query.addEventListener("change", apply);
    return () => query.removeEventListener("change", apply);
  }, []);

  const toggleDrawer = useCallback(() => {
    setDrawerOpen((open) => {
      try {
        if (window.matchMedia("(min-width: 1024px)").matches) localStorage.setItem(DRAWER_KEY, open ? "0" : "1");
      } catch {
        // private mode
      }
      return !open;
    });
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCommand((open) => !open);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const shell = useMemo(
    () => ({ openCommand: () => setCommand(true), replaySetup: () => setReplay(true), intent, setIntent }),
    [intent],
  );

  // First run: the assistant introduces itself before anything else. Once it
  // has started, the setup stays until it is finished or skipped, also when
  // the connection blinks or the profile cannot be saved.
  const [firstRun, setFirstRun] = useState(false);
  const settled = useRef(false);
  useEffect(() => {
    if (!settled.current && state.connection === "open" && state.profile !== null && !state.profile.onboarded) setFirstRun(true);
  }, [state.connection, state.profile]);
  const onboarding = firstRun || replay;

  return (
    <ShellContext.Provider value={shell}>
      <div className="relative z-10 flex h-[calc(100dvh-var(--tab-h))] w-full overflow-hidden">
        <NavRail onReplaySetup={state.profile ? shell.replaySetup : undefined} />
        {kind && wide && drawerOpen && (
          <aside aria-label="History" className="relative z-20 hidden shrink-0 border-r border-hairline/10 bg-surface/30 backdrop-blur-xl lg:block">
            <HistoryDrawer kind={kind} onNavigate={() => undefined} />
          </aside>
        )}
        <div className="flex min-w-0 flex-1 flex-col">
          <StatusBar onCommand={shell.openCommand} drawer={kind ? { open: drawerOpen, toggle: toggleDrawer } : undefined} />
          <main
            ref={mainRef}
            id="main"
            className="slim-scrollbar relative min-h-0 flex-1 overflow-y-auto [--app-h:calc(100dvh-var(--bar-h)-var(--tab-h))]"
          >
            {children}
          </main>
        </div>
      </div>

      {kind && !wide && drawerOpen && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <button type="button" aria-label="Close history" className="absolute inset-0 bg-black/55 backdrop-blur-sm" onClick={() => setDrawerOpen(false)} />
          <aside aria-label="History" className="glass-solid absolute inset-y-0 left-0 animate-rise-in rounded-r-2xl">
            <HistoryDrawer kind={kind} onNavigate={() => setDrawerOpen(false)} />
          </aside>
        </div>
      )}

      <MobileNav showOrb={!onLive && !onboarding} />
      <AssistantDock hidden={onLive || onboarding} />
      <CommandPalette open={command} onOpenChange={setCommand} />
      {onboarding && (
        <Onboarding
          replay={replay && !firstRun}
          onDone={async (patch) => {
            settled.current = true;
            setFirstRun(false);
            setReplay(false);
            await saveProfile({ ...patch, onboarded: true });
          }}
        />
      )}
    </ShellContext.Provider>
  );
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() || "/";
  const bare = isBarePage(pathname);
  // Asking who is signed in also sends a signed-out visitor to the login page.
  const { data: user } = useMe();

  return (
    <>
      <div aria-hidden className="deep-field" />
      {bare ? (
        <div className={cn("relative z-10 min-h-[100dvh]")}>
          <ThemeToggle />
          {children}
          <PoweredBy className="fixed bottom-4 right-4 z-20" />
        </div>
      ) : (
        <LiveProvider enabled={!!user}>
          <Frame>{children}</Frame>
        </LiveProvider>
      )}
    </>
  );
}
