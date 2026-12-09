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
  background: "#001963",
  backgroundLow: "#00447a",
  halo: "#156abe",
  rim: "#2179c7",
  disc: "#003279",
  shell: "#002968",
  sclera: "#ebe0dc",
  iris: "#97b4dc",
  pupil: "#003c87",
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
  lidBreath: number;
  irisPulse: number;
  gray: number;
  glitch: number;
  fps: number;
  levelGain: number;
  gaze: number;
  jitter: number;
  lookX: number;
  lookY: number;
  sweep: number;
}

export const LOOKS: Record<EyeState, Look> = {
  waiting: {
    brightness: 1,
    halo: 1,
    spin: Math.PI / 6,
    breath: 1,
    lid: 1,
    lidBreath: 0,
    irisPulse: 0,
    gray: 0,
    glitch: 0.1,
    fps: 30,
    levelGain: 0,
    gaze: 0,
    jitter: 0,
    lookX: 0,
    lookY: 0,
    sweep: 0,
  },
  listening: {
    brightness: 1,
    halo: 1.3,
    spin: Math.PI / 4,
    breath: 1.3,
    lid: 1,
    lidBreath: 0,
    irisPulse: 0,
    gray: 0,
    glitch: 0.1,
    fps: 30,
    levelGain: 0,
    gaze: 0,
    jitter: 0,
    lookX: 0,
    lookY: 0,
    sweep: 0,
  },
  thinking: {
    brightness: 1,
    halo: 1.1,
    spin: (2 * Math.PI) / 3,
    breath: 1.5,
    lid: 1,
    lidBreath: 0,
    irisPulse: 1,
    gray: 0,
    glitch: 0.1,
    fps: 30,
    levelGain: 0,
    gaze: 0,
    jitter: 0,
    lookX: 0,
    lookY: -0.06,
    sweep: 0.07,
  },
  speaking: {
    brightness: 1,
    halo: 1.1,
    spin: Math.PI / 5,
    breath: 1,
    lid: 1,
    lidBreath: 0,
    irisPulse: 0,
    gray: 0,
    glitch: 0.1,
    fps: 30,
    levelGain: 1,
    gaze: 0,
    jitter: 0.045,
    lookX: 0,
    lookY: 0,
    sweep: 0,
  },
  asleep: {
    brightness: 0.5,
    halo: 0.5,
    spin: Math.PI / 48,
    breath: Math.PI / 3.25,
    lid: 0.09,
    lidBreath: 0.05,
    irisPulse: 0,
    gray: 0,
    glitch: 0,
    fps: 20,
    levelGain: 0,
    gaze: 0,
    jitter: 0,
    lookX: 0,
    lookY: 0,
    sweep: 0,
  },
  inactive: {
    brightness: 0.5,
    halo: 0,
    spin: 0,
    breath: 0,
    lid: 0,
    lidBreath: 0,
    irisPulse: 0,
    gray: 1,
    glitch: 0,
    fps: 5,
    levelGain: 0,
    gaze: 0,
    jitter: 0,
    lookX: 0,
    lookY: 0,
    sweep: 0,
  },
  offline: {
    brightness: 0.6,
    halo: 1,
    spin: Math.PI / 24,
    breath: 0.3,
    lid: 1,
    lidBreath: 0,
    irisPulse: 0,
    gray: 0,
    glitch: 1,
    fps: 30,
    levelGain: 0,
    gaze: 0.08,
    jitter: 0,
    lookX: 0,
    lookY: 0,
    sweep: 0,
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
    lidBreath: mix(from.lidBreath, to.lidBreath, k),
    irisPulse: mix(from.irisPulse, to.irisPulse, k),
    gray: mix(from.gray, to.gray, k),
    glitch: mix(from.glitch, to.glitch, k),
    fps: to.fps,
    levelGain: mix(from.levelGain, to.levelGain, k),
    gaze: mix(from.gaze, to.gaze, k),
    jitter: mix(from.jitter, to.jitter, k),
    lookX: mix(from.lookX, to.lookX, k),
    lookY: mix(from.lookY, to.lookY, k),
    sweep: mix(from.sweep, to.sweep, k),
  };
}

export function reduced(look: Look): Look {
  return {
    ...look,
    spin: look.spin * 0.25,
    breath: look.breath * 0.25,
    lidBreath: look.lidBreath * 0.25,
    irisPulse: 0,
    glitch: 0,
    gaze: look.gaze * 0.25,
    jitter: look.jitter * 0.25,
    sweep: look.sweep * 0.25,
  };
}

function channels(hex: string): [number, number, number] {
  const value = Number.parseInt(hex.slice(1), 16);
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255];
}

export function shade(hex: string, k: number, gray = 0): string {
  const color = channels(hex);
  const luma = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2];
  const [r, g, b] = color.map((c) =>
    Math.round(Math.min(255, Math.max(0, mix(c, luma, gray) * k))),
  );
  return `rgb(${r}, ${g}, ${b})`;
}
