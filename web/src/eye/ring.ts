import { DISC, PALETTE, type Ring } from "./look.ts";

const ARC = Math.PI / 3;
const TICK = 0.1;
const TICK_GAP = 0.07;

export function drawRing(
  ctx: CanvasRenderingContext2D,
  ring: Ring,
  t: number,
  width: number,
  height: number,
): void {
  const r = DISC * Math.min(width, height);
  const cx = width / 2;
  const cy = height / 2;
  const radius = 1.28 * r;
  ctx.save();
  ctx.lineWidth = 0.035 * r;
  ctx.lineCap = "round";
  if (ring.hermes) {
    const angle = (2 * Math.PI * t) / 2;
    ctx.strokeStyle = PALETTE.hermes;
    ctx.beginPath();
    ctx.arc(cx, cy, radius, angle, angle + ARC);
    ctx.stroke();
  }
  if (ring.micOff) {
    ctx.save();
    ctx.globalAlpha = 0.45;
    ctx.strokeStyle = PALETTE.rim;
    ctx.lineWidth = 0.015 * r;
    ctx.lineCap = "butt";
    ctx.setLineDash([0.04 * r, 0.035 * r]);
    ctx.beginPath();
    ctx.arc(cx, cy, r, Math.PI / 4, (3 * Math.PI) / 4);
    ctx.stroke();
    ctx.restore();
  }
  if (ring.pending > 0) {
    const count = Math.min(3, ring.pending);
    let alpha = 0.65 + 0.35 * Math.sin((2 * Math.PI * t) / 1.5);
    if (ring.pending > 3 && Math.sin(2 * Math.PI * 2 * t) < 0) {
      alpha *= 0.2;
    }
    ctx.globalAlpha = alpha;
    ctx.strokeStyle = PALETTE.iris;
    ctx.shadowColor = PALETTE.iris;
    ctx.shadowBlur = 0.08 * r;
    let angle = -Math.PI / 4 - (count * TICK + (count - 1) * TICK_GAP) / 2;
    for (let i = 0; i < count; i++) {
      ctx.beginPath();
      ctx.arc(cx, cy, r, angle, angle + TICK);
      ctx.stroke();
      angle += TICK + TICK_GAP;
    }
  }
  ctx.restore();
}
