import type { Look } from "./look.ts";

export interface Scene {
  t: number;
  look: Look;
  level: number;
  glitch: number;
  width: number;
  height: number;
  tilt: number;
  micOff: boolean;
}

export interface Painter {
  resize(width: number, height: number): void;
  draw(scene: Scene): void;
  dispose(): void;
}
