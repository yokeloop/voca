export type EyeState =
  | "offline"
  | "inactive"
  | "asleep"
  | "waiting"
  | "listening"
  | "thinking"
  | "speaking";

export interface Ring {
  hermes: boolean;
  pending: number;
  micOff: boolean;
}

export const DISC = 0.36;

export const PALETTE = {
  background: "#122861",
  halo: "#5879f6",
  rim: "#8691c3",
  disc: "#283ceb",
  shell: "#0d1970",
  sclera: "#e6ddeb",
  iris: "#abbcf6",
  pupil: "#3149a6",
  glint: "#ecebf0",
  hermes: "#abbcf6",
  pending: "#ffb547",
  micOff: "#ff4d5e",
  scleraGray: "#7d7a85",
};

export interface Look {
  brightness: number;
  halo: number;
  spin: number;
  breath: number;
  lid: number;
  irisPulse: number;
  gray: number;
  glitch: number;
  fps: number;
  levelGain: number;
}

export const LOOKS: Record<EyeState, Look> = {
  waiting: {
    brightness: 1,
    halo: 1,
    spin: Math.PI / 6,
    breath: 1,
    lid: 0.33,
    irisPulse: 0,
    gray: 0,
    glitch: 0.1,
    fps: 30,
    levelGain: 0,
  },
  listening: {
    brightness: 1,
    halo: 1.3,
    spin: Math.PI / 4,
    breath: 1.3,
    lid: 0.4,
    irisPulse: 0,
    gray: 0,
    glitch: 0.1,
    fps: 30,
    levelGain: 0,
  },
  thinking: {
    brightness: 1,
    halo: 1.1,
    spin: (2 * Math.PI) / 3,
    breath: 1.5,
    lid: 0.33,
    irisPulse: 1,
    gray: 0,
    glitch: 0.1,
    fps: 30,
    levelGain: 0,
  },
  speaking: {
    brightness: 1,
    halo: 1.1,
    spin: Math.PI / 5,
    breath: 1,
    lid: 0.33,
    irisPulse: 0,
    gray: 0,
    glitch: 0.1,
    fps: 30,
    levelGain: 1,
  },
  asleep: {
    brightness: 0.25,
    halo: 0.15,
    spin: Math.PI / 24,
    breath: 0.3,
    lid: 0.06,
    irisPulse: 0,
    gray: 0.3,
    glitch: 0,
    fps: 10,
    levelGain: 0,
  },
  inactive: {
    brightness: 0.25,
    halo: 0.05,
    spin: 0.02,
    breath: 0.05,
    lid: 0.2,
    irisPulse: 0,
    gray: 1,
    glitch: 0,
    fps: 10,
    levelGain: 0,
  },
  offline: {
    brightness: 0.3,
    halo: 0.2,
    spin: Math.PI / 24,
    breath: 0.3,
    lid: 0.25,
    irisPulse: 0,
    gray: 0.5,
    glitch: 0.5,
    fps: 10,
    levelGain: 0,
  },
};

function mix(a: number, b: number, k: number): number {
  return a + (b - a) * k;
}

export function blend(from: Look, to: Look, k: number): Look {
  return {
    brightness: mix(from.brightness, to.brightness, k),
    halo: mix(from.halo, to.halo, k),
    spin: mix(from.spin, to.spin, k),
    breath: mix(from.breath, to.breath, k),
    lid: mix(from.lid, to.lid, k),
    irisPulse: mix(from.irisPulse, to.irisPulse, k),
    gray: mix(from.gray, to.gray, k),
    glitch: mix(from.glitch, to.glitch, k),
    fps: to.fps,
    levelGain: mix(from.levelGain, to.levelGain, k),
  };
}

export function reduced(look: Look): Look {
  return {
    ...look,
    spin: look.spin * 0.25,
    breath: look.breath * 0.25,
    irisPulse: 0,
    glitch: 0,
  };
}

function channels(hex: string): [number, number, number] {
  const value = Number.parseInt(hex.slice(1), 16);
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255];
}

export function shade(
  hex: string,
  k: number,
  gray = 0,
  grayHex = PALETTE.scleraGray,
): string {
  const color = channels(hex);
  const base = channels(grayHex);
  const [r, g, b] = color.map((c, i) =>
    Math.round(Math.min(255, Math.max(0, mix(c, base[i], gray) * k))),
  );
  return `rgb(${r}, ${g}, ${b})`;
}
