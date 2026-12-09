import { DISC, PALETTE, shade } from "./look.ts";
import type { Painter, Scene } from "./painter.ts";

const LID_TILT = (-6 * Math.PI) / 180;
const POINTS = 96;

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

export function flat(ctx: CanvasRenderingContext2D): Painter {
  let halo = haloSprite(1);
  let spinAngle = 0;
  let tau = 0;
  let lastT: number | null = null;

  return {
    resize(width, height) {
      halo = haloSprite(DISC * Math.min(width, height));
    },

    draw(scene: Scene) {
      const { look, width, height } = scene;
      const dt = lastT === null ? 0 : scene.t - lastT;
      lastT = scene.t;
      spinAngle = (spinAngle + look.spin * dt) % (2 * Math.PI);
      tau += look.breath * dt;
      const r = DISC * Math.min(width, height);
      const cx = width / 2;
      const cy = height / 2;
      const k = look.brightness;
      const pulse = look.levelGain * scene.level;

      ctx.clearRect(0, 0, width, height);

      ctx.globalAlpha = Math.min(1, look.halo * k);
      const size = halo.width * (1 + 0.08 * pulse);
      ctx.drawImage(halo, cx - size / 2, cy - size / 2, size, size);

      ctx.globalAlpha = Math.min(1, 0.75 + 0.25 * pulse);
      ctx.strokeStyle = shade(PALETTE.rim, k);
      ctx.lineWidth = 0.015 * r * (1 + 2 * pulse);
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, 2 * Math.PI);
      ctx.stroke();
      ctx.globalAlpha = 1;

      ctx.fillStyle = shade(PALETTE.disc, k);
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, 2 * Math.PI);
      ctx.fill();

      const amp = Math.min(1, look.breath);
      ctx.fillStyle = shade(PALETTE.shell, k);
      ctx.beginPath();
      for (let i = 0; i < POINTS; i++) {
        const theta = (2 * Math.PI * i) / POINTS;
        const radius =
          r *
          (0.86 +
            amp *
              (0.04 * Math.sin(3 * theta + 0.6 * tau) +
                0.02 * Math.sin(4 * theta - 0.4 * tau + 0.9)));
        const x = cx + radius * Math.cos(theta + spinAngle);
        const y = cy + radius * Math.sin(theta + spinAngle);
        if (i === 0) {
          ctx.moveTo(x, y);
        } else {
          ctx.lineTo(x, y);
        }
      }
      ctx.closePath();
      ctx.fill();

      const bx = cx - 0.03 * r;
      const by = cy + 0.18 * r;
      const bowl = 0.5 * r;
      const open = look.lid + 0.25 * pulse;
      ctx.save();
      ctx.beginPath();
      ctx.arc(bx, by, bowl, 0, 2 * Math.PI);
      ctx.clip();
      ctx.translate(bx, by + bowl - open * 2 * bowl);
      ctx.rotate(LID_TILT);
      ctx.beginPath();
      ctx.rect(-2 * r, 0, 4 * r, 2 * r);
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clip();

      ctx.fillStyle = shade(PALETTE.sclera, k, look.gray);
      ctx.fillRect(bx - bowl, by - bowl, 2 * bowl, 2 * bowl);

      const px = bx - 0.05 * r;
      const py = by + 0.08 * r;
      ctx.fillStyle = shade(PALETTE.pupil, k, look.gray);
      ctx.beginPath();
      ctx.arc(px, py, 0.16 * r, 0, 2 * Math.PI);
      ctx.fill();

      ctx.fillStyle = shade(PALETTE.glint, k, look.gray);
      ctx.beginPath();
      ctx.arc(px + 0.1 * r, py + 0.08 * r, 0.05 * r, 0, 2 * Math.PI);
      ctx.fill();
      ctx.restore();
    },

    dispose() {
      lastT = null;
    },
  };
}
