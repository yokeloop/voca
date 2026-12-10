import type { HistoryItem, Transcript } from "./room";

let scroller: HTMLDivElement;
let transcript: HTMLOListElement;
const rows = new Map<string, HTMLLIElement>();

export function mountChat(parent: HTMLElement): void {
  scroller = document.createElement("div");
  scroller.className = "chat-scroll";
  transcript = document.createElement("ol");
  transcript.className = "transcript";
  scroller.append(transcript);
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
  scrollToBottom();
}

export function upsertSegment({ segment, who, text, final }: Transcript): void {
  const follow = atBottom();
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
