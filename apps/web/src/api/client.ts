// REST 客户端：Bearer 认证 + 401 自动刷新 + 结构化错误

import type { ApiError, TokenPair } from "./types";

const TOKEN_KEY = "yundoll.tokens";

export function loadTokens(): TokenPair | null {
  const raw = localStorage.getItem(TOKEN_KEY);
  return raw ? (JSON.parse(raw) as TokenPair) : null;
}

export function saveTokens(tokens: TokenPair | null): void {
  if (tokens) localStorage.setItem(TOKEN_KEY, JSON.stringify(tokens));
  else localStorage.removeItem(TOKEN_KEY);
}

export class ApiRequestError extends Error {
  constructor(
    public code: string,
    message: string,
    public status: number,
    public detail: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

async function parseError(resp: Response): Promise<ApiRequestError> {
  try {
    const body = (await resp.json()) as ApiError;
    return new ApiRequestError(body.error.code, body.error.message, resp.status, body.error.detail);
  } catch {
    return new ApiRequestError("INTERNAL", `HTTP ${resp.status}`, resp.status);
  }
}

async function refreshTokens(): Promise<TokenPair | null> {
  const tokens = loadTokens();
  if (!tokens) return null;
  const resp = await fetch("/api/v1/auth/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: tokens.refresh_token }),
  });
  if (!resp.ok) {
    saveTokens(null);
    return null;
  }
  const next = (await resp.json()) as TokenPair;
  saveTokens(next);
  return next;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}, retry = true): Promise<T> {
  const tokens = loadTokens();
  const headers = new Headers(init.headers);
  if (tokens) headers.set("Authorization", `Bearer ${tokens.access_token}`);
  if (init.body && typeof init.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(path, { ...init, headers });
  if (resp.status === 401 && retry) {
    const next = await refreshTokens();
    if (next) return apiFetch<T>(path, init, false);
  }
  if (!resp.ok) throw await parseError(resp);
  if (resp.status === 204) return undefined as T;
  return (await resp.json()) as T;
}

export async function apiUpload<T>(path: string, form: FormData): Promise<T> {
  const tokens = loadTokens();
  const headers = new Headers();
  if (tokens) headers.set("Authorization", `Bearer ${tokens.access_token}`);
  const resp = await fetch(path, { method: "POST", headers, body: form });
  if (!resp.ok) throw await parseError(resp);
  return (await resp.json()) as T;
}
