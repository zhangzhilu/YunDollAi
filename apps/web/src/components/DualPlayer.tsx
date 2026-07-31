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

function stateToMediaKey(state: SessionState): string {
  switch (state) {
    case "LISTENING":
      return "listening";
    case "ACKNOWLEDGING":
    case "PREPARING":
    case "READY":
      return "acknowledging";
    case "ERROR":
      return "error_fallback";
    default:
      return "idle";
  }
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
    playerA.style.opacity = "0"; // 回答期间底层状态循环淡入纯黑，人物融入黑色背景
    void playerB.play().catch(() => undefined);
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
    playerA.style.opacity = "1"; // 状态循环淡回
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
        /* inset:0 + margin:auto + max-w/h：元素盒收缩到视频实际画面（同 contain 效果），
           让羽化蒙版紧贴视频边缘而不是播放器容器边缘 */
        .player { position: absolute; inset: 0; margin: auto; max-width: 100%; max-height: 100%; width: auto; height: auto; transition: opacity ${CROSSFADE_MS}ms ease; }
        /* A 状态循环：farthest-corner 轻羽化，只柔化四角，不影响画面内容 */
        .player-a { -webkit-mask-image: radial-gradient(ellipse at center, #000 82%, transparent 99%);
          mask-image: radial-gradient(ellipse at center, #000 82%, transparent 99%); }
        /* B LiveAct 回答：closest-side 椭圆深羽化，人物融入黑色背景，画面主体(半径≤80%)不损 */
        .player-b { opacity: 0; -webkit-mask-image: radial-gradient(ellipse closest-side at center, #000 80%, transparent 96%);
          mask-image: radial-gradient(ellipse closest-side at center, #000 80%, transparent 96%); }
      `}</style>
    </div>
  );
}
