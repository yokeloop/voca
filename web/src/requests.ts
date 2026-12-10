import type { ActionResult, TaskCard } from "./room";
import { setErrorLine } from "./ui";

export type TaskAction = {
  kind: "approve" | "deny" | "cancel";
  card: TaskCard;
};

let tasks: HTMLOListElement;
let empty: HTMLParagraphElement;
let count: HTMLSpanElement | undefined;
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
  setInterval(() => {
    for (const age of tasks.querySelectorAll<HTMLElement>(".request-age")) {
      age.textContent = ageLabel(Number(age.dataset.created));
    }
  }, 30000);
}

export function mountRequestsHead(parent: HTMLElement): void {
  const title = document.createElement("h2");
  title.textContent = "Запросы";
  count = document.createElement("span");
  count.className = "tasks-count";
  parent.append(title, count);
}

export function isPending(card: TaskCard): boolean {
  return card.status === "waiting_approval" || card.status === "waiting_answer";
}

function ageLabel(createdAt: number): string {
  const minutes = Math.floor((Date.now() / 1000 - createdAt) / 60);
  if (minutes < 1) {
    return "только что";
  }
  if (minutes < 60) {
    return `${minutes} мин назад`;
  }
  return `${Math.floor(minutes / 60)} ч назад`;
}

function part<K extends keyof HTMLElementTagNameMap>(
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

function fillTask(row: HTMLLIElement, card: TaskCard): void {
  const approval = card.status === "waiting_approval";
  const kind = part(
    "span",
    approval ? "request-kind approval" : "request-kind question",
    approval ? "Подтверждение" : "Вопрос Hermes",
  );
  const age = part("span", "request-age", ageLabel(card.created_at));
  age.dataset.created = String(card.created_at);
  const meta = part("div", "request-meta");
  meta.append(kind, age);
  const title = part(
    "div",
    "request-title",
    approval
      ? (card.approval?.description ?? card.text)
      : (card.question?.question ?? card.text),
  );
  const article = part("article", "request");
  article.append(meta, title);
  const command = approval ? (card.approval?.command ?? null) : null;
  if (command !== null) {
    article.append(
      part(
        "code",
        "request-command",
        command.length > 120 ? `${command.slice(0, 120)}…` : command,
      ),
    );
  }
  const buttons: HTMLButtonElement[] = [];
  const action = (
    kind: TaskAction["kind"],
    className: string,
    label: string,
    aria?: string,
  ) => {
    const element = part("button", className, label);
    element.type = "button";
    if (aria !== undefined) {
      element.setAttribute("aria-label", aria);
    }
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
    return element;
  };
  if (approval && card.approval !== null && card.approval.request_id !== null) {
    const actions = part("div", "request-actions three");
    actions.append(
      action("approve", "request-yes", "Да", "Подтвердить"),
      action("deny", "request-no", "Нет", "Отклонить"),
      action("cancel", "request-cancel", "Отменить"),
    );
    article.append(actions);
  } else if (approval) {
    const actions = part("div", "request-actions");
    actions.append(action("cancel", "request-cancel", "Отменить"));
    article.append(actions);
  } else {
    const choices = card.question?.choices ?? [];
    const answer = part("div", "request-answer");
    answer.append(
      part(
        "span",
        "request-hint",
        choices.length > 0
          ? `${choices.join(" или ")} — ответьте голосом`
          : "Ответьте голосом",
      ),
      action("cancel", "request-cancel", "Отменить"),
    );
    article.append(answer);
  }
  row.replaceChildren(article);
}

function syncEmpty(): void {
  const total = tasks.childElementCount;
  empty.hidden = total > 0;
  if (count !== undefined) {
    count.textContent =
      total === 0
        ? ""
        : total === 1
          ? "1 ждёт решения"
          : `${total} ждут решения`;
  }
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
