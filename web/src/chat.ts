import type { HistoryItem, TaskCard, Transcript } from "./room";

const TASK_LABELS: Record<TaskCard["status"], string> = {
  queued: "в очереди",
  running: "выполняется",
  waiting_approval: "ждёт подтверждения",
  waiting_answer: "ждёт ответа",
  unknown: "статус неизвестен",
  succeeded: "готово",
  failed: "не выполнено",
};

let scroller: HTMLDivElement;
let transcript: HTMLOListElement;
let typing: HTMLDivElement;
const rows = new Map<string, HTMLLIElement>();
const cards = new Map<string, TaskCard>();
const cardRows = new Map<string, HTMLLIElement>();

export function mountChat(parent: HTMLElement): void {
  scroller = document.createElement("div");
  scroller.className = "chat-scroll";
  transcript = document.createElement("ol");
  transcript.className = "transcript";
  typing = document.createElement("div");
  typing.className = "typing";
  typing.setAttribute("aria-label", "Агент думает");
  typing.append(
    document.createElement("span"),
    document.createElement("span"),
    document.createElement("span"),
  );
  typing.hidden = true;
  scroller.append(transcript, typing);
  parent.append(scroller);
}

function atBottom(): boolean {
  return scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 8;
}

function scrollToBottom(): void {
  scroller.scrollTop = scroller.scrollHeight;
}

export function scrollChatToBottom(): void {
  scrollToBottom();
}

function clock(at: number): string {
  return new Date(at * 1000).toLocaleTimeString("ru-RU", {
    hour: "2-digit",
    minute: "2-digit",
  });
}

function message(who: string, text: string, at: number): HTMLLIElement {
  const row = document.createElement("li");
  row.dataset.at = String(at);
  if (who === "сжатие") {
    row.className = "msg marker";
    row.textContent = `контекст сжат · ${clock(at)}`;
    return row;
  }
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;
  row.append(bubble);
  if (who === "вы") {
    row.className = "msg user";
  } else {
    row.className = "msg agent";
    const time = document.createElement("time");
    time.textContent = clock(at);
    row.append(time);
  }
  return row;
}

function fillCard(row: HTMLLIElement, card: TaskCard): void {
  const label = document.createElement("span");
  label.className = "task-label";
  label.textContent = `Поручение Hermes · ${TASK_LABELS[card.status]}`;
  const text = document.createElement("span");
  text.className = "task-text";
  text.textContent = card.text;
  row.replaceChildren(label, text);
}

function placeCard(card: TaskCard): void {
  const oldest = transcript.querySelector<HTMLElement>("li.msg:not(.task)");
  if (oldest !== null && card.created_at < Number(oldest.dataset.at)) {
    return;
  }
  const row = document.createElement("li");
  row.className = "msg task";
  row.dataset.at = String(card.created_at);
  fillCard(row, card);
  const after = [...transcript.children].find(
    (item) =>
      item instanceof HTMLElement && Number(item.dataset.at) > card.created_at,
  );
  transcript.insertBefore(row, after ?? null);
  cardRows.set(card.tool_call_id, row);
}

export function replaceHistory(items: HistoryItem[]): void {
  rows.clear();
  cardRows.clear();
  transcript.replaceChildren(
    ...items.map(({ who, text, at }) => message(who, text, at)),
  );
  for (const card of cards.values()) {
    placeCard(card);
  }
  scrollToBottom();
}

export function replaceChatCards(items: TaskCard[]): void {
  const follow = atBottom();
  for (const row of cardRows.values()) {
    row.remove();
  }
  cardRows.clear();
  cards.clear();
  for (const card of items) {
    cards.set(card.tool_call_id, card);
    placeCard(card);
  }
  if (follow) {
    scrollToBottom();
  }
}

export function upsertChatCard(card: TaskCard): void {
  const follow = atBottom();
  cards.set(card.tool_call_id, card);
  const row = cardRows.get(card.tool_call_id);
  if (row === undefined) {
    placeCard(card);
  } else {
    fillCard(row, card);
  }
  if (follow) {
    scrollToBottom();
  }
}

export function upsertSegment({ segment, who, text, final }: Transcript): void {
  const follow = atBottom();
  let row = rows.get(segment);
  if (row === undefined) {
    row = message(who, text, Date.now() / 1000);
    rows.set(segment, row);
    transcript.append(row);
  }
  const bubble = row.querySelector(".bubble");
  if (bubble !== null) {
    bubble.textContent = text;
  }
  row.style.opacity = final ? "1" : "0.6";
  if (follow) {
    scrollToBottom();
  }
}

export function setThinking(on: boolean): void {
  const follow = atBottom();
  typing.hidden = !on;
  if (follow) {
    scrollToBottom();
  }
}
