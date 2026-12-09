import { DISC, PALETTE, shade } from "./look.ts";
import type { Painter, Scene } from "./painter.ts";

const BREATH_PERIOD = 2 * Math.PI;

function haloSprite(r: number): HTMLCanvasElement {
  const sprite = document.createElement("canvas");
  const size = Math.ceil(2.3 * r);
  sprite.width = size;
  sprite.height = size;
  const c = sprite.getContext("2d");
  if (c) {
    const gradient = c.createRadialGradient(
      size / 2,
      size / 2,
      0.95 * r,
      size / 2,
      size / 2,
      1.15 * r,
    );
    gradient.addColorStop(0, `${PALETTE.halo}e6`);
    gradient.addColorStop(1, `${PALETTE.halo}00`);
    c.fillStyle = gradient;
    c.fillRect(0, 0, size, size);
  }
  return sprite;
}

function mutedSprite(sprite: HTMLCanvasElement): HTMLCanvasElement {
  const muted = document.createElement("canvas");
  muted.width = sprite.width;
  muted.height = sprite.height;
  const c = muted.getContext("2d");
  if (!c) {
    return sprite;
  }
  c.drawImage(sprite, 0, 0);
  if (typeof c.createConicGradient === "function") {
    const mask = c.createConicGradient(0, muted.width / 2, muted.height / 2);
    mask.addColorStop(0, "rgba(0, 0, 0, 1)");
    mask.addColorStop(0.09, "rgba(0, 0, 0, 1)");
    mask.addColorStop(0.16, "rgba(0, 0, 0, 0.1)");
    mask.addColorStop(0.34, "rgba(0, 0, 0, 0.1)");
    mask.addColorStop(0.41, "rgba(0, 0, 0, 1)");
    mask.addColorStop(1, "rgba(0, 0, 0, 1)");
    c.globalCompositeOperation = "destination-in";
    c.fillStyle = mask;
    c.fillRect(0, 0, muted.width, muted.height);
  }
  return muted;
}

function scanPattern(ctx: CanvasRenderingContext2D): CanvasPattern | null {
  const tile = document.createElement("canvas");
  tile.width = 1;
  tile.height = 4;
  const c = tile.getContext("2d");
  if (!c) {
    return null;
  }
  c.fillStyle = "rgba(255, 255, 255, 0.06)";
  c.fillRect(0, 0, 1, 1);
  return ctx.createPattern(tile, "repeat");
}

export function fairy(ctx: CanvasRenderingContext2D): Painter {
  const buffer = document.createElement("canvas");
  const b = buffer.getContext("2d");
  if (!b) {
    throw new Error("Canvas 2D недоступен");
  }
  let scan: CanvasPattern | null = null;
  let halo = haloSprite(1);
  let haloMuted = halo;
  let spinAngle = 0;
  let tau = 0;
  let lastT: number | null = null;

  return {
    resize(width, height) {
      buffer.width = width;
      buffer.height = height;
      scan = scanPattern(b);
      halo = haloSprite(DISC * Math.min(width, height));
      haloMuted = mutedSprite(halo);
    },

    draw(scene: Scene) {
      const { look, width, height } = scene;
      const dt = lastT === null ? 0 : scene.t - lastT;
      lastT = scene.t;
      spinAngle = (spinAngle + look.spin * dt) % (2 * Math.PI);
      tau = (tau + look.breath * dt) % BREATH_PERIOD;
      const r = DISC * Math.min(width, height);
      const cx = width / 2;
      const cy = height / 2;
      const k = look.brightness;
      const pulse = look.levelGain * scene.level;

      b.globalAlpha = 1;
      const background = b.createLinearGradient(0, 0, 0, height);
      background.addColorStop(0, shade(PALETTE.background, k, look.gray));
      background.addColorStop(1, shade(PALETTE.backgroundLow, k, look.gray));
      b.fillStyle = background;
      b.fillRect(0, 0, width, height);
      if (scan) {
        b.fillStyle = scan;
        b.fillRect(0, 0, width, height);
      }

      const flicker = scene.glitch ? 0.6 + 0.8 * Math.random() : 1;
      b.globalAlpha = Math.min(
        1,
        look.halo * k * (1 + 0.15 * Math.sin(tau)) * flicker,
      );
      const scale = 1 + 0.08 * pulse;
      const size = halo.width * scale;
      b.drawImage(
        scene.micOff ? haloMuted : halo,
        cx - size / 2,
        cy - size / 2,
        size,
        size,
      );

      b.globalAlpha = Math.min(1, 0.75 + 0.25 * pulse);
      b.strokeStyle = shade(PALETTE.rim, k, look.gray);
      b.lineWidth = 0.015 * r * (1 + 2 * pulse);
      b.beginPath();
      if (scene.micOff) {
        b.arc(cx, cy, r, (3 * Math.PI) / 4, Math.PI / 4);
      } else {
        b.arc(cx, cy, r, 0, 2 * Math.PI);
      }
      b.stroke();
      b.globalAlpha = 1;

      b.fillStyle = shade(PALETTE.disc, k, look.gray);
      b.beginPath();
      b.arc(cx, cy, r, 0, 2 * Math.PI);
      b.fill();

      b.fillStyle = shade(PALETTE.shell, k, look.gray);
      b.beginPath();
      b.arc(cx, cy, 0.78 * r, 0, 2 * Math.PI);
      b.fill();
      for (let i = 0; i < 4; i++) {
        b.translate(cx, cy);
        b.rotate(Math.PI / 4 + (i * Math.PI) / 2 + spinAngle);
        b.beginPath();
        b.moveTo(0.93 * r, 0);
        b.lineTo(0.76 * r, -0.17 * r);
        b.lineTo(0.76 * r, 0.17 * r);
        b.closePath();
        b.fill();
        b.setTransform(1, 0, 0, 1, 0, 0);
      }

      const bowl = 0.65 * r;
      const open = look.lid + look.lidBreath * Math.sin(tau);
      b.fillStyle = shade(PALETTE.disc, k, look.gray);
      b.beginPath();
      b.arc(cx, cy, bowl, 0, 2 * Math.PI);
      b.fill();
      b.save();
      b.beginPath();
      b.arc(cx, cy, bowl, 0, 2 * Math.PI);
      b.clip();
      b.translate(cx, cy);
      b.rotate(scene.tilt);
      b.beginPath();
      b.rect(-r, bowl - open * 1.3 * r, 2 * r, 2 * r);
      b.setTransform(1, 0, 0, 1, 0, 0);
      b.clip();

      b.fillStyle = shade(PALETTE.sclera, k, look.gray);
      b.beginPath();
      b.arc(cx, cy, bowl, 0, 2 * Math.PI);
      b.fill();

      const t = scene.t;
      const nx =
        0.6 * Math.sin(2 * Math.PI * 0.16 * t) +
        0.4 * Math.sin(2 * Math.PI * 0.35 * t + 1.3);
      const ny =
        0.6 * Math.sin(2 * Math.PI * 0.14 * t + 0.7) +
        0.4 * Math.sin(2 * Math.PI * 0.3 * t + 2.1);
      const s =
        (1 + 0.06 * look.irisPulse * Math.sin(2 * Math.PI * 2 * scene.t)) *
        (1 + 0.1 * pulse);
      let dx =
        look.gaze * Math.sin((2 * Math.PI * t) / 2.5) +
        look.sweep * Math.sin((2 * Math.PI * t) / 3.5) +
        look.lookX +
        look.jitter * nx;
      let dy = look.lookY + look.jitter * ny;
      const reach = Math.max(0, 0.62 - 0.46 * s);
      const shift = Math.hypot(dx, dy);
      if (shift > reach) {
        dx *= reach / shift;
        dy *= reach / shift;
      }
      const gx = cx + r * dx;
      const gy = cy + r * dy;
      b.fillStyle = shade(PALETTE.iris, k, look.gray);
      b.beginPath();
      b.arc(gx, gy, 0.46 * r * s, 0, 2 * Math.PI);
      b.fill();
      b.fillStyle = shade(PALETTE.pupil, k, look.gray);
      b.beginPath();
      b.arc(gx, gy, 0.3 * r * s, 0, 2 * Math.PI);
      b.fill();

      b.fillStyle = shade(PALETTE.glint, k, look.gray);
      b.beginPath();
      b.arc(gx + 0.15 * r, gy + 0.22 * r, 0.15 * r, 0, 2 * Math.PI);
      b.fill();
      b.restore();

      if (open > 0.01 && open < 0.99) {
        b.save();
        b.beginPath();
        b.arc(cx, cy, bowl, 0, 2 * Math.PI);
        b.clip();
        b.translate(cx, cy);
        b.rotate(scene.tilt);
        b.strokeStyle = shade(PALETTE.rim, k, look.gray);
        b.lineWidth = 0.02 * r;
        b.beginPath();
        b.moveTo(-r, bowl - open * 1.3 * r);
        b.lineTo(r, bowl - open * 1.3 * r);
        b.stroke();
        b.restore();
      }

      ctx.drawImage(buffer, 0, 0);
      if (scene.glitch) {
        const bands = 3 + Math.floor(Math.random() * 4);
        for (let i = 0; i < bands; i++) {
          const y = Math.floor(Math.random() * (height - 1));
          const h = Math.min(
            height - y,
            Math.max(1, Math.floor((0.02 + 0.1 * Math.random()) * height)),
          );
          const dx = (Math.random() * 2 - 1) * 0.04 * width;
          ctx.drawImage(buffer, 0, y, width, h, dx, y, width, h);
        }
      }
    },

    dispose() {
      buffer.width = 0;
      buffer.height = 0;
      scan = null;
    },
  };
}
