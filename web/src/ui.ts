import { mountChat, scrollChatToBottom } from "./chat";
import type { EyeState } from "./eye/index.ts";
import { type IconName, icon } from "./icons";
import { mountRequests, mountRequestsHead } from "./requests";
import type { ActionResult, CardsState, Mode } from "./room";
import { setSignalsEnabled, signalsEnabled, unlockSignals } from "./signals.ts";

const STATE_LABELS: Record<EyeState, string> = {
  offline: "нет связи",
  inactive: "отключено",
  asleep: "спит",
  waiting: "жду обращения",
  listening: "слушает",
  thinking: "думает",
  speaking: "говорит",
};

export type ScreenView = {
  kind: "connect" | "main" | "inactive" | "offline";
  title: string;
  sub: string;
  short: string;
  canRetry: boolean;
  canOpenChat: boolean;
};

type Open = "tasks" | "history" | "more";

let root: HTMLElement;
let stateText: HTMLSpanElement;
let chatState: HTMLSpanElement;
let stateExtra: HTMLSpanElement;
let modePill: HTMLButtonElement;
let modeLabel: HTMLSpanElement;
let modeMenu: HTMLDivElement;
let statusTitle: HTMLParagraphElement;
let statusSub: HTMLParagraphElement;
let errors: HTMLParagraphElement;
let subs: HTMLDivElement;
let subtitle: HTMLParagraphElement;
let hint: HTMLParagraphElement;
let retryButton: HTMLButtonElement;
let openChatButton: HTMLButtonElement;
let microphoneButton: HTMLButtonElement;
let tasksButton: HTMLButtonElement;
let badge: HTMLSpanElement;
let tabBadge: HTMLSpanElement;
let chatTab: HTMLButtonElement;
let tasksTab: HTMLButtonElement;
let leaveButton: HTMLButtonElement;
let leaveRoomButton: HTMLButtonElement;
let feed: HTMLElement;
let deviceSub: HTMLSpanElement;
let deviceChip: HTMLSpanElement;
let componentsRow: HTMLDivElement;
let componentDots: HTMLSpanElement;
let instructionsRow: HTMLDivElement;
let instructionsSub: HTMLSpanElement;
let signalsSwitch: HTMLButtonElement;
let waitButton: HTMLButtonElement;
let allButton: HTMLButtonElement;
let currentMode: Mode | undefined;
let onMode: ((mode: "off" | "wait") => Promise<ActionResult>) | undefined;

export function setModeAction(
  handler: (mode: "off" | "wait") => Promise<ActionResult>,
): void {
  onMode = handler;
}

function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) {
    node.textContent = text;
  }
  return node;
}

function button(className: string, text?: string): HTMLButtonElement {
  const node = element("button", className, text);
  node.type = "button";
  return node;
}

function iconButton(
  className: string,
  label: string,
  name: IconName,
  size: number,
  strokeWidth: number,
): HTMLButtonElement {
  const node = button(className);
  node.setAttribute("aria-label", label);
  node.append(icon(name, size, strokeWidth));
  return node;
}

function menuRow(
  className: string,
  name: IconName,
  title: string,
  sub: HTMLElement,
): HTMLDivElement {
  const text = element("span", "menu-text");
  text.append(element("span", "menu-title", title), sub);
  const row = element("div", `menu-row ${className}`);
  row.append(icon(name, 20, 1.7), text);
  return row;
}

function drawSignals(): void {
  signalsSwitch.setAttribute("aria-checked", String(signalsEnabled()));
}

function modeButton(
  label: string,
  description: string,
  target: "off" | "wait",
): HTMLButtonElement {
  const node = button("mode-item");
  const text = element("span", "mode-text");
  text.append(
    element("span", "mode-title", label),
    element("span", "mode-desc", description),
  );
  node.append(element("span", "mode-mark"), text);
  node.addEventListener("click", async () => {
    unlockSignals();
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
    setModeOpen(false);
  });
  return node;
}

function setModeOpen(open: boolean): void {
  modeMenu.hidden = !open;
  if (open) {
    root.dataset.modeOpen = "";
  } else {
    delete root.dataset.modeOpen;
  }
  modePill.setAttribute("aria-expanded", String(open));
  modePill.replaceChildren(
    modeLabel,
    icon(open ? "chevronUp" : "chevronDown", 12, 2),
  );
}

function setOpen(kind: Open | undefined): void {
  if (kind === undefined) {
    delete root.dataset.open;
  } else {
    root.dataset.open = kind;
  }
  if (kind === "tasks" || kind === "history") {
    setView(kind === "tasks" ? "tasks" : "chat");
  }
  if (kind === "history") {
    scrollChatToBottom();
  }
}

function setView(view: "chat" | "tasks"): void {
  feed.dataset.view = view;
  chatTab.setAttribute("aria-pressed", String(view === "chat"));
  tasksTab.setAttribute("aria-pressed", String(view === "tasks"));
  if (view === "chat") {
    scrollChatToBottom();
  }
}

function toggleOpen(kind: Open): void {
  setOpen(root.dataset.open === kind ? undefined : kind);
}

export function openPanel(kind: "tasks" | "history" | undefined): void {
  if (kind === undefined) {
    setOpen(undefined);
  } else {
    toggleOpen(kind);
  }
}

function closeAll(): void {
  setModeOpen(false);
  setOpen(undefined);
}

function swipeClose(target: HTMLElement, down: boolean): void {
  let start: { x: number; y: number } | undefined;
  target.addEventListener("pointerdown", (event) => {
    start = { x: event.clientX, y: event.clientY };
  });
  target.addEventListener("pointerup", (event) => {
    if (start === undefined) {
      return;
    }
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    start = undefined;
    const aside = Math.abs(dx) >= 60 && Math.abs(dx) > Math.abs(dy);
    const downward = down && dy >= 60 && Math.abs(dy) > Math.abs(dx);
    if (aside || downward) {
      setOpen(undefined);
    }
  });
  target.addEventListener("pointercancel", () => {
    start = undefined;
  });
}

export function render(app: HTMLElement): {
  connect: HTMLButtonElement;
  activate: HTMLButtonElement;
  retry: HTMLButtonElement;
  openChat: HTMLButtonElement;
  leave: HTMLButtonElement[];
  microphone: HTMLButtonElement;
  canvas: HTMLCanvasElement;
  models: HTMLDivElement;
} {
  root = app;

  const word = element("span", "state-word");
  const stateIcon = element("span", "state-icon");
  stateIcon.append(icon("wifiOff", 16, 1.9));
  stateText = element("span", "state-text");
  stateExtra = element("span", "state-extra");
  word.append(stateIcon, stateText, stateExtra);
  const here = element("span", "here", "это устройство активно");
  modePill = button("mode-pill");
  modePill.setAttribute("aria-haspopup", "true");
  modeLabel = element("span", "");
  modePill.addEventListener("click", () => {
    unlockSignals();
    setModeOpen(modeMenu.hidden);
  });
  const moreTop = iconButton("more-top", "Ещё", "more", 20, 1.7);
  moreTop.addEventListener("click", () => toggleOpen("more"));
  const right = element("div", "top-right");
  right.append(here, modePill, moreTop);
  const top = element("header", "top");
  top.append(word, right);

  waitButton = modeButton(
    "Жду имени",
    "Агент молчит, пока вы не позовёте его по имени",
    "wait",
  );
  allButton = modeButton(
    "Слушаю всё",
    "Агент отвечает на любую обращённую к нему фразу",
    "off",
  );
  modeMenu = element("div", "mode-menu");
  modeMenu.append(waitButton, allButton);
  document.addEventListener("click", (event) => {
    const path = event.composedPath();
    if (
      !modeMenu.hidden &&
      !path.includes(modeMenu) &&
      !path.includes(modePill)
    ) {
      setModeOpen(false);
    }
  });

  const canvas = document.createElement("canvas");
  const eye = element("div", "eye");
  eye.append(element("div", "eye-glow"), canvas);
  statusTitle = element("p", "status-title");
  statusSub = element("p", "status-sub");
  errors = element("p", "error");
  errors.setAttribute("role", "status");
  const stage = element("section", "stage");
  stage.append(eye, statusTitle, statusSub, errors);

  subtitle = element("p", "subtitle");
  hint = element("p", "hint");
  subs = element("div", "subs");
  subs.append(subtitle, hint);

  const connect = button("primary", "Подключиться");
  const activate = button("primary activate");
  activate.append(icon("bolt", 20, 1.9), "Активировать здесь");
  retryButton = button("secondary retry", "Подключиться заново");
  openChatButton = button("link open-chat", "Открыть чат");
  const actions = element("div", "status-actions");
  actions.append(connect, activate, retryButton, openChatButton);

  const historyButton = iconButton("history", "История", "history", 22, 1.7);
  historyButton.addEventListener("click", () => openPanel("history"));
  tasksButton = iconButton("requests", "Запросы", "bell", 22, 1.7);
  badge = element("span", "badge");
  tasksButton.append(badge);
  tasksButton.addEventListener("click", () => openPanel("tasks"));
  microphoneButton = button("mic");
  leaveButton = iconButton("leave", "Отключиться", "power", 22, 1.7);
  const more = iconButton("more", "Ещё", "more", 22, 1.7);
  more.addEventListener("click", () => toggleOpen("more"));
  const dock = element("nav", "dock");
  dock.setAttribute("aria-label", "Управление");
  dock.append(historyButton, tasksButton, microphoneButton, leaveButton, more);

  const close = iconButton("close", "Закрыть", "close", 18, 1.9);
  close.addEventListener("click", () => openPanel(undefined));
  const handle = element("div", "handle");
  handle.append(element("span", ""));
  const tasksHead = element("div", "tasks-head");
  mountRequestsHead(tasksHead);
  chatState = element("span", "chat-state");
  const chatHead = element("div", "chat-head");
  chatHead.append(element("span", "chat-title", "Чат"), chatState);
  const head = element("div", "feed-head");
  chatTab = button("tab", "Чат");
  chatTab.addEventListener("click", () => setView("chat"));
  tabBadge = element("span", "badge tab-badge");
  tasksTab = button("tab", "Запросы");
  tasksTab.append(tabBadge);
  tasksTab.addEventListener("click", () => setView("tasks"));
  const tabs = element("div", "tabs");
  tabs.append(chatTab, tasksTab);
  const expand = iconButton("expand", "Развернуть чат", "expand", 18, 1.8);
  expand.addEventListener("click", () => openPanel("history"));
  head.append(handle, tasksHead, chatHead, tabs, expand, close);
  swipeClose(head, true);
  const chat = element("div", "feed-chat");
  mountChat(chat);
  const requests = element("div", "feed-tasks");
  mountRequests(requests);
  feed = element("section", "feed");
  feed.setAttribute("aria-label", "Чат и запросы");
  setView("chat");
  feed.append(head, chat, requests);
  swipeClose(feed, false);

  deviceSub = element("span", "menu-sub");
  deviceChip = element("span", "chip-active", "активно");
  const deviceRow = menuRow(
    "device-row",
    "device",
    "Это устройство",
    deviceSub,
  );
  deviceRow.append(deviceChip);
  const models = element("div", "models-row");
  componentDots = element("span", "dots");
  componentsRow = menuRow(
    "components-row",
    "pulse",
    "Компоненты",
    componentDots,
  );
  instructionsSub = element("span", "menu-sub");
  instructionsRow = menuRow(
    "instructions-row",
    "doc",
    "Инструкции агента",
    instructionsSub,
  );
  signalsSwitch = button("switch");
  signalsSwitch.setAttribute("role", "switch");
  signalsSwitch.setAttribute("aria-label", "Звуковые сигналы");
  signalsSwitch.append(element("span", "knob"));
  signalsSwitch.addEventListener("click", () => {
    setSignalsEnabled(!signalsEnabled());
    drawSignals();
  });
  const signalsRow = menuRow(
    "signals-row",
    "speaker",
    "Звуковые сигналы",
    element("span", "menu-sub", "слушаю, конец, события"),
  );
  signalsRow.append(signalsSwitch);
  const menu = element("div", "menu-list");
  menu.append(deviceRow, models, componentsRow, instructionsRow, signalsRow);
  leaveRoomButton = button("leave-room");
  leaveRoomButton.append(icon("power", 18, 1.8), "Отключиться от комнаты");
  const sheetHandle = element("div", "handle");
  sheetHandle.append(element("span", ""));
  const sheet = element("section", "sheet more");
  sheet.setAttribute("aria-label", "Ещё");
  sheet.append(sheetHandle, element("h2", "", "Ещё"), menu, leaveRoomButton);
  swipeClose(sheet, true);

  const scrim = element("div", "scrim");
  scrim.addEventListener("click", () => setOpen(undefined));

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeAll();
    }
  });

  app.replaceChildren(
    top,
    modeMenu,
    stage,
    subs,
    actions,
    dock,
    feed,
    sheet,
    scrim,
  );
  setModeOpen(false);
  setConnected(false);
  setMicrophoneLabel(true);
  setMicrophoneLevel(0);
  setCards(undefined);
  setDevice({ name: "", here: false, where: "" });
  drawSignals();
  setMode(undefined);
  setPendingCount(0);
  setHint(null);
  clearSubtitle();
  return {
    connect,
    activate,
    retry: retryButton,
    openChat: openChatButton,
    leave: [leaveButton, leaveRoomButton],
    microphone: microphoneButton,
    canvas,
    models,
  };
}

export function setScreen(view: ScreenView): void {
  const previous = document.documentElement.dataset.screen;
  document.documentElement.dataset.screen = view.kind;
  if (view.kind === "main" && previous !== "main") {
    scrollChatToBottom();
  }
  statusTitle.textContent = view.title;
  statusSub.textContent = view.sub;
  stateExtra.textContent = view.short === "" ? "" : ` · ${view.short}`;
  retryButton.disabled = !view.canRetry;
  openChatButton.hidden = !view.canOpenChat;
  const open = root.dataset.open;
  const allowed =
    view.kind === "main" ||
    (view.kind === "offline" && view.canOpenChat && open === "history");
  if ((open === "tasks" || open === "history") && !allowed) {
    setOpen(undefined);
  }
  if (view.kind !== "main") {
    setModeOpen(false);
  }
}

export function setConnected(connected: boolean): void {
  leaveButton.hidden = !connected;
  leaveRoomButton.hidden = !connected;
}

export function setMicrophoneLabel(enabled: boolean): void {
  microphoneButton.replaceChildren(icon(enabled ? "mic" : "micOff", 26, 1.9));
  microphoneButton.setAttribute(
    "aria-label",
    enabled ? "Микрофон включён" : "Микрофон выключен",
  );
  microphoneButton.setAttribute("aria-pressed", String(enabled));
  microphoneButton.classList.toggle("off", !enabled);
}

export function setMicrophoneLevel(value: number): void {
  microphoneButton.style.setProperty("--level", String(value));
}

export function showSubtitle(text: string): void {
  subtitle.textContent = text;
  subs.dataset.on = "";
}

export function clearSubtitle(): void {
  subtitle.textContent = "";
  delete subs.dataset.on;
}

export function setHint(text: string | null): void {
  hint.textContent = text ?? "";
}

export function setPendingCount(count: number): void {
  for (const item of [badge, tabBadge]) {
    item.textContent = String(count);
    item.hidden = count === 0;
  }
  tasksButton.setAttribute(
    "aria-label",
    count === 0 ? "Запросы" : `Запросы: ${count}`,
  );
}

export function setState(text: string): void {
  stateText.textContent = text;
  chatState.textContent = text;
}

function applyModeButtons(): void {
  waitButton.disabled = currentMode !== "off" && currentMode !== "talk";
  allButton.disabled = currentMode !== "wait" && currentMode !== "talk";
}

export function setMode(mode: Mode | undefined): void {
  currentMode = mode;
  applyModeButtons();
  modePill.hidden = mode === undefined;
  modeLabel.textContent = mode === "off" ? "Слушаю всё" : "Жду имени";
  const marks: [HTMLButtonElement, boolean][] = [
    [waitButton, mode === "wait" || mode === "talk"],
    [allButton, mode === "off"],
  ];
  for (const [item, current] of marks) {
    item.setAttribute("aria-pressed", String(current));
    item
      .querySelector(".mode-mark")
      ?.replaceChildren(...(current ? [icon("check", 20, 2)] : []));
  }
  if (mode === undefined) {
    setModeOpen(false);
  }
}

export function stateLabel(state: EyeState): string {
  return STATE_LABELS[state];
}

const COMPONENT_NAMES = [
  ["stt", "STT"],
  ["llm", "LLM"],
  ["tts", "TTS"],
] as const;

const COMPONENT_DOTS = [
  ["llm", "LLM"],
  ["stt", "речь"],
  ["tts", "голос"],
] as const;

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
  errors.textContent = errorLine(state);
  componentsRow.hidden = state === undefined;
  instructionsRow.hidden = state === undefined;
  if (state === undefined) {
    return;
  }
  componentDots.replaceChildren(
    ...COMPONENT_DOTS.map(([key, name]) => {
      const dot = element("span", `dot ${state.components[key]}`);
      const item = element("span", "dot-item");
      item.append(dot, name);
      return item;
    }),
  );
  const sha = state.instructions_sha256.slice(0, 8);
  instructionsSub.textContent =
    state.instructions_source === "fresh"
      ? `свежие · ${sha}`
      : `прошлый рабочий набор · ${sha}`;
}

export function setDevice(device: {
  name: string;
  here: boolean;
  where: string;
}): void {
  deviceSub.textContent = device.here
    ? `${device.name} · агент слушает здесь`
    : device.where === ""
      ? device.name
      : `${device.name} · ${device.where}`;
  deviceChip.hidden = !device.here;
  if (device.here) {
    root.dataset.here = "";
  } else {
    delete root.dataset.here;
  }
}

export function setErrorLine(text: string): void {
  errors.textContent = text;
}
