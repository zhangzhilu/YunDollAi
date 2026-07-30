// 前端状态机（§10.1）：非法迁移直接拒绝并告警

import type { SessionState } from "../api/types";

const TRANSITIONS: Record<SessionState, SessionState[]> = {
  OFFLINE: ["WARMING_UP"],
  WARMING_UP: ["IDLE", "ERROR"],
  IDLE: ["LISTENING", "OFFLINE", "ERROR"],
  LISTENING: ["ACKNOWLEDGING", "IDLE", "ERROR"],
  ACKNOWLEDGING: ["PREPARING", "LISTENING", "ERROR"],
  PREPARING: ["READY", "LISTENING", "ERROR"],
  READY: ["SPEAKING", "LISTENING", "ERROR"],
  SPEAKING: ["INTERRUPTED", "IDLE", "ERROR"],
  INTERRUPTED: ["LISTENING", "IDLE"],
  ERROR: ["IDLE", "OFFLINE"],
};

export type StateListener = (state: SessionState, prev: SessionState) => void;

export class FrontendStateMachine {
  private state: SessionState = "OFFLINE";
  private listeners = new Set<StateListener>();

  get current(): SessionState {
    return this.state;
  }

  onChange(listener: StateListener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  transition(next: SessionState): boolean {
    const allowed = TRANSITIONS[this.state];
    if (!allowed.includes(next)) {
      console.warn(`[state] 非法迁移被拒绝: ${this.state} → ${next}`);
      return false;
    }
    const prev = this.state;
    this.state = next;
    this.listeners.forEach((fn) => fn(next, prev));
    return true;
  }

  /** 服务端事件驱动迁移（与 §10.1 对齐） */
  applyServerState(next: SessionState): void {
    if (this.state === next) return;
    if (!this.transition(next)) {
      // 服务端为准：状态机漂移时强制对齐（记录日志便于排查）
      console.warn(`[state] 强制对齐服务端状态: ${this.state} → ${next}`);
      const prev = this.state;
      this.state = next;
      this.listeners.forEach((fn) => fn(next, prev));
    }
  }
}
