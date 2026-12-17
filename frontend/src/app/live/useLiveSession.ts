// The Live session moved into a provider at the root of the app, so one
// connection serves every page: see components/assistant/LiveProvider.tsx.
// This module keeps the old import path working.

export * from "./session";
export { useLive as useLiveSession } from "@/components/assistant/LiveProvider";
