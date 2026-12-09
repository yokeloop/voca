import {
  type Eye,
  type EyeState,
  mountEye,
  type Ring,
  type Variant,
} from "./eye/index.ts";
import { type Level, level } from "./level.ts";

type Mode = Variant | "all";
type Source = "mic" | "synthetic" | "zero";

const VARIANTS: [Variant, string][] = [
  ["fairy", "A fairy"],
  ["flat", "B flat"],
  ["shader", "C shader"],
];

const MODES: [Mode, string][] = [...VARIANTS, ["all", "Все рядом"]];

const STATES: [EyeState, string][] = [
  ["offline", "нет связи"],
  ["inactive", "отключено"],
  ["asleep", "спит"],
  ["waiting", "ждёт"],
  ["listening", "слушает"],
  ["thinking", "думает"],
  ["speaking", "говорит"],
];

const SOURCES: [Source, string][] = [
  ["mic", "микрофон"],
  ["synthetic", "синтетика"],
  ["zero", "ноль"],
];

interface Mounted {
  eye: Eye | null;
  caption: HTMLElement;
  label: string;
  frames: number;
}

const zero = () => 0;

function synthetic(): number {
  const t = performance.now() / 1000;
  const value =
    Math.max(0, Math.sin(2 * Math.PI * 4 * t)) *
      (0.6 + 0.4 * Math.sin(2 * Math.PI * 0.3 * t)) +
    0.05 * Math.random();
  return Math.min(1, Math.max(0, value));
}

function button(text: string, onClick: () => void): HTMLButtonElement {
  const element = document.createElement("button");
  element.type = "button";
  element.textContent = text;
  element.addEventListener("click", onClick);
  return element;
}

function checkbox(
  text: string,
  onChange: (checked: boolean) => void,
): HTMLLabelElement {
  const label = document.createElement("label");
  const input = document.createElement("input");
  input.type = "checkbox";
  input.addEventListener("change", () => onChange(input.checked));
  label.append(input, text);
  return label;
}

function row(title: string, ...items: HTMLElement[]): HTMLDivElement {
  const element = document.createElement("div");
  element.className = "row";
  const heading = document.createElement("span");
  heading.className = "title";
  heading.textContent = title;
  element.append(heading, ...items);
  return element;
}

function press(buttons: Map<string, HTMLButtonElement>, key: string): void {
  for (const [name, element] of buttons) {
    element.setAttribute("aria-pressed", String(name === key));
  }
}

const root = document.querySelector<HTMLElement>("#lab");
if (root) {
  let mode: Mode = "fairy";
  let state: EyeState = "waiting";
  const ring: Ring = { hermes: false, pending: 0, micOff: false };
  let source: Source = "synthetic";
  let read: () => number = synthetic;
  let mic: {
    probe: Level;
    track: MediaStreamTrack;
    context: AudioContext;
  } | null = null;
  let mounted: Mounted[] = [];
  let request = 0;

  const scene = document.createElement("div");
  scene.className = "scene";
  const status = document.createElement("span");
  status.className = "status";

  const modeButtons = new Map<string, HTMLButtonElement>();
  const stateButtons = new Map<string, HTMLButtonElement>();
  const pendingButtons = new Map<string, HTMLButtonElement>();
  const sourceButtons = new Map<string, HTMLButtonElement>();

  const apply = () => {
    for (const item of mounted) {
      item.eye?.set(state, ring);
    }
  };

  const feed = () => {
    for (const item of mounted) {
      item.eye?.level(read);
    }
  };

  const releaseMic = () => {
    if (mic) {
      mic.probe.stop();
      mic.track.stop();
      mic.context.close().catch((error) => console.warn("voca.lab", error));
      mic = null;
    }
  };

  const mount = (variant: Variant, label: string): Mounted => {
    const slot = document.createElement("figure");
    slot.className = "slot";
    const cell = document.createElement("div");
    cell.className = "cell";
    const canvas = document.createElement("canvas");
    cell.append(canvas);
    const caption = document.createElement("figcaption");
    caption.textContent = `${label} · к/с: 0`;
    slot.append(cell, caption);
    scene.append(slot);
    const item: Mounted = { eye: null, caption, label, frames: 0 };
    try {
      item.eye = mountEye(canvas, variant, {
        onFrame: () => {
          item.frames++;
          slot.dataset.frames = String(Number(slot.dataset.frames ?? 0) + 1);
        },
      });
    } catch (error) {
      canvas.remove();
      const message = document.createElement("p");
      message.textContent =
        error instanceof Error && error.message === "WebGL недоступен"
          ? "WebGL недоступен в этом браузере"
          : String(error);
      cell.append(message);
      caption.textContent = label;
    }
    return item;
  };

  const rebuild = () => {
    for (const item of mounted) {
      item.eye?.stop();
    }
    scene.replaceChildren();
    scene.classList.toggle("single", mode !== "all");
    const chosen =
      mode === "all" ? VARIANTS : VARIANTS.filter(([name]) => name === mode);
    mounted = chosen.map(([variant, label]) => mount(variant, label));
    apply();
    feed();
  };

  const drop = (stream: MediaStream | null, context: AudioContext | null) => {
    for (const track of stream?.getTracks() ?? []) {
      track.stop();
    }
    context?.close().catch((error) => console.warn("voca.lab", error));
  };

  const choose = async (next: Source) => {
    const token = ++request;
    if (next === "mic") {
      let stream: MediaStream | null = null;
      let context: AudioContext | null = null;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: true,
        });
        const track = stream.getAudioTracks()[0];
        if (!track) {
          throw new Error("нет звуковой дорожки");
        }
        context = new AudioContext();
        await context.resume();
        if (token !== request) {
          drop(stream, context);
          return;
        }
        const probe = level(context, track);
        releaseMic();
        mic = { probe, track, context };
        read = () => probe.read();
        status.textContent = "микрофон включён";
      } catch (error) {
        drop(stream, context);
        if (token === request) {
          status.textContent = `микрофон недоступен: ${error instanceof Error ? error.name : String(error)}`;
        }
        return;
      }
    } else {
      releaseMic();
      read = next === "zero" ? zero : synthetic;
      status.textContent = "";
    }
    source = next;
    press(sourceButtons, source);
    feed();
  };

  for (const [name, text] of MODES) {
    modeButtons.set(
      name,
      button(text, () => {
        mode = name;
        press(modeButtons, mode);
        rebuild();
      }),
    );
  }
  for (const [name, text] of STATES) {
    stateButtons.set(
      name,
      button(text, () => {
        state = name;
        press(stateButtons, state);
        apply();
      }),
    );
  }
  for (const count of [0, 1, 3]) {
    pendingButtons.set(
      String(count),
      button(`запросов: ${count}`, () => {
        ring.pending = count;
        press(pendingButtons, String(count));
        apply();
      }),
    );
  }
  for (const [name, text] of SOURCES) {
    sourceButtons.set(
      name,
      button(text, () => {
        void choose(name);
      }),
    );
  }

  const controls = document.createElement("section");
  controls.className = "controls";
  controls.append(
    row("Вариант", ...modeButtons.values()),
    row("Состояние", ...stateButtons.values()),
    row(
      "Кольцо",
      checkbox("Hermes", (checked) => {
        ring.hermes = checked;
        apply();
      }),
      ...pendingButtons.values(),
      checkbox("микрофон выключен", (checked) => {
        ring.micOff = checked;
        apply();
      }),
    ),
    row("Уровень", ...sourceButtons.values(), status),
  );
  root.append(controls, scene);

  press(modeButtons, mode);
  press(stateButtons, state);
  press(pendingButtons, "0");
  press(sourceButtons, source);
  rebuild();

  setInterval(() => {
    for (const item of mounted) {
      if (item.eye) {
        item.caption.textContent = `${item.label} · к/с: ${item.frames}`;
        item.frames = 0;
      }
    }
  }, 1000);

  addEventListener("pagehide", releaseMic);
}
