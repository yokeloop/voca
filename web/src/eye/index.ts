import { drawCaption } from "./caption.ts";
import { fairy } from "./fairy.ts";
import { frameLoop } from "./frames.ts";
import {
  blend,
  type EyeState,
  LOOKS,
  type Look,
  type Ring,
  reduced,
} from "./look.ts";
import { drawRing } from "./ring.ts";

export type { EyeState, Ring } from "./look.ts";

export interface Eye {
  set(state: EyeState, ring: Ring): void;
  level(read: (() => number) | null): void;
  tuneLid(lid: { close: number; tilt: number } | null): void;
  caption(text: string | null): void;
  stop(): void;
}

const SETTLE_MS = 1500;
const SETTLE_FPS = 30;

const DARK: ReadonlySet<EyeState> = new Set(["asleep", "inactive", "offline"]);

export function mountEye(
  canvas: HTMLCanvasElement,
  options?: { onFrame?: () => void },
): Eye {
  const c = canvas.getContext("2d");
  if (!c) {
    throw new Error("Canvas 2D недоступен");
  }
  const painter = fairy(c);
  const ringCtx = c;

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
  let settleUntil = 0;
  let manual: { close: number; tilt: number } | null = null;
  let captionText = "";
  let captionShown = false;
  let captionAlpha = 0;
  let captionOffset = 0;
  let captionOverflow = 0;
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
    painter.draw({
      t,
      look: manual
        ? { ...current, lid: 1 - manual.close, lidBreath: 0 }
        : current,
      level,
      glitch,
      width,
      height,
      tilt: manual ? (manual.tilt * Math.PI) / 180 : 0,
    });
    if (state !== "offline" && state !== "inactive") {
      drawRing(ringCtx, ring, t, width, height);
      captionAlpha +=
        ((captionShown ? 1 : 0) - captionAlpha) *
        (1 - Math.exp(-dt / (captionShown ? 0.15 : 0.3)));
      captionOffset +=
        (captionOverflow - captionOffset) * (1 - Math.exp(-dt / 0.3));
      if (captionAlpha > 0.01) {
        captionOverflow = drawCaption(
          ringCtx,
          captionText,
          captionAlpha,
          captionOffset,
          width,
          height,
        );
      }
    } else {
      captionShown = false;
      captionAlpha = 0;
    }
    if (!captionShown && captionAlpha <= 0.01) {
      captionText = "";
      captionOffset = 0;
    }
    options?.onFrame?.();
    loop.setFps(
      now < settleUntil || captionShown || captionAlpha > 0.01
        ? SETTLE_FPS
        : current.fps,
    );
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
    painter.resize(w, h);
  });
  observer.observe(canvas);

  return {
    set(next, marks) {
      if (next !== state) {
        settleUntil = performance.now() + SETTLE_MS;
      }
      if (!calm && next !== state) {
        if (DARK.has(state) && !DARK.has(next)) {
          glitchFrames = Math.max(glitchFrames, 2);
        }
      }
      state = next;
      ring = { ...marks };
      loop.setFps(performance.now() < settleUntil ? SETTLE_FPS : target().fps);
    },
    level(next) {
      read = next;
    },
    tuneLid(lid) {
      manual = lid ? { ...lid } : null;
    },
    caption(text) {
      if (text === null) {
        captionShown = false;
        return;
      }
      captionText = text;
      captionShown = true;
      loop.setFps(SETTLE_FPS);
    },
    stop() {
      loop.stop();
      observer.disconnect();
      motion.removeEventListener("change", onMotion);
      painter.dispose();
    },
  };
}
