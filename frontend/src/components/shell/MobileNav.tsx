"use client";

// Navigation on a phone: a tab bar with the orb in the middle, and a sheet
// with the rest of the app behind "More".

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import * as Dialog from "@radix-ui/react-dialog";
import { LogOut, Menu, Moon, Sparkles, Sun, UserRound } from "lucide-react";
import { useTheme } from "next-themes";
import { OrbButton } from "@/components/assistant/AssistantDock";
import { useLogout, useMe } from "@/lib/store/user";
import { cn } from "@/lib/utils";
import { NAV } from "./nav";
import { useShell } from "./ShellContext";

const tab = "flex h-full flex-1 flex-col items-center justify-center gap-1 text-[10px] font-medium tracking-wide transition";

export default function MobileNav({ showOrb }: { showOrb: boolean }) {
  const pathname = usePathname() || "/";
  const router = useRouter();
  const { replaySetup } = useShell();
  const { data: user } = useMe();
  const logout = useLogout();
  const { resolvedTheme, setTheme } = useTheme();
  const [more, setMore] = useState(false);
  const dark = resolvedTheme !== "light";
  const [first, second, third, ...rest] = NAV;
  const inMore = rest.some((item) => item.match(pathname)) || pathname.startsWith("/profile");

  useEffect(() => setMore(false), [pathname]);

  const link = (item: (typeof NAV)[number]) => {
    const active = item.match(pathname);
    return (
      <Link
        key={item.href}
        href={item.href}
        aria-current={active ? "page" : undefined}
        className={cn(tab, active ? "text-glow" : "text-muted-foreground")}
      >
        <item.icon className="h-5 w-5" strokeWidth={1.75} />
        {item.short}
      </Link>
    );
  };

  const sheetRow = "flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left text-sm text-foreground transition hover:bg-foreground/5";

  return (
    <>
      <nav
        aria-label="Main"
        className="fixed inset-x-0 bottom-0 z-40 flex h-[var(--tab-h)] items-stretch border-t border-hairline/10 bg-surface/85 pb-safe backdrop-blur-xl md:hidden"
      >
        {link(first)}
        {link(second)}
        <div className="relative flex w-[76px] shrink-0 items-start justify-center">
          {showOrb && <OrbButton size={58} className="-mt-5" />}
        </div>
        {link(third)}
        <button type="button" onClick={() => setMore(true)} aria-label="More" aria-haspopup="dialog" className={cn(tab, inMore ? "text-glow" : "text-muted-foreground")}>
          <Menu className="h-5 w-5" strokeWidth={1.75} />
          More
        </button>
      </nav>

      <Dialog.Root open={more} onOpenChange={setMore}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-[70] bg-black/55 backdrop-blur-sm data-[state=open]:animate-in data-[state=open]:fade-in-0 md:hidden" />
          <Dialog.Content
            aria-describedby={undefined}
            className="glass-solid fixed inset-x-0 bottom-0 z-[71] max-h-[85dvh] overflow-y-auto rounded-t-3xl p-3 pb-[calc(env(safe-area-inset-bottom,0px)+12px)] outline-none data-[state=open]:animate-in data-[state=open]:slide-in-from-bottom-8 md:hidden"
          >
            <div aria-hidden className="mx-auto mb-2 h-1 w-10 rounded-full bg-hairline/25" />
            <Dialog.Title className="label-tech px-3 pb-2 pt-1">More</Dialog.Title>
            {rest.map((item) => (
              <Link key={item.href} href={item.href} className={cn(sheetRow, item.match(pathname) && "bg-glow/10")}>
                <item.icon className="h-5 w-5 text-glow" strokeWidth={1.75} />
                {item.label}
              </Link>
            ))}
            <div className="my-2 h-px bg-hairline/10" />
            <button type="button" className={sheetRow} onClick={() => router.push("/profile")}>
              <UserRound className="h-5 w-5 text-muted-foreground" strokeWidth={1.75} />
              <span className="min-w-0 flex-1 truncate">{user?.name || user?.nickname || "Profile"}</span>
            </button>
            <button type="button" className={sheetRow} onClick={() => setTheme(dark ? "light" : "dark")}>
              {dark ? <Sun className="h-5 w-5 text-muted-foreground" strokeWidth={1.75} /> : <Moon className="h-5 w-5 text-muted-foreground" strokeWidth={1.75} />}
              {dark ? "Light theme" : "Dark theme"}
            </button>
            <button
              type="button"
              className={sheetRow}
              onClick={() => {
                setMore(false);
                replaySetup();
              }}
            >
              <Sparkles className="h-5 w-5 text-muted-foreground" strokeWidth={1.75} />
              Set up the assistant again
            </button>
            <button
              type="button"
              className={cn(sheetRow, "text-red-500")}
              onClick={() => {
                logout.mutate();
                router.push("/login");
              }}
            >
              <LogOut className="h-5 w-5" strokeWidth={1.75} />
              Log out
            </button>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
