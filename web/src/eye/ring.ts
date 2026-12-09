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
    const x = cx;
    const y = cy + 1.22 * r;
    const u = 0.2 * r;
    ctx.save();
    ctx.globalAlpha = 0.7 + 0.3 * Math.sin((2 * Math.PI * t) / 2);
    ctx.strokeStyle = PALETTE.iris;
    ctx.shadowColor = PALETTE.iris;
    ctx.shadowBlur = 0.05 * r;
    ctx.lineWidth = 0.016 * r;
    ctx.beginPath();
    ctx.moveTo(x - 0.2 * u, y - 0.3 * u);
    ctx.arc(x, y - 0.3 * u, 0.2 * u, Math.PI, 0);
    ctx.lineTo(x + 0.2 * u, y - 0.15 * u);
    ctx.arc(x, y - 0.15 * u, 0.2 * u, 0, Math.PI);
    ctx.closePath();
    ctx.moveTo(x + 0.33 * u, y - 0.15 * u);
    ctx.arc(x, y - 0.15 * u, 0.33 * u, 0, Math.PI);
    ctx.moveTo(x, y + 0.18 * u);
    ctx.lineTo(x, y + 0.38 * u);
    ctx.moveTo(x - 0.18 * u, y + 0.38 * u);
    ctx.lineTo(x + 0.18 * u, y + 0.38 * u);
    ctx.moveTo(x - 0.38 * u, y - 0.5 * u);
    ctx.lineTo(x + 0.38 * u, y + 0.4 * u);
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
