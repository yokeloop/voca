import { fairy } from "./fairy.ts";
import { flat } from "./flat.ts";
import { frameLoop } from "./frames.ts";
import {
  blend,
  type EyeState,
  LOOKS,
  type Look,
  type Ring,
  reduced,
} from "./look.ts";
import type { Painter } from "./painter.ts";
import { drawRing } from "./ring.ts";
import { shader } from "./shader.ts";

export type { EyeState, Ring } from "./look.ts";

export type Variant = "fairy" | "flat" | "shader";

export interface Eye {
  set(state: EyeState, ring: Ring): void;
  level(read: () => number): void;
  stop(): void;
}

const DARK: ReadonlySet<EyeState> = new Set(["asleep", "inactive", "offline"]);

export function mountEye(
  canvas: HTMLCanvasElement,
  variant: Variant,
  options?: { onFrame?: () => void },
): Eye {
  let painter: Painter;
  let ringCtx: CanvasRenderingContext2D;
  let layer: HTMLCanvasElement | null = null;
  if (variant === "shader") {
    painter = shader(canvas);
    layer = document.createElement("canvas");
    layer.style.cssText =
      "position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none";
    const c = layer.getContext("2d");
    if (!c) {
      painter.dispose();
      throw new Error("Canvas 2D недоступен");
    }
    canvas.after(layer);
    ringCtx = c;
  } else {
    const c = canvas.getContext("2d");
    if (!c) {
      throw new Error("Canvas 2D недоступен");
    }
    painter = variant === "fairy" ? fairy(c) : flat(c);
    ringCtx = c;
  }

  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  let calm = motion.matches;
  let state: EyeState = "waiting";
  let ring: Ring = { hermes: false, pending: 0, micOff: false };
  let read: (() => number) | null = null;
  let level = 0;
  let glitchFrames = 0;
  let width = 0;
  let height = 0;
  let last: number | null = null;
  const start = performance.now();

  const target = (): Look => (calm ? reduced(LOOKS[state]) : LOOKS[state]);
  let current = target();

  const loop = frameLoop((now) => {
    if (width === 0 || height === 0) {
      return;
    }
    const dt = last === null ? 0 : (now - last) / 1000;
    last = now;
    const t = (now - start) / 1000;
    current = blend(current, target(), 1 - Math.exp(-dt / 0.3));
    if (read) {
      const v = read();
      level += (v - level) * (v > level ? 0.6 : 0.15);
    } else {
      level = 0;
    }
    if (glitchFrames === 0 && Math.random() < current.glitch * dt) {
      glitchFrames = 1 + Math.floor(Math.random() * 3);
    }
    const glitch = glitchFrames > 0 ? 1 : 0;
    if (glitchFrames > 0) {
      glitchFrames--;
    }
    painter.draw({ t, look: current, level, glitch, width, height });
    if (layer) {
      ringCtx.clearRect(0, 0, width, height);
    }
    drawRing(ringCtx, ring, t, width, height);
    options?.onFrame?.();
  });
  loop.setFps(current.fps);

  const onMotion = () => {
    calm = motion.matches;
  };
  motion.addEventListener("change", onMotion);

  const observer = new ResizeObserver(() => {
    const dpr = Math.min(devicePixelRatio, 2);
    const w = Math.round(canvas.clientWidth * dpr);
    const h = Math.round(canvas.clientHeight * dpr);
    if (w === width && h === height) {
      return;
    }
    width = w;
    height = h;
    canvas.width = w;
    canvas.height = h;
    if (layer) {
      layer.width = w;
      layer.height = h;
    }
    painter.resize(w, h);
  });
  observer.observe(canvas);

  return {
    set(next, marks) {
      if (!calm && next !== state) {
        if (DARK.has(state) && !DARK.has(next)) {
          glitchFrames = Math.max(glitchFrames, 2);
        }
        if (variant === "shader") {
          glitchFrames = Math.max(glitchFrames, 2);
        }
      }
      state = next;
      ring = { ...marks };
      loop.setFps(target().fps);
    },
    level(next) {
      read = next;
    },
    stop() {
      loop.stop();
      observer.disconnect();
      motion.removeEventListener("change", onMotion);
      painter.dispose();
      layer?.remove();
    },
  };
}
