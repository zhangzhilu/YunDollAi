// 原生 WebSocket 客户端：PCM 上行 + ServerEvent 下行 + 指数退避重连（§7.2、§13.5 网络中断回退）

import type { ServerEvent } from "../api/types";
import { loadTokens } from "../api/client";
import { debugError, debugInfo, debugWarn, setDebugStatus } from "../debug/store";

export type EventHandler = (event: ServerEvent) => void;

export class SessionSocket {
  private ws: WebSocket | null = null;
  private retries = 0;
  private closedByUser = false;
  private reconnectTimer: number | null = null;

  constructor(
    private sessionId: string,
    private onEvent: EventHandler,
    private onClose: () => void,
  ) {}

  connect(): void {
    this.closedByUser = false;
    this.open();
  }

  private open(): void {
    const tokens = loadTokens();
    const protocol = location.protocol === "https:" ? "wss" : "ws";
    const url = `${protocol}://${location.host}/ws/v1/sessions/${this.sessionId}?token=${tokens?.access_token ?? ""}`;
    debugInfo("ws", `连接 /ws/v1/sessions/${this.sessionId}（第 ${this.retries + 1} 次）`);
    setDebugStatus("WS", "连接中…");
    this.ws = new WebSocket(url);
    this.ws.binaryType = "arraybuffer";
    this.ws.onopen = () => {
      this.retries = 0;
      debugInfo("ws", "已连接");
      setDebugStatus("WS", "已连接");
    };
    this.ws.onmessage = (msg) => {
      if (typeof msg.data === "string") {
        try {
          const event = JSON.parse(msg.data) as ServerEvent;
          // 高频部分转写不刷日志，避免刷屏
          if (event.type !== "transcript.user.partial") {
            debugInfo("ws", `← ${event.type}`, "state" in event ? { state: event.state } : undefined);
          }
          this.onEvent(event);
        } catch (err) {
          console.warn("[ws] 无法解析事件", err);
          debugWarn("ws", "无法解析事件", String(msg.data).slice(0, 200));
        }
      }
    };
    this.ws.onclose = (ev) => {
      if (this.closedByUser) {
        setDebugStatus("WS", "已关闭");
        return;
      }
      // 指数退避重连（1s → 2s → 4s … 上限 15s）
      const delay = Math.min(1000 * 2 ** this.retries, 15000);
      this.retries += 1;
      debugWarn("ws", `连接关闭 code=${ev.code}，${delay}ms 后重连（第 ${this.retries} 次）`);
      setDebugStatus("WS", `断开，${Math.round(delay / 1000)}s 后重连（第 ${this.retries} 次）`);
      this.reconnectTimer = window.setTimeout(() => this.open(), delay);
      this.onClose();
    };
    this.ws.onerror = () => {
      debugError("ws", "连接错误");
      this.ws?.close();
    };
  }

  sendPcm(chunk: ArrayBuffer): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(chunk);
  }

  sendCancel(): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: "input.cancel" }));
    }
  }

  /** 回答视频 canplay 上报：服务端据此统计 client_canplay_ms（§15.2） */
  sendReady(generationId: string): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: "input.ready", generation_id: generationId }));
    }
  }

  close(): void {
    this.closedByUser = true;
    if (this.reconnectTimer !== null) window.clearTimeout(this.reconnectTimer);
    this.ws?.close();
    this.ws = null;
  }
}
