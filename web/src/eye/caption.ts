import { DISC, PALETTE } from "./look.ts";

export function drawCaption(
  ctx: CanvasRenderingContext2D,
  text: string,
  alpha: number,
  offset: number,
  width: number,
  height: number,
): number {
  const r = DISC * Math.min(width, height);
  const cx = width / 2;
  const cy = height / 2;
  const top = cy + 1.32 * r;
  const left = 0.04 * width;
  const span = 0.92 * width;
  ctx.save();
  ctx.beginPath();
  ctx.rect(left, top, span, height - top);
  ctx.clip();
  ctx.globalAlpha = alpha;
  ctx.fillStyle = PALETTE.iris;
  ctx.font = `${0.11 * r}px system-ui, sans-serif`;
  ctx.textBaseline = "middle";
  const y = (top + height) / 2;
  const textWidth = ctx.measureText(text).width;
  if (textWidth <= span) {
    ctx.textAlign = "center";
    ctx.fillText(text, cx, y);
  } else {
    ctx.textAlign = "left";
    ctx.fillText(text, left - offset, y);
  }
  ctx.restore();
  return Math.max(0, textWidth - span);
}
