// 原生 WebSocket 客户端：PCM 上行 + ServerEvent 下行 + 指数退避重连（§7.2、§13.5 网络中断回退）

import type { ServerEvent } from "../api/types";
import { loadTokens } from "../api/client";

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
    this.ws = new WebSocket(url);
    this.ws.binaryType = "arraybuffer";
    this.ws.onopen = () => {
      this.retries = 0;
    };
    this.ws.onmessage = (msg) => {
      if (typeof msg.data === "string") {
        try {
          this.onEvent(JSON.parse(msg.data) as ServerEvent);
        } catch (err) {
          console.warn("[ws] 无法解析事件", err);
        }
      }
    };
    this.ws.onclose = () => {
      if (this.closedByUser) return;
      // 指数退避重连（1s → 2s → 4s … 上限 15s）
      const delay = Math.min(1000 * 2 ** this.retries, 15000);
      this.retries += 1;
      this.reconnectTimer = window.setTimeout(() => this.open(), delay);
      this.onClose();
    };
    this.ws.onerror = () => this.ws?.close();
  }

  sendPcm(chunk: ArrayBuffer): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(chunk);
  }

  sendCancel(): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: "input.cancel" }));
    }
  }

  close(): void {
    this.closedByUser = true;
    if (this.reconnectTimer !== null) window.clearTimeout(this.reconnectTimer);
    this.ws?.close();
    this.ws = null;
  }
}
