// 声波纹（界面设计.png）：文本下方的竖条刻度波。
// 聆听中 = 真实麦克风 RMS 驱动（新样本从右侧进入）；说话/准备中 = 呼吸正弦；
// 闲置 = 静态小刻度。canvas 直绘，不进 React 渲染循环（60fps 无 re-render）。

import { useEffect, useRef } from "react";
import type { RefObject } from "react";

const BAR_COUNT = 26;
const BAR_W = 2;
const BAR_GAP = 8;

export type WaveMode = "idle" | "listening" | "speaking";

export function VoiceWave({
  levelRef,
  mode,
}: {
  levelRef: RefObject<number>; // 0..1 麦克风 RMS（MicCapture 回调侧写入）
  mode: WaveMode;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const modeRef = useRef<WaveMode>(mode);
  modeRef.current = mode;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = window.devicePixelRatio || 1;
    const cssW = BAR_COUNT * (BAR_W + BAR_GAP) - BAR_GAP;
    const cssH = 44;
    canvas.width = cssW * dpr;
    canvas.height = cssH * dpr;
    canvas.style.width = `${cssW}px`;
    canvas.style.height = `${cssH}px`;
    ctx.scale(dpr, dpr);

    const levels = new Array<number>(BAR_COUNT).fill(0); // 聆听模式的 RMS 历史（右新左旧）
    let smooth = 0;
    let raf = 0;
    let tick = 0;

    const draw = () => {
      raf = requestAnimationFrame(draw);
      tick += 1;
      const m = modeRef.current;
      const now = performance.now() / 1000;
      // 平滑跟随麦克风电平，无输入时自然衰减
      const target = Math.min(1, (levelRef.current ?? 0) * 3.2);
      smooth = Math.max(target, smooth * 0.9);
      if (tick % 3 === 0) {
        levels.shift();
        levels.push(m === "listening" ? smooth : 0);
      }

      ctx.clearRect(0, 0, cssW, cssH);
      const midY = cssH / 2;
      for (let i = 0; i < BAR_COUNT; i++) {
        let h: number;
        if (m === "listening") {
          // 真实电平：最低 3px 小刻度，最高接近满高
          h = 3 + levels[i] * (cssH - 6);
        } else if (m === "speaking") {
          // 她在说：缓慢正弦呼吸，几条高条周期性游走
          const wave = Math.sin(now * 2.2 + i * 0.55) * 0.5 + 0.5;
          h = 3 + wave * wave * (cssH * 0.62);
        } else {
          // 闲置：静态小刻度，零星几根略高（贴设计稿的刻度感）
          h = i % 9 === 4 ? 14 : 3;
        }
        const tall = h > cssH * 0.4;
        ctx.fillStyle = tall ? "rgba(255,255,255,0.95)" : "rgba(255,255,255,0.55)";
        const x = i * (BAR_W + BAR_GAP);
        ctx.fillRect(x, midY - h / 2, BAR_W, h);
      }
    };
    draw();
    return () => cancelAnimationFrame(raf);
  }, [levelRef]);

  return <canvas ref={canvasRef} className="voice-wave" aria-hidden="true" />;
}
