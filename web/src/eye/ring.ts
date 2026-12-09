import { DISC, PALETTE, type Ring } from "./look.ts";

const ARC = Math.PI / 3;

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
    ctx.strokeStyle = PALETTE.micOff;
    ctx.beginPath();
    ctx.arc(cx, cy, radius, Math.PI / 2 - ARC / 2, Math.PI / 2 + ARC / 2);
    ctx.stroke();
  }
  if (ring.pending > 0) {
    const angle = -Math.PI / 4;
    const x = cx + radius * Math.cos(angle);
    const y = cy + radius * Math.sin(angle);
    ctx.fillStyle = PALETTE.pending;
    ctx.beginPath();
    ctx.arc(x, y, 0.14 * r, 0, 2 * Math.PI);
    ctx.fill();
    ctx.fillStyle = PALETTE.background;
    ctx.font = `bold ${0.16 * r}px system-ui`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(ring.pending > 9 ? "9+" : String(ring.pending), x, y);
  }
  ctx.restore();
}
