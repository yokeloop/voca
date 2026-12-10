import { icon } from "./icons";

export type ModelView = {
  name: string;
  service: string;
  loaded: boolean;
  pid: number | null;
  vram_mib: number | null;
  ram_mib: number | null;
};

export function modelLabel(model: ModelView): string {
  if (!model.loaded) {
    return `${model.name}: выгружена`;
  }
  const parts = [`${model.name}: загружена`];
  if (model.vram_mib !== null) {
    parts.push(`VRAM ${model.vram_mib} MiB`);
  }
  if (model.ram_mib !== null) {
    parts.push(`RAM ${model.ram_mib} MiB`);
  }
  return parts.join(" · ");
}

async function errorText(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (
      typeof body === "object" &&
      body !== null &&
      "error" in body &&
      typeof body.error === "string"
    ) {
      return body.error;
    }
  } catch {}
  return `ошибка ${response.status}`;
}

export function modelsSummary(models: ModelView[]): string {
  const loaded = models.filter((model) => model.loaded);
  if (loaded.length === 0) {
    return `выгружены все ${models.length}`;
  }
  const mib = loaded.reduce(
    (sum, model) => sum + (model.vram_mib ?? 0) + (model.ram_mib ?? 0),
    0,
  );
  const gb = (mib / 1024).toLocaleString("ru-RU", {
    maximumFractionDigits: 1,
    minimumFractionDigits: 1,
  });
  return `загружены ${loaded.length} из ${models.length} · ${gb} ГБ`;
}

export function mountModels(
  parent: HTMLElement,
  onAsleep: (asleep: boolean) => void,
): void {
  const title = document.createElement("span");
  title.className = "menu-title";
  title.textContent = "Модели";
  const summary = document.createElement("span");
  summary.className = "menu-sub";
  const text = document.createElement("span");
  text.className = "menu-text";
  text.append(title, summary);
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "models-toggle";
  toggle.setAttribute("aria-expanded", "false");
  toggle.append(text, icon("chevronRight", 16, 2));
  const all = document.createElement("button");
  all.type = "button";
  all.className = "models-action";
  const row = document.createElement("div");
  row.className = "menu-row";
  row.append(icon("chip", 20, 1.7), toggle, all);
  const list = document.createElement("ul");
  list.className = "models-list";
  list.hidden = true;
  parent.append(row, list);

  let models: ModelView[] = [];
  let busy = false;
  let busyLabel = "";
  let error = "";

  const buttons = () => [all, ...list.querySelectorAll("button")];

  const draw = () => {
    summary.textContent = busy
      ? busyLabel
      : error !== ""
        ? error
        : modelsSummary(models);
    all.textContent = models.some((model) => model.loaded)
      ? "Выгрузить"
      : "Загрузить";
    all.disabled = busy;
    list.replaceChildren(
      ...models.map((model) => {
        const row = document.createElement("li");
        row.dataset.name = model.name;
        const label = document.createElement("span");
        label.textContent = modelLabel(model);
        const action = document.createElement("button");
        action.type = "button";
        action.disabled = busy;
        action.textContent = model.loaded ? "Выгрузить" : "Загрузить";
        const verb = model.loaded ? "unload" : "load";
        const busyText = model.loaded ? "выгружается…" : "загружается…";
        action.addEventListener("click", () => {
          void run(`/api/models/${model.name}/${verb}`, busyText, [model.name]);
        });
        row.append(label, " ", action);
        return row;
      }),
    );
  };

  const refresh = async () => {
    try {
      const response = await fetch("/api/models");
      if (response.status !== 200) {
        throw new Error(String(response.status));
      }
      const body = (await response.json()) as { models: ModelView[] };
      models = body.models;
      onAsleep(models.find((model) => model.name === "llm")?.loaded === false);
      if (error === "состояние моделей недоступно") {
        error = "";
      }
      draw();
    } catch {
      onAsleep(false);
      error = "состояние моделей недоступно";
      draw();
    }
  };

  const run = async (path: string, text: string, names: string[]) => {
    busy = true;
    busyLabel = text;
    summary.textContent = text;
    for (const button of buttons()) {
      button.disabled = true;
    }
    for (const name of names) {
      const label = list.querySelector(`li[data-name="${name}"] span`);
      if (label) {
        label.textContent = `${name}: ${text}`;
      }
    }
    try {
      const response = await fetch(path, { method: "POST" });
      error = response.status === 200 ? "" : await errorText(response);
    } catch {
      error = "состояние моделей недоступно";
    } finally {
      busy = false;
      await refresh();
      for (const button of buttons()) {
        button.disabled = false;
      }
    }
  };

  toggle.addEventListener("click", () => {
    list.hidden = !list.hidden;
    toggle.setAttribute("aria-expanded", String(!list.hidden));
  });
  all.addEventListener("click", () => {
    const names = models.map((model) => model.name);
    if (models.some((model) => model.loaded)) {
      void run("/api/models/unload", "выгружается…", names);
    } else {
      void run("/api/models/load", "загружается…", names);
    }
  });

  setInterval(() => {
    if (!busy) {
      void refresh();
    }
  }, 5000);
  void refresh();
}
