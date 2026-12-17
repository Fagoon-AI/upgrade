"use client";

// The frame of the pages before sign-in: the assistant's core on one side,
// the form in a glass panel on the other. On a phone the core sits above.

import React from "react";
import Link from "next/link";
import AssistantCore from "@/components/assistant/AssistantCore";
import { cn } from "@/lib/utils";

const quiet = () => ({ mic: 0, out: 0 });

/** Shared looks of the fields and buttons inside the frame. */
export const authField = "h-12 rounded-xl";
export const authSubmit =
  "btn-lum inline-flex h-12 w-full items-center justify-center gap-2 rounded-xl px-5 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-50 disabled:shadow-none";
export const authLink = "text-glow transition hover:underline";

export interface AuthFrameProps {
  kicker: string;
  title: string;
  lead?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}

export default function AuthFrame({ kicker, title, lead, children, className }: AuthFrameProps) {
  return (
    <div className="relative flex min-h-dvh w-full flex-col" data-testid="auth-frame">
      <div aria-hidden className="deep-field" />
      <div className="relative z-10 mx-auto grid w-full max-w-6xl flex-1 grid-cols-1 items-center gap-6 px-5 py-8 md:grid-cols-2 md:gap-12 md:px-8">
        <div className="flex flex-col items-center text-center">
          <div className="h-[clamp(130px,20dvh,180px)] w-[clamp(130px,20dvh,180px)] md:h-[min(46dvh,400px)] md:w-[min(46dvh,400px)]">
            <AssistantCore mood="standby" levels={quiet} lens={0.5} />
          </div>
          <div className="mt-2 text-xl font-light tracking-[0.3em] text-foreground md:mt-3 md:text-2xl">UPGRADE</div>
          <p className="mt-3 hidden max-w-sm text-balance text-sm leading-relaxed text-muted-foreground md:block">
            An assistant you talk to. It builds your agents and workflows and works on your computer, with any model or fully offline.
          </p>
        </div>

        <div className={cn("glass lum-edge mx-auto w-full max-w-md rounded-2xl p-6 md:p-8", className)}>
          <header className="mb-6 space-y-2">
            <div className="label-tech text-glow">{kicker}</div>
            <h1 className="m-0 text-balance font-light leading-tight tracking-tight text-foreground" style={{ fontSize: "clamp(24px, 3vw, 32px)" }}>
              {title}
            </h1>
            {lead && <div className="text-sm leading-relaxed text-muted-foreground">{lead}</div>}
          </header>
          {children}
        </div>
      </div>

      <footer className="relative z-10 flex justify-center gap-6 px-5 pb-5 text-xs text-muted-foreground">
        <Link href="/privacy-policy" className="transition hover:text-foreground">
          Privacy Policy
        </Link>
        <Link href="/terms-and-conditions" className="transition hover:text-foreground">
          Terms of Service
        </Link>
      </footer>
    </div>
  );
}
