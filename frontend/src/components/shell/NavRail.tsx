"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { LogIn, LogOut, Moon, Sparkles, Sun, UserRound } from "lucide-react";
import { useTheme } from "next-themes";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useLogout, useMe } from "@/lib/store/user";
import { cn } from "@/lib/utils";
import { Mark } from "./Mark";
import { NAV } from "./nav";

export function initialsOf(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const letters = parts.length > 1 ? parts[0][0] + parts[parts.length - 1][0] : (parts[0] || "U").slice(0, 2);
  return letters.toUpperCase();
}

/** The account menu: profile, theme, setup, sign out. */
export function AccountMenu({ side = "right", onReplaySetup }: { side?: "right" | "top"; onReplaySetup?: () => void }) {
  const router = useRouter();
  const { data: user } = useMe();
  const logout = useLogout();
  const { resolvedTheme, setTheme } = useTheme();
  const name = user?.name || user?.nickname || "You";
  const dark = resolvedTheme !== "light";

  if (!user) {
    return (
      <Link
        href="/login"
        aria-label="Log in"
        className="flex h-10 w-10 items-center justify-center rounded-full border border-hairline/15 text-muted-foreground transition hover:text-foreground"
      >
        <LogIn className="h-4 w-4" />
      </Link>
    );
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label="Account"
          className="flex h-10 w-10 items-center justify-center rounded-full bg-lum font-mono text-xs font-semibold text-[hsl(var(--lum-ink))] shadow-glow-sm transition hover:brightness-110"
        >
          {initialsOf(name)}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent side={side} align="end" sideOffset={12} className="w-60">
        <DropdownMenuLabel className="truncate">
          {name}
          {user?.email && <div className="truncate text-xs font-normal text-muted-foreground">{user.email}</div>}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => router.push("/profile")}>
          <UserRound /> Profile
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => setTheme(dark ? "light" : "dark")}>
          {dark ? <Sun /> : <Moon />} {dark ? "Light theme" : "Dark theme"}
        </DropdownMenuItem>
        {onReplaySetup && (
          <DropdownMenuItem onSelect={onReplaySetup}>
            <Sparkles /> Set up the assistant again
          </DropdownMenuItem>
        )}
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onSelect={() => window.open("https://fagoonai.com", "_blank", "noopener,noreferrer")}
          className="text-xs text-muted-foreground"
        >
          Powered by Fagoon AI
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onSelect={() => {
            logout.mutate();
            router.push("/login");
          }}
          className="text-red-500 focus:text-red-500"
        >
          <LogOut /> Log out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** The navigation of the app on anything wider than a phone. */
export default function NavRail({ onReplaySetup }: { onReplaySetup?: () => void }) {
  const pathname = usePathname() || "/";
  return (
    <nav
      aria-label="Main"
      className="relative z-30 hidden w-[var(--rail-w)] shrink-0 flex-col items-center border-r border-hairline/10 bg-surface/50 py-3 backdrop-blur-xl md:flex"
    >
      <Link href="/live" aria-label="Upgrade home" className="mb-3 flex h-10 w-10 items-center justify-center rounded-xl transition hover:bg-foreground/5">
        <Mark className="h-7 w-7" />
      </Link>
      <ul className="flex w-full flex-1 list-none flex-col items-center gap-1 overflow-y-auto p-0 scrollbar-hide">
        {NAV.map((item) => {
          const active = item.match(pathname);
          return (
            <li key={item.href} className="w-full p-0">
              <Tooltip delayDuration={400}>
                <TooltipTrigger asChild>
                  <Link
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "group relative mx-auto flex w-[60px] flex-col items-center gap-1 rounded-xl py-2 text-[10px] font-medium leading-none tracking-wide transition",
                      active ? "text-foreground" : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground",
                    )}
                  >
                    {active && (
                      <span aria-hidden className="absolute -left-[6px] top-1/2 h-6 w-[3px] -translate-y-1/2 rounded-full bg-glow shadow-glow-sm" />
                    )}
                    <span
                      className={cn(
                        "flex h-9 w-9 items-center justify-center rounded-lg transition",
                        active && "bg-glow/10 text-glow ring-1 ring-inset ring-glow/25",
                      )}
                    >
                      <item.icon className="h-[18px] w-[18px]" strokeWidth={1.75} />
                    </span>
                    {item.short}
                  </Link>
                </TooltipTrigger>
                <TooltipContent side="right">{item.label}</TooltipContent>
              </Tooltip>
            </li>
          );
        })}
      </ul>
      <div className="mt-2">
        <AccountMenu onReplaySetup={onReplaySetup} />
      </div>
    </nav>
  );
}
