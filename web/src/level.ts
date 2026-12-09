import { FFT_SIZE, levelDb } from "./timing.ts";

export const LEVEL_FLOOR_DB = -60;
export const LEVEL_CEIL_DB = -10;

export interface Level {
  read(): number;
  stop(): void;
}

export function level(context: AudioContext, track: MediaStreamTrack): Level {
  const source = context.createMediaStreamSource(new MediaStream([track]));
  const analyser = context.createAnalyser();
  analyser.fftSize = FFT_SIZE;
  source.connect(analyser);
  const buffer = new Float32Array(FFT_SIZE);
  return {
    read() {
      const db = levelDb(analyser, buffer);
      const value = (db - LEVEL_FLOOR_DB) / (LEVEL_CEIL_DB - LEVEL_FLOOR_DB);
      return Math.min(1, Math.max(0, value));
    },
    stop() {
      source.disconnect();
      analyser.disconnect();
    },
  };
}
