// REST calls of the assistant: profile, voices, phone pairing, and the model
// catalog and test of Manage Models. Every call answers null (or an empty
// list) when the backend does not have the endpoint, so the control that
// needs it can simply stay hidden. Plain fetch on purpose: a 404 or 401 here
// must not trigger the global "signed out" redirect.

import { apiOrigin, type LiveProfile } from "@/app/live/session";

export interface Voice {
  id: string;
  name: string;
  accent?: string;
  gender?: string;
}

export interface Pairing {
  code: string;
  expires_in: number;
  addresses: string[];
  fingerprint: string;
  link: string;
}

export interface PairedDevice {
  id: string;
  name: string;
  created?: string | number;
  seen?: string | number | null;
}

export interface CatalogModel {
  id: string;
  name: string;
  note?: string;
}

export type ModelCatalog = Record<string, CatalogModel[]>;

export interface ModelTestResult {
  ok: boolean;
  message: string;
  model?: string;
}

async function call(path: string, init?: RequestInit): Promise<Response | null> {
  try {
    return await fetch(new URL(path, apiOrigin()).toString(), {
      credentials: "include",
      ...init,
      headers: { Accept: "application/json", ...(init?.body ? { "Content-Type": "application/json" } : {}), ...init?.headers },
    });
  } catch {
    return null;
  }
}

/** Some routers wrap their answer in {"data": ...}; take either shape. */
async function body<T>(response: Response | null): Promise<T | null> {
  if (!response || !response.ok) return null;
  try {
    const json = await response.json();
    if (json && typeof json === "object" && !Array.isArray(json) && "data" in json && ("status" in json || "success" in json || "message" in json)) {
      return json.data as T;
    }
    return json as T;
  } catch {
    return null;
  }
}

export async function getProfile(): Promise<Partial<LiveProfile> | null> {
  const profile = await body<Partial<LiveProfile>>(await call("/api/v1/live/profile"));
  return profile && typeof profile === "object" && !Array.isArray(profile) ? profile : null;
}

export async function putProfile(patch: Partial<LiveProfile>): Promise<Partial<LiveProfile> | null> {
  const profile = await body<Partial<LiveProfile>>(
    await call("/api/v1/live/profile", { method: "PUT", body: JSON.stringify(patch) }),
  );
  return profile && typeof profile === "object" && !Array.isArray(profile) ? profile : null;
}

export async function getVoices(): Promise<Voice[]> {
  const voices = await body<Voice[]>(await call("/api/v1/live/voices"));
  return Array.isArray(voices) ? voices.filter((voice) => voice && typeof voice.id === "string") : [];
}

/** A short recording of the voice saying `text` (audio/wav), or null. */
export async function voiceSample(id: string, text: string): Promise<Blob | null> {
  const response = await call(`/api/v1/live/voices/${encodeURIComponent(id)}/sample`, {
    method: "POST",
    body: JSON.stringify({ text }),
    headers: { Accept: "audio/wav" },
  });
  if (!response || !response.ok) return null;
  try {
    const blob = await response.blob();
    return blob.size ? blob : null;
  } catch {
    return null;
  }
}

export async function createPairing(): Promise<Pairing | null> {
  const pairing = await body<Pairing>(await call("/api/v1/live/pair", { method: "POST" }));
  return pairing && typeof pairing.code === "string" ? { ...pairing, addresses: pairing.addresses ?? [] } : null;
}

/** The paired phones, or null when this Upgrade has no pairing. */
export async function getDevices(): Promise<PairedDevice[] | null> {
  const devices = await body<PairedDevice[]>(await call("/api/v1/live/devices"));
  return Array.isArray(devices) ? devices : null;
}

export async function deleteDevice(id: string): Promise<boolean> {
  const response = await call(`/api/v1/live/devices/${encodeURIComponent(id)}`, { method: "DELETE" });
  return !!response?.ok;
}

/** Current model names per provider, or null when there is no catalog. */
export async function getModelCatalog(): Promise<ModelCatalog | null> {
  const catalog = await body<ModelCatalog>(await call("/api/v1/llm-models/catalog"));
  if (!catalog || typeof catalog !== "object" || Array.isArray(catalog)) return null;
  const clean: ModelCatalog = {};
  for (const [provider, models] of Object.entries(catalog)) {
    if (Array.isArray(models)) clean[provider] = models.filter((model) => model && typeof model.id === "string");
  }
  return clean;
}

/**
 * Ask the backend to make one small request with these details.
 * null: this backend cannot test models (hide the button).
 */
export async function testModel(
  details: { provider: string; model_id: string; api_key?: string } | { id: string },
): Promise<ModelTestResult | null> {
  const response = await call("/api/v1/llm-models/test", { method: "POST", body: JSON.stringify(details) });
  if (!response) return { ok: false, message: "Upgrade could not be reached." };
  if (response.status === 404 || response.status === 405) return null;
  try {
    const json = await response.json();
    const result = json && typeof json === "object" && "ok" in json ? json : json?.data;
    if (result && typeof result.ok === "boolean") {
      return { ok: result.ok, message: String(result.message ?? (result.ok ? "It works." : "It did not work.")), model: result.model };
    }
    const detail = typeof json?.detail === "string" ? json.detail : typeof json?.message === "string" ? json.message : "";
    return { ok: false, message: detail || `The test failed (${response.status}).` };
  } catch {
    return { ok: false, message: `The test failed (${response.status}).` };
  }
}
