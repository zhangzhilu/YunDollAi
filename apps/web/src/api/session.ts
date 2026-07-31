// 会话创建（StrictMode 安全 + 409 自愈）。
//
// 背景：React 18 StrictMode 开发模式会双挂载 effect，裸调用 apiFetch 会并发
// 两个 POST /sessions —— 一个 201 成为孤儿（组件被 cancel，永远收不到引用、
// 不会被 DELETE），一个 409 触发"会话创建失败"。孤儿会话随后把用户锁死在 409。
//
// 对策：模块级 in-flight Promise 去重并发创建；409 时若 detail 带现存
// 会话 id，先 DELETE 旧会话再重试一次（覆盖一切异常残留，不只竞态）。

import { debugWarn } from "../debug/store";
import { apiFetch, ApiRequestError } from "./client";
import type { SessionOut } from "./types";

let inflight: Promise<SessionOut> | null = null;

async function postSession(): Promise<SessionOut> {
  return apiFetch<SessionOut>("/api/v1/sessions", { method: "POST" });
}

async function createWithHeal(): Promise<SessionOut> {
  try {
    return await postSession();
  } catch (err) {
    if (err instanceof ApiRequestError && err.status === 409) {
      const staleId = (err.detail as { session_id?: unknown }).session_id;
      if (typeof staleId === "string" && staleId) {
        debugWarn("session", `存在未结束的旧会话 ${staleId}，结束后重试`);
        await apiFetch(`/api/v1/sessions/${staleId}`, { method: "DELETE" }).catch(() => undefined);
        return postSession();
      }
    }
    throw err;
  }
}

export function createSessionOnce(): Promise<SessionOut> {
  if (!inflight) {
    inflight = (async () => {
      try {
        return await createWithHeal();
      } finally {
        inflight = null;
      }
    })();
  }
  return inflight;
}
