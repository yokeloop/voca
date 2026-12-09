import type { EyeState } from "./eye/index.ts";
import type {
  ActionResult,
  CardsState,
  HistoryItem,
  Mode,
  TaskCard,
  Transcript,
} from "./room";

export type TaskAction = {
  kind: "approve" | "deny" | "cancel";
  card: TaskCard;
};

const STATE_LABELS: Record<EyeState, string> = {
  offline: "нет связи",
  inactive: "отключено",
  asleep: "спит",
  waiting: "жду обращения",
  listening: "слушает",
  thinking: "думает",
  speaking: "говорит",
};

let button: HTMLButtonElement;
let activateButton: HTMLButtonElement;
let microphoneButton: HTMLButtonElement;
let microphoneText: HTMLSpanElement;
let meter: HTMLSpanElement;
let status: HTMLParagraphElement;
let components: HTMLParagraphElement;
let errors: HTMLParagraphElement;
let subtitles: HTMLDivElement;
let subtitle: HTMLParagraphElement;
let panel: HTMLElement;
let panelKind: "tasks" | "history" | undefined;
let tasksButton: HTMLButtonElement;
let historyButton: HTMLButtonElement;
let tasks: HTMLOListElement;
let transcript: HTMLOListElement;
let empty: HTMLParagraphElement;
let badge: HTMLSpanElement;
const rows = new Map<string, HTMLLIElement>();
const taskRows = new Map<string, HTMLLIElement>();
let onTaskAction: ((action: TaskAction) => Promise<ActionResult>) | undefined;
let waitButton: HTMLButtonElement;
let allButton: HTMLButtonElement;
let currentMode: Mode | undefined;
let onMode: ((mode: "off" | "wait") => Promise<ActionResult>) | undefined;
let audio: AudioContext | undefined;

export function setTaskActions(
  handler: (action: TaskAction) => Promise<ActionResult>,
): void {
  onTaskAction = handler;
}

export function setModeAction(
  handler: (mode: "off" | "wait") => Promise<ActionResult>,
): void {
  onMode = handler;
}

function modeButton(label: string, target: "off" | "wait"): HTMLButtonElement {
  const element = document.createElement("button");
  element.type = "button";
  element.textContent = label;
  element.addEventListener("click", async () => {
    unlockChime();
    waitButton.disabled = true;
    allButton.disabled = true;
    const result =
      onMode === undefined
        ? { ok: false, error: "нет подключения" }
        : await onMode(target);
    if (!result.ok) {
      setErrorLine(`ошибка: ${result.error}`);
    }
    applyModeButtons();
  });
  return element;
}

function plainButton(label: string): HTMLButtonElement {
  const element = document.createElement("button");
  element.type = "button";
  element.textContent = label;
  return element;
}

export function openPanel(kind: "tasks" | "history" | undefined): void {
  panelKind = kind === panelKind ? undefined : kind;
  panel.hidden = panelKind === undefined;
  tasks.hidden = panelKind !== "tasks";
  transcript.hidden = panelKind !== "history";
  syncEmpty();
  if (panelKind === "history") {
    scrollToBottom();
  }
}

function atBottom(): boolean {
  return panel.scrollHeight - panel.scrollTop - panel.clientHeight < 8;
}

function scrollToBottom(): void {
  panel.scrollTop = panel.scrollHeight;
}

export function render(app: HTMLElement): {
  connect: HTMLButtonElement;
  activate: HTMLButtonElement;
  microphone: HTMLButtonElement;
  canvas: HTMLCanvasElement;
  service: HTMLDetailsElement;
} {
  button = plainButton("");
  activateButton = plainButton("Активировать");
  microphoneButton = plainButton("");
  microphoneText = document.createElement("span");
  meter = document.createElement("span");
  meter.className = "meter";
  microphoneButton.append(microphoneText, meter);
  waitButton = modeButton("Ждать обращения", "wait");
  allButton = modeButton("Слушать всё", "off");
  tasksButton = plainButton("Запросы");
  badge = document.createElement("span");
  badge.className = "badge";
  badge.hidden = true;
  tasksButton.append(badge);
  tasksButton.addEventListener("click", () => openPanel("tasks"));
  historyButton = plainButton("История");
  historyButton.addEventListener("click", () => openPanel("history"));

  const canvas = document.createElement("canvas");
  tasks = document.createElement("ol");
  transcript = document.createElement("ol");
  empty = document.createElement("p");
  empty.className = "empty";
  empty.textContent = "Запросов нет";
  empty.hidden = true;
  const close = plainButton("Закрыть");
  close.addEventListener("click", () => openPanel(undefined));
  panel = document.createElement("section");
  panel.className = "panel";
  panel.hidden = true;
  panel.append(close, tasks, empty, transcript);
  let start: { x: number; y: number } | undefined;
  panel.addEventListener("pointerdown", (event) => {
    start = { x: event.clientX, y: event.clientY };
  });
  panel.addEventListener("pointerup", (event) => {
    if (start === undefined) {
      return;
    }
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    start = undefined;
    if (Math.abs(dx) >= 60 && Math.abs(dx) > Math.abs(dy)) {
      openPanel(undefined);
    }
  });
  panel.addEventListener("pointercancel", () => {
    start = undefined;
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && panelKind !== undefined) {
      openPanel(undefined);
    }
  });
  const eye = document.createElement("div");
  eye.className = "eye";
  eye.append(canvas, panel);

  status = document.createElement("p");
  status.className = "state";
  errors = document.createElement("p");
  errors.className = "error";
  subtitles = document.createElement("div");
  subtitles.className = "subtitles";
  subtitle = document.createElement("p");
  subtitles.append(subtitle);
  const screen = document.createElement("div");
  screen.className = "screen";
  screen.append(eye, status, errors, subtitles);

  const actions = document.createElement("div");
  actions.className = "actions";
  actions.append(
    microphoneButton,
    button,
    activateButton,
    waitButton,
    allButton,
    tasksButton,
    historyButton,
  );

  components = document.createElement("p");
  const summary = document.createElement("summary");
  summary.textContent = "Служебное";
  const service = document.createElement("details");
  service.className = "service";
  service.append(summary, components);

  app.replaceChildren(screen, actions, service);
  setConnected(false);
  setMicrophoneLabel(true);
  setMicrophoneLevel(0);
  setCards(undefined);
  setMode(undefined);
  setActive(undefined);
  clearSubtitle();
  return {
    connect: button,
    activate: activateButton,
    microphone: microphoneButton,
    canvas,
    service,
  };
}

export function setActive(active: boolean | undefined): void {
  const inactive = active === false;
  for (const element of [
    waitButton,
    allButton,
    microphoneButton,
    tasksButton,
    historyButton,
    subtitles,
    components,
  ]) {
    element.hidden = inactive;
  }
  if (inactive) {
    openPanel(undefined);
  }
  activateButton.hidden = !inactive;
}

export function setConnected(connected: boolean): void {
  button.textContent = connected ? "Отключиться" : "Подключиться";
}

export function setMicrophoneLabel(enabled: boolean): void {
  microphoneText.textContent = enabled ? "Микрофон: вкл" : "Микрофон: выкл";
}

export function setMicrophoneLevel(value: number): void {
  meter.style.setProperty("--level", String(value));
}

export function showSubtitle(text: string): void {
  subtitle.textContent = text;
  subtitles.style.visibility = "visible";
}

export function clearSubtitle(): void {
  subtitle.textContent = "";
  subtitles.style.visibility = "hidden";
}

export function setPendingCount(count: number): void {
  badge.textContent = String(count);
  badge.hidden = count === 0;
}

export function setState(text: string): void {
  status.textContent = text;
}

function applyModeButtons(): void {
  waitButton.disabled = currentMode !== "off" && currentMode !== "talk";
  allButton.disabled = currentMode !== "wait" && currentMode !== "talk";
}

export function setMode(mode: Mode | undefined): void {
  currentMode = mode;
  applyModeButtons();
}

export function audioContext(): AudioContext | undefined {
  return audio;
}

export function unlockChime(): void {
  if (audio === undefined) {
    audio = new AudioContext();
  }
  void audio.resume();
}

export function chime(): void {
  if (audio === undefined || audio.state !== "running") {
    return;
  }
  const t = audio.currentTime;
  const oscillator = audio.createOscillator();
  oscillator.type = "sine";
  oscillator.frequency.value = 880;
  const gain = audio.createGain();
  gain.gain.setValueAtTime(0.0001, t);
  gain.gain.exponentialRampToValueAtTime(0.2, t + 0.01);
  gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.15);
  oscillator.connect(gain);
  gain.connect(audio.destination);
  oscillator.start(t);
  oscillator.stop(t + 0.15);
}

export function stateLabel(state: EyeState): string {
  return STATE_LABELS[state];
}

const COMPONENT_NAMES = [
  ["stt", "STT"],
  ["llm", "LLM"],
  ["tts", "TTS"],
] as const;

export function cardsLabel(state: CardsState | undefined): string {
  if (state === undefined) {
    return "состояние агента неизвестно";
  }
  const parts = COMPONENT_NAMES.map(
    ([key, name]) => `${name}: ${state.components[key]}`,
  );
  parts.push(
    `инструкции: ${state.instructions_source} (${state.instructions_sha256.slice(0, 8)})`,
  );
  return parts.join(" · ");
}

export function errorLine(state: CardsState | undefined): string {
  if (state === undefined) {
    return "";
  }
  const parts = COMPONENT_NAMES.filter(
    ([key]) => state.components[key] === "down",
  ).map(([, name]) => `${name} недоступен`);
  if (state.instructions_source === "last_valid") {
    parts.push(
      `инструкции: прошлый рабочий набор — ${state.instructions_error}`,
    );
  }
  return parts.join("; ");
}

export function setCards(state: CardsState | undefined): void {
  components.textContent = cardsLabel(state);
  errors.textContent = errorLine(state);
}

export function setErrorLine(text: string): void {
  errors.textContent = text;
}

export function replaceHistory(items: HistoryItem[]): void {
  rows.clear();
  transcript.replaceChildren(
    ...items.map(({ who, text }) => {
      const row = document.createElement("li");
      row.className = "history-row";
      row.textContent =
        who === "сжатие" ? "— контекст сжат —" : `${who}: ${text}`;
      row.style.opacity = "1";
      return row;
    }),
  );
  if (panelKind === "history") {
    scrollToBottom();
  }
}

export function upsertSegment({ segment, who, text, final }: Transcript): void {
  const follow = panelKind === "history" && atBottom();
  let row = rows.get(segment);
  if (row === undefined) {
    row = document.createElement("li");
    row.className = "history-row";
    rows.set(segment, row);
    transcript.append(row);
  }
  row.textContent = `${who}: ${text}`;
  row.style.opacity = final ? "1" : "0.6";
  if (follow) {
    scrollToBottom();
  }
}

const TASK_LABELS: Record<TaskCard["status"], string> = {
  queued: "в очереди",
  running: "выполняется",
  waiting_approval: "ждёт подтверждения",
  waiting_answer: "ждёт ответа",
  unknown: "статус неизвестен",
  succeeded: "готово",
  failed: "не выполнено",
};

function isPending(card: TaskCard): boolean {
  return card.status === "waiting_approval" || card.status === "waiting_answer";
}

function paragraph(text: string): HTMLParagraphElement {
  const element = document.createElement("p");
  element.textContent = text;
  return element;
}

function fillTask(row: HTMLLIElement, card: TaskCard): void {
  const status = paragraph(TASK_LABELS[card.status]);
  status.className = "task-status";
  const text = paragraph(card.text);
  text.className = "task-text";
  const parts: HTMLElement[] = [status, text];
  if (card.status === "waiting_approval" && card.approval !== null) {
    parts.push(paragraph(`Hermes просит: ${card.approval.description ?? ""}`));
    const command = card.approval.command;
    if (command !== null) {
      const element = document.createElement("pre");
      element.className = "task-command";
      element.textContent =
        command.length > 120 ? `${command.slice(0, 120)}…` : command;
      parts.push(element);
    }
  }
  if (card.status === "waiting_answer" && card.question !== null) {
    parts.push(paragraph(`Hermes спрашивает: ${card.question.question}`));
    if (card.question.choices.length > 0) {
      parts.push(paragraph(`Варианты: ${card.question.choices.join(", ")}`));
    }
    const hint = paragraph("ответьте голосом");
    hint.className = "task-hint";
    parts.push(hint);
  }
  const buttons: HTMLButtonElement[] = [];
  const action = (kind: TaskAction["kind"], label: string) => {
    const element = document.createElement("button");
    element.type = "button";
    element.textContent = label;
    element.addEventListener("click", async () => {
      for (const item of buttons) {
        item.disabled = true;
      }
      const result =
        onTaskAction === undefined
          ? { ok: false, error: "нет подключения" }
          : await onTaskAction({ kind, card });
      if (!result.ok) {
        for (const item of buttons) {
          item.disabled = false;
        }
        setErrorLine(`ошибка: ${result.error}`);
      }
    });
    buttons.push(element);
  };
  if (
    card.status === "waiting_approval" &&
    card.approval !== null &&
    card.approval.request_id !== null
  ) {
    action("approve", "Подтвердить");
    action("deny", "Отклонить");
  }
  action("cancel", "Отменить");
  const actions = document.createElement("p");
  actions.append(...buttons);
  parts.push(actions);
  row.replaceChildren(...parts);
}

function syncEmpty(): void {
  empty.hidden = panelKind !== "tasks" || tasks.childElementCount > 0;
}

export function replaceTasks(cards: TaskCard[]): void {
  taskRows.clear();
  tasks.replaceChildren(
    ...cards.filter(isPending).map((card) => {
      const row = document.createElement("li");
      fillTask(row, card);
      taskRows.set(card.tool_call_id, row);
      return row;
    }),
  );
  syncEmpty();
}

export function upsertTask(card: TaskCard): void {
  const existing = taskRows.get(card.tool_call_id);
  if (!isPending(card)) {
    if (existing !== undefined) {
      taskRows.delete(card.tool_call_id);
      existing.remove();
    }
    syncEmpty();
    return;
  }
  if (existing !== undefined) {
    fillTask(existing, card);
    syncEmpty();
    return;
  }
  const row = document.createElement("li");
  fillTask(row, card);
  taskRows.set(card.tool_call_id, row);
  tasks.prepend(row);
  syncEmpty();
}
