"use client";

// The models the assistant can think with: the ones configured in Manage
// Models (the same list as the chat's model picker), plus the brain's
// current one when that is not among them.

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import type { LiveModel } from "@/app/live/session";
import { getModels } from "@/lib/api/models";

export interface Brain {
  id: string;
  name: string;
  model: LiveModel;
  /** Runs on this computer: no key, no internet. */
  local: boolean;
}

interface ConfiguredModel {
  model_id?: string;
  name: string;
  provider: string;
}

const LOCAL_PROVIDERS = ["local", "ollama", "llama_cpp", "llamacpp"];

export const brainId = (model: LiveModel) => `${model.provider}::${model.name}`;

export const PROVIDER_NAMES: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  gemini: "Google Gemini",
  deepseek: "DeepSeek",
  groq: "Groq",
  hugging_face: "Hugging Face",
  ollama: "On this computer",
  local: "On this computer",
};

export function useBrains(current: LiveModel | null): Brain[] {
  const { data } = useQuery({ queryKey: ["models"], queryFn: getModels });
  return useMemo(() => {
    const raw: ConfiguredModel[] = Array.isArray(data?.data) ? data.data : Array.isArray(data) ? data : [];
    const list: Brain[] = raw
      .filter((model) => model.model_id)
      .map((model) => {
        const live = { provider: model.provider, name: model.model_id as string };
        return { id: brainId(live), name: model.name, model: live, local: LOCAL_PROVIDERS.includes(model.provider) };
      });
    if (current && !list.some((entry) => entry.id === brainId(current))) {
      // The brain's default model is not one of the configured ones: list it too.
      list.unshift({ id: brainId(current), name: current.name, model: current, local: LOCAL_PROVIDERS.includes(current.provider) });
    }
    return list;
  }, [data, current]);
}
