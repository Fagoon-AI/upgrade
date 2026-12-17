"use client";

import { createContext, useContext } from "react";

/** Something one part of the shell asks a page to do when it opens. */
export type Intent = "pair" | "add-model" | null;

export interface ShellValue {
  openCommand: () => void;
  /** Run the first-run setup of the assistant again. */
  replaySetup: () => void;
  intent: Intent;
  setIntent: (intent: Intent) => void;
}

const fallback: ShellValue = {
  openCommand: () => undefined,
  replaySetup: () => undefined,
  intent: null,
  setIntent: () => undefined,
};

export const ShellContext = createContext<ShellValue>(fallback);

/** Works outside the shell too (bare pages): there it does nothing. */
export function useShell(): ShellValue {
  return useContext(ShellContext);
}
