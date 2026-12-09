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

export function mountModels(
  parent: HTMLElement,
  onAsleep: (asleep: boolean) => void,
): void {
  const section = document.createElement("section");
  const title = document.createElement("h2");
  title.textContent = "Модели";
  const error = document.createElement("p");
  const list = document.createElement("ul");
  const unloadAll = document.createElement("button");
  unloadAll.type = "button";
  unloadAll.textContent = "Выгрузить все";
  const loadAll = document.createElement("button");
  loadAll.type = "button";
  loadAll.textContent = "Загрузить все";
  section.append(title, error, list, unloadAll, loadAll);
  parent.append(section);

  let models: ModelView[] = [];
  let busy = false;

  const buttons = () => [...section.querySelectorAll("button")];

  const draw = () => {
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
      if (error.textContent === "состояние моделей недоступно") {
        error.textContent = "";
      }
      draw();
    } catch {
      onAsleep(false);
      error.textContent = "состояние моделей недоступно";
    }
  };

  const run = async (path: string, busyText: string, names: string[]) => {
    busy = true;
    for (const button of buttons()) {
      button.disabled = true;
    }
    for (const name of names) {
      const label = list.querySelector(`li[data-name="${name}"] span`);
      if (label) {
        label.textContent = `${name}: ${busyText}`;
      }
    }
    try {
      const response = await fetch(path, { method: "POST" });
      error.textContent =
        response.status === 200 ? "" : await errorText(response);
    } catch {
      error.textContent = "состояние моделей недоступно";
    } finally {
      busy = false;
      await refresh();
      for (const button of buttons()) {
        button.disabled = false;
      }
    }
  };

  unloadAll.addEventListener("click", () => {
    void run(
      "/api/models/unload",
      "выгружается…",
      models.map((model) => model.name),
    );
  });
  loadAll.addEventListener("click", () => {
    void run(
      "/api/models/load",
      "загружается…",
      models.map((model) => model.name),
    );
  });

  setInterval(() => {
    if (!busy) {
      void refresh();
    }
  }, 5000);
  void refresh();
}
