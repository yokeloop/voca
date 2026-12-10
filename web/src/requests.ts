import type { ActionResult, TaskCard } from "./room";
import { setErrorLine } from "./ui";

export type TaskAction = {
  kind: "approve" | "deny" | "cancel";
  card: TaskCard;
};

let tasks: HTMLOListElement;
let empty: HTMLParagraphElement;
const taskRows = new Map<string, HTMLLIElement>();
let onTaskAction: ((action: TaskAction) => Promise<ActionResult>) | undefined;

export function setTaskActions(
  handler: (action: TaskAction) => Promise<ActionResult>,
): void {
  onTaskAction = handler;
}

export function mountRequests(parent: HTMLElement): void {
  tasks = document.createElement("ol");
  tasks.className = "tasks";
  empty = document.createElement("p");
  empty.className = "empty";
  empty.textContent = "Запросов нет";
  parent.append(tasks, empty);
  syncEmpty();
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

export function isPending(card: TaskCard): boolean {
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
  empty.hidden = tasks.childElementCount > 0;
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
