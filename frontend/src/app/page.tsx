"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import AssistantCore from "@/components/assistant/AssistantCore";
import { useMe } from "@/lib/store/user";

/**
 * The front door: the core wakes, then a signed-in visitor lands on Live,
 * the assistant's home (a signed-out one is sent to the login page).
 */
export default function Homepage() {
  const router = useRouter();
  const { data: user, isError } = useMe();

  useEffect(() => {
    if (isError) {
      router.replace("/login");
      return;
    }
    if (!user) return;
    const timer = setTimeout(() => router.replace("/live"), 900);
    return () => clearTimeout(timer);
  }, [isError, router, user]);

  return (
    <div className="flex h-[100dvh] w-full flex-col items-center justify-center gap-6">
      <div className="h-56 w-56 animate-fade-up">
        <AssistantCore mood={user ? "ready" : "off"} lens={0} />
      </div>
      <h1 className="font-mono text-sm font-medium uppercase tracking-[0.5em] text-muted-foreground" style={{ fontSize: 14 }}>
        Upgrade
      </h1>
    </div>
  );
}
