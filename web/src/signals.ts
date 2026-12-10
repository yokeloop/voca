export type Signal = "listen" | "end" | "micOn" | "micOff" | "event" | "error";

interface Note {
  at: number;
  freq: number;
  duration: number;
  type: OscillatorType;
}

const SIGNAL_GAIN = 0.12;
const SIGNALS_KEY = "voca-signals";

const SIGNALS: Record<Signal, Note[]> = {
  listen: [
    { at: 0, freq: 660, duration: 0.09, type: "sine" },
    { at: 0.1, freq: 990, duration: 0.12, type: "sine" },
  ],
  end: [
    { at: 0, freq: 990, duration: 0.09, type: "sine" },
    { at: 0.1, freq: 660, duration: 0.12, type: "sine" },
  ],
  micOn: [{ at: 0, freq: 1320, duration: 0.04, type: "sine" }],
  micOff: [{ at: 0, freq: 520, duration: 0.04, type: "sine" }],
  event: [
    { at: 0, freq: 880, duration: 0.07, type: "triangle" },
    { at: 0.13, freq: 880, duration: 0.07, type: "triangle" },
  ],
  error: [{ at: 0, freq: 220, duration: 0.28, type: "triangle" }],
};

let audio: AudioContext | undefined;

export function audioContext(): AudioContext | undefined {
  return audio;
}

export function unlockSignals(): void {
  if (audio === undefined) {
    audio = new AudioContext();
  }
  void audio.resume();
}

export function signalsEnabled(): boolean {
  return localStorage.getItem(SIGNALS_KEY) !== "off";
}

export function setSignalsEnabled(on: boolean): void {
  localStorage.setItem(SIGNALS_KEY, on ? "on" : "off");
}

export function playSignal(signal: Signal): void {
  if (!signalsEnabled()) {
    return;
  }
  if (audio === undefined || audio.state !== "running") {
    return;
  }
  for (const note of SIGNALS[signal]) {
    const t = audio.currentTime + note.at;
    const oscillator = audio.createOscillator();
    oscillator.type = note.type;
    oscillator.frequency.value = note.freq;
    const gain = audio.createGain();
    gain.gain.setValueAtTime(0.0001, t);
    gain.gain.exponentialRampToValueAtTime(SIGNAL_GAIN, t + 0.01);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + note.duration);
    oscillator.connect(gain);
    gain.connect(audio.destination);
    oscillator.start(t);
    oscillator.stop(t + note.duration);
  }
}
