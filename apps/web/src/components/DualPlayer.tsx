// 双播放器（§10.3）：Player A 状态素材循环，Player B 动态回答
// 规则：canplay 后才切换；淡化 80-120ms；ended 切回 A 并释放 URL；
// 用户发声立即 pause B、currentTime=0、切回 LISTENING。

import { useEffect, useRef } from "react";
import type { SessionState } from "../api/types";
import { debugError, debugInfo, setDebugStatus } from "../debug/store";

const CROSSFADE_MS = 100;

interface DualPlayerProps {
  stateMedia: Record<string, string>; // idle/listening/acknowledging/error_fallback → URL
  state: SessionState;
  responseUrl: string | null; // response.video.ready 的 URL
  onResponseEnded: () => void;
  onReady: () => void; // Player B canplay（向状态机报告 READY）
}

function stateToMediaKey(_state: SessionState): string {
  // 视觉定稿（2026-07-31）：画面居中固定、不闪不动——四个状态共用同一段静态
  // 竖版循环，播放器 A 永不换源（换源即闪切）；状态差异由圆球与文字表达。
  return "idle";
}

export function DualPlayer({ stateMedia, state, responseUrl, onResponseEnded, onReady }: DualPlayerProps) {
  const playerARef = useRef<HTMLVideoElement>(null);
  const playerBRef = useRef<HTMLVideoElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const showingBRef = useRef(false);

  // Player A：按状态切换状态素材（闭嘴/中性帧附近切换由素材本身保证）
  useEffect(() => {
    const playerA = playerARef.current;
    if (!playerA) return;
    const key = stateToMediaKey(state);
    const url = stateMedia[key] ?? stateMedia["idle"];
    if (url && !playerA.src.endsWith(url)) {
      debugInfo("media", `播放器A ← ${key}`, { url });
      setDebugStatus("播放器A", url);
      playerA.src = url;
      playerA.loop = true;
      void playerA.play().catch((err: unknown) => {
        // AbortError = play() 被后续 pause()/换源打断（B 上屏淡化后 pause A 是设计动作），非故障
        if (err instanceof DOMException && err.name === "AbortError") return;
        debugError("media", "播放器A play() 被拒", err instanceof Error ? err.message : String(err));
      });
    } else if (!url) {
      // stateMedia 为空 = 素材接口尚未返回，属正常加载过程，不报错；
      // 已加载但缺当前状态的 key 才是真问题。
      if (Object.keys(stateMedia).length > 0) {
        debugError("media", `状态 ${key} 无可用媒体 URL`, { stateMedia });
      }
    }
    // 用户发声（LISTENING 且正在播放 B）→ 立即停止 B（§10.3）
    if (state === "LISTENING" && showingBRef.current) {
      hidePlayerB();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state, stateMedia]);

  // Player B：收到 URL 后 preload=auto，等待 canplay
  useEffect(() => {
    const playerB = playerBRef.current;
    if (!playerB || !responseUrl) return;
    playerB.preload = "auto";
    playerB.src = responseUrl;
    const handleCanPlay = () => {
      onReady(); // 报告 READY
      showPlayerB();
    };
    const handleEnded = () => {
      hidePlayerB();
      onResponseEnded();
      if (playerB.src.startsWith("blob:")) URL.revokeObjectURL(playerB.src);
      playerB.removeAttribute("src");
      playerB.load();
    };
    playerB.addEventListener("canplay", handleCanPlay, { once: true });
    playerB.addEventListener("ended", handleEnded, { once: true });
    playerB.load();
    return () => {
      playerB.removeEventListener("canplay", handleCanPlay);
      playerB.removeEventListener("ended", handleEnded);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [responseUrl]);

  function showPlayerB() {
    const playerA = playerARef.current;
    const playerB = playerBRef.current;
    if (!playerA || !playerB) return;
    showingBRef.current = true;
    playerB.muted = false; // hidePlayerB 打断时静音过，必须恢复，否则后续回答全部无声
    playerB.style.opacity = "1";
    setDebugStatus("播放器B", playerB.src || "(未设置)");
    void playerB.play().catch((err: unknown) => {
      // 浏览器自动播放策略拦截有声播放：降级为静音兜底（画面照播），并在面板留痕
      if (err instanceof DOMException && err.name === "NotAllowedError") {
        debugError("media", "有声播放被浏览器拦截，已降级静音播放（点一下页面任意处后下一轮恢复有声）");
        setDebugStatus("播放器B", "静音兜底（自动播放策略）");
        playerB.muted = true;
        void playerB.play().catch(() => undefined);
        return;
      }
      if (err instanceof DOMException && err.name === "AbortError") return; // 被后续操作打断，正常
      debugError("media", "播放器B play() 被拒", err instanceof Error ? err.message : String(err));
    });
    window.setTimeout(() => {
      playerA.pause();
    }, CROSSFADE_MS);
  }

  function hidePlayerB() {
    const playerA = playerARef.current;
    const playerB = playerBRef.current;
    if (!playerA || !playerB) return;
    showingBRef.current = false;
    // 立即闭嘴：pause + currentTime=0（§10.3 打断动作）
    playerB.pause();
    playerB.currentTime = 0;
    playerB.muted = true;
    playerB.style.opacity = "0";
    void playerA.play().catch(() => undefined);
  }

  return (
    <div ref={containerRef} className="dual-player">
      <video
        ref={playerARef}
        className="player player-a"
        muted
        playsInline
        autoPlay
        loop
        onError={(e) => {
          const v = e.currentTarget;
          debugError("media", "播放器A 加载错误", {
            src: v.currentSrc || v.src || "(未设置)",
            code: v.error?.code,
            message: v.error?.message,
          });
        }}
      />
      <video
        ref={playerBRef}
        className="player player-b"
        playsInline
        onError={(e) => {
          const v = e.currentTarget;
          debugError("media", "播放器B 加载错误", {
            src: v.currentSrc || v.src || "(未设置)",
            code: v.error?.code,
            message: v.error?.message,
          });
        }}
      />
      <style>{`
        .dual-player { position: relative; width: 100%; height: 100%; background: #000; overflow: hidden; }
        /* 尺寸定稿（2026-07-31）：height:100% 贴住页面上下，宽度按素材比例自适应、
           水平居中（inset:0 + margin:auto，窄屏超出部分左右对称裁掉）；
           A/B 同为 416×720 竖版同位：B 上屏即无缝覆盖 A，无跳变无闪切。
           羽化定稿（2026-07-31）：仅左右 10px 窄边软化（单层线性渐变），
           上下贴边不羽化，画面 99% 区域零遮挡——不要椭圆蒙版那种吃大半个画面的黑圈 */
        .player { position: absolute; inset: 0; margin: auto; width: auto; height: 100%; transition: opacity ${CROSSFADE_MS}ms ease;
          -webkit-mask-image: linear-gradient(to right, transparent 0, #000 10px, #000 calc(100% - 10px), transparent 100%);
          mask-image: linear-gradient(to right, transparent 0, #000 10px, #000 calc(100% - 10px), transparent 100%); }
        .player-b { opacity: 0; }
      `}</style>
    </div>
  );
}
