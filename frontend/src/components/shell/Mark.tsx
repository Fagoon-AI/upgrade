"use client";

import { useId } from "react";
import { cn } from "@/lib/utils";

/** The Upgrade mark: the ring of the core, drawn small. */
export function Mark({ className }: { className?: string }) {
  // Each copy carries its own gradient: one that sits in a hidden part of the
  // page cannot be borrowed by another.
  const id = `mark-${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  return (
    <svg viewBox="0 0 28 28" fill="none" aria-hidden="true" className={cn("h-6 w-6", className)}>
      <defs>
        <linearGradient id={id} x1="3" y1="4" x2="25" y2="24" gradientUnits="userSpaceOnUse">
          <stop stopColor="hsl(var(--lum-from))" />
          <stop offset="1" stopColor="hsl(var(--lum-to))" />
        </linearGradient>
      </defs>
      <circle cx="14" cy="14" r="10.25" stroke={`url(#${id})`} strokeWidth="2.5" />
      <circle cx="21.2" cy="6.8" r="2.1" fill="hsl(var(--lum-from))" />
    </svg>
  );
}
