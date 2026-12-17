"use client";

// Two pieces shared by the Add Model dialog and the assistant's setup: the
// model field (a list of the provider's current models when the backend has
// a catalog for it, free text otherwise) and the "Test" button.

import React, { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Loader2, PlugZap, XCircle } from "lucide-react";
import { type ModelTestResult, getModelCatalog, testModel } from "@/components/assistant/api";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { cn } from "@/lib/utils";

const OTHER = "__other__";

export function useModelCatalog() {
  return useQuery({ queryKey: ["model-catalog"], queryFn: getModelCatalog, staleTime: 10 * 60 * 1000, retry: false });
}

export function ModelIdField({
  provider,
  value,
  onChange,
  placeholder,
  className,
  id,
}: {
  provider: string;
  value: string;
  onChange: (modelId: string, name?: string) => void;
  placeholder?: string;
  className?: string;
  id?: string;
}) {
  const { data: catalog } = useModelCatalog();
  const models = (provider && catalog?.[provider]) || [];
  const listed = models.some((model) => model.id === value);
  // "Other…" was chosen, or the saved model is not one of the listed ones.
  const [custom, setCustom] = useState(false);
  useEffect(() => setCustom(false), [provider]);

  if (!models.length) {
    return <Input id={id} placeholder={placeholder} value={value} onChange={(event) => onChange(event.target.value)} className={className} data-testid="model-id-input" />;
  }
  const typing = custom || (!!value && !listed);
  return (
    <div className="space-y-2">
      <Select
        value={typing ? OTHER : value}
        onValueChange={(next) => {
          if (next === OTHER) {
            setCustom(true);
            onChange("");
          } else {
            setCustom(false);
            onChange(next, models.find((model) => model.id === next)?.name);
          }
        }}
      >
        <SelectTrigger id={id} className={cn("w-full", className)} data-testid="model-id-select">
          <SelectValue placeholder="Choose a model…" />
        </SelectTrigger>
        <SelectContent>
          {models.map((model) => (
            <SelectItem key={model.id} value={model.id}>
              {model.name}
              {model.note && <span className="ml-2 text-xs text-muted-foreground">{model.note}</span>}
            </SelectItem>
          ))}
          <SelectItem value={OTHER}>Another model…</SelectItem>
        </SelectContent>
      </Select>
      {typing && (
        <Input
          autoFocus={custom}
          placeholder={placeholder || "The model's ID, as the provider writes it"}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          className={className}
          data-testid="model-id-input"
        />
      )}
    </div>
  );
}

/** Makes one small request with these details and says whether it worked. Hides itself on a backend that cannot test. */
export function ModelTest({
  provider,
  modelId,
  apiKey,
  savedId,
  className,
}: {
  provider: string;
  modelId: string;
  apiKey: string;
  /** Editing a saved model without typing its key again: test the saved one. */
  savedId?: string | null;
  className?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ModelTestResult | null>(null);
  const [unsupported, setUnsupported] = useState(false);

  useEffect(() => setResult(null), [provider, modelId, apiKey]);

  if (unsupported) return null;
  const ready = !!provider && !!modelId.trim() && (!!apiKey || !!savedId || provider === "ollama");
  return (
    <div className={cn("flex flex-wrap items-center gap-3", className)}>
      <button
        type="button"
        disabled={!ready || busy}
        data-testid="model-test"
        onClick={async () => {
          setBusy(true);
          setResult(null);
          const answer = await testModel(
            savedId && !apiKey ? { id: savedId } : { provider, model_id: modelId.trim(), ...(apiKey ? { api_key: apiKey } : {}) },
          );
          setBusy(false);
          if (answer === null) setUnsupported(true);
          else setResult(answer);
        }}
        className="inline-flex h-9 items-center gap-2 rounded-lg border border-hairline/20 px-3 text-sm font-medium text-foreground transition hover:border-glow/50 hover:bg-glow/5 disabled:cursor-not-allowed disabled:opacity-50"
      >
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <PlugZap className="h-4 w-4 text-glow" />}
        {busy ? "Testing…" : "Test"}
      </button>
      {result && (
        <span
          role="status"
          data-testid="model-test-result"
          data-ok={result.ok}
          className={cn("flex min-w-0 flex-1 items-start gap-1.5 text-sm", result.ok ? "text-emerald-500 dark:text-emerald-400" : "text-red-500 dark:text-red-400")}
        >
          {result.ok ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" /> : <XCircle className="mt-0.5 h-4 w-4 shrink-0" />}
          <span className="min-w-0 break-words">{result.message}</span>
        </span>
      )}
    </div>
  );
}
