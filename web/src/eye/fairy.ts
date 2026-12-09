import { DISC, PALETTE, shade } from "./look.ts";
import type { Painter, Scene } from "./painter.ts";

const IRIS_LIGHT = "#cdd7fa";
const LID_TILT = (-6 * Math.PI) / 180;
const POINTS = 240;
const BREATH_PERIOD = 20 * Math.PI;
const LID_SCALE = 1.5;
const TEETH: [number, number, number, number, number, number][] = [
  [0.0, 0.13, 0.24, 0.12, 0.7, 0.0],
  [1.1, 0.08, 0.16, 0.1, 0.5, 1.3],
  [2.15, 0.12, 0.26, 0.11, 0.9, 2.1],
  [3.3, 0.07, 0.14, 0.09, 0.6, 0.4],
  [4.2, 0.11, 0.22, 0.1, 0.8, 2.8],
  [5.25, 0.08, 0.15, 0.1, 0.4, 1.9],
];

function shellRadius(theta: number, tau: number, amp: number): number {
  let radius = 0.8 + amp * 0.015 * Math.sin(3 * theta + 0.4 * tau);
  for (const [center, height, left, right, speed, phase] of TEETH) {
    const d =
      ((((theta - center + Math.PI) % (2 * Math.PI)) + 2 * Math.PI) %
        (2 * Math.PI)) -
      Math.PI;
    const k = Math.max(0, 1 - Math.abs(d) / (d < 0 ? left : right));
    radius +=
      height * (0.7 + 0.3 * amp * Math.sin(speed * tau + phase)) * k ** 1.6;
  }
  return radius;
}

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
  let spinAngle = 0;
  let tau = 0;
  let lastT: number | null = null;

  return {
    resize(width, height) {
      buffer.width = width;
      buffer.height = height;
      scan = scanPattern(b);
      halo = haloSprite(DISC * Math.min(width, height));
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
      b.fillStyle = shade(PALETTE.background, k);
      b.fillRect(0, 0, width, height);
      if (scan) {
        b.fillStyle = scan;
        b.fillRect(0, 0, width, height);
      }

      const flicker = scene.glitch ? 0.6 + 0.8 * Math.random() : 1;
      b.globalAlpha = Math.min(1, Math.min(1, look.halo * k) * flicker);
      const scale = 1 + 0.08 * pulse;
      const size = halo.width * scale;
      b.drawImage(halo, cx - size / 2, cy - size / 2, size, size);

      b.globalAlpha = Math.min(1, 0.75 + 0.25 * pulse);
      b.strokeStyle = shade(PALETTE.rim, k);
      b.lineWidth = 0.015 * r * (1 + 2 * pulse);
      b.beginPath();
      b.arc(cx, cy, r, 0, 2 * Math.PI);
      b.stroke();
      b.globalAlpha = 1;

      b.fillStyle = shade(PALETTE.disc, k);
      b.beginPath();
      b.arc(cx, cy, r, 0, 2 * Math.PI);
      b.fill();

      const amp = Math.min(1, look.breath);
      b.fillStyle = shade(PALETTE.shell, k);
      b.beginPath();
      for (let i = 0; i < POINTS; i++) {
        const theta = (2 * Math.PI * i) / POINTS;
        const radius = r * shellRadius(theta, tau, amp);
        const x = cx + radius * Math.cos(theta + spinAngle);
        const y = cy + radius * Math.sin(theta + spinAngle);
        if (i === 0) {
          b.moveTo(x, y);
        } else {
          b.lineTo(x, y);
        }
      }
      b.closePath();
      b.fill();

      const bx = cx - 0.02 * r + 0.01 * r * Math.sin(spinAngle);
      const by = cy + 0.02 * r;
      const bowl = 0.6 * r;
      const open = LID_SCALE * look.lid + 0.25 * pulse;
      b.save();
      b.beginPath();
      b.arc(bx, by, bowl, 0, 2 * Math.PI);
      b.clip();
      b.translate(bx, by + bowl - open * 2 * bowl);
      b.rotate(LID_TILT);
      b.beginPath();
      b.rect(-2 * r, 0, 4 * r, 2 * r);
      b.setTransform(1, 0, 0, 1, 0, 0);
      b.clip();

      b.fillStyle = shade(PALETTE.sclera, k, look.gray);
      b.fillRect(bx - bowl, by - bowl, 2 * bowl, 2 * bowl);

      const ix = bx - 0.04 * r;
      const iy = by;
      const iris =
        1 + 0.06 * look.irisPulse * Math.sin(2 * Math.PI * 2 * scene.t);
      const rings: [string, number][] = [
        [IRIS_LIGHT, 0.44],
        [PALETTE.iris, 0.32],
        [PALETTE.pupil, 0.19],
      ];
      for (const [color, size] of rings) {
        b.fillStyle = shade(color, k, look.gray);
        b.beginPath();
        b.arc(ix, iy, size * r * iris, 0, 2 * Math.PI);
        b.fill();
      }

      b.fillStyle = shade(PALETTE.glint, k, look.gray);
      b.beginPath();
      b.arc(ix + 0.2 * r, iy + 0.17 * r, 0.08 * r, 0, 2 * Math.PI);
      b.fill();
      b.restore();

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
