import "@fontsource/inter/latin-400.css";
import "@fontsource/inter/latin-500.css";
import "@fontsource/inter/latin-600.css";
import "@fontsource/inter/cyrillic-400.css";
import "@fontsource/inter/cyrillic-500.css";
import "@fontsource/inter/cyrillic-600.css";
import "./style.css";
import {
  ConnectionState,
  DisconnectReason,
  type LocalAudioTrack,
} from "livekit-client";
import { type EyeState, mountEye, type Ring } from "./eye/index.ts";
import { type Level, level } from "./level.ts";
import { mountModels } from "./models";
import { replaceTasks, setTaskActions, upsertTask } from "./requests";
import {
  replaceChatCards,
  replaceHistory,
  setThinking,
  upsertChatCard,
  upsertChatTool,
  upsertSegment,
} from "./chat";
import {
  act,
  captureMicrophone,
  connect,
  deviceName,
  disconnect,
  type CardsState,
  type Handlers,
  type Link,
  type Mode,
  setTrackMuted,
  type TaskCard,
  type TaskStatus,
  type ToolCall,
} from "./room";
import { audioContext, playSignal, unlockSignals } from "./signals.ts";
import {
  clearSubtitle,
  errorLine,
  openPanel,
  render,
  type ScreenView,
  setCards,
  setConnected,
  setDevice,
  setErrorLine,
  setHint,
  setMicrophoneLabel,
  setMicrophoneLevel,
  setMode,
  setModeAction,
  setPendingCount,
  setScreen,
  setState,
  showSubtitle,
  stateLabel,
} from "./ui";

const DELAYS = [1000, 2000, 4000, 8000, 15000];
const LEAVE_DELAY_MS = 250;
const END_WINDOW_MS = 2000;
const EVENT_STATUSES = new Set<TaskStatus>([
  "waiting_approval",
  "waiting_answer",
  "succeeded",
  "failed",
]);
const COMPONENTS = ["stt", "llm", "tts"] as const;
const FINAL_REASONS = new Set<DisconnectReason>([
  DisconnectReason.DUPLICATE_IDENTITY,
  DisconnectReason.PARTICIPANT_REMOVED,
]);

const app = document.querySelector<HTMLElement>("#app");
if (app) {
  const {
    connect: button,
    activate: activateButton,
    retry: retryButton,
    openChat: openChatButton,
    leave: leaveButtons,
    microphone: microphoneButton,
    canvas,
    models,
  } = render(app);
  let link: Link | undefined;
  setTaskActions(async ({ kind, card }) => {
    if (link === undefined) {
      return { ok: false, error: "нет подключения" };
    }
    if (kind === "cancel") {
      return act(link.room, "voca.cancel_task", {
        tool_call_id: card.tool_call_id,
      });
    }
    return act(link.room, "voca.approve", {
      tool_call_id: card.tool_call_id,
      request_id: card.approval?.request_id ?? "",
      choice: kind === "approve" ? "once" : "deny",
    });
  });
  setModeAction(async (target) =>
    link === undefined
      ? { ok: false, error: "нет подключения" }
      : act(link.room, "voca.activation", { mode: target }),
  );
  let connection = ConnectionState.Disconnected;
  let agent: string | undefined;
  let mode: Mode | undefined;
  let wanted = false;
  let microphone = true;
  let connecting = false;
  let generation = 0;
  let attempt = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let active: string | null | undefined;
  let pending: LocalAudioTrack | undefined;
  let published = false;
  let activeHere: boolean | undefined;
  let retryText: string | undefined;
  let device = "—";
  try {
    device = deviceName();
  } catch (error) {
    console.warn("device", error);
  }
  let cardsState: CardsState | undefined;
  let endWait: "none" | "window" | "speech" = "none";
  let endTimer: ReturnType<typeof setTimeout> | undefined;
  let wasMine = false;
  let lostPlayed = false;
  let micChain: Promise<void> = Promise.resolve();
  let asleep = false;
  const cards = new Map<string, TaskCard>();
  const running = new Map<string, string>();
  let agentLevel: Level | undefined;
  let micLevel: Level | undefined;
  let subtitleTimer: ReturnType<typeof setTimeout> | undefined;
  let captionTimer: ReturnType<typeof setTimeout> | undefined;
  const eye = mountEye(canvas, {
    onFrame: () =>
      setMicrophoneLevel(microphone && micLevel ? micLevel.read() : 0),
  });
  const isMine = (): boolean =>
    link !== undefined && active === link.room.localParticipant.identity;
  const cancelEnd = () => {
    clearTimeout(endTimer);
    endTimer = undefined;
    endWait = "none";
  };
  const armEnd = () => {
    cancelEnd();
    if (agent === "speaking") {
      endWait = "speech";
      return;
    }
    endWait = "window";
    endTimer = setTimeout(() => {
      endTimer = undefined;
      if (endWait === "window") {
        endWait = "none";
        if (isMine()) {
          playSignal("end");
        }
      }
    }, END_WINDOW_MS);
  };
  const eyeState = (): EyeState => {
    if (!wanted) {
      return "inactive";
    }
    if (connection !== ConnectionState.Connected || agent === undefined) {
      return "offline";
    }
    if (
      active !== undefined &&
      active !== link?.room.localParticipant.identity
    ) {
      return "inactive";
    }
    if (agent === "speaking") {
      return "speaking";
    }
    if (asleep) {
      return "asleep";
    }
    if (mode === "wait") {
      return "waiting";
    }
    if (agent === "thinking") {
      return "thinking";
    }
    return "listening";
  };
  const ringMarks = (): Ring => {
    const open = [...cards.values()];
    return {
      hermes: open.some(
        (card) => card.status === "queued" || card.status === "running",
      ),
      pending: open.filter(
        (card) =>
          card.status === "waiting_approval" ||
          card.status === "waiting_answer",
      ).length,
      micOff: !microphone,
    };
  };
  const screenView = (state: EyeState): ScreenView => {
    const kind = !wanted
      ? "connect"
      : state === "offline"
        ? "offline"
        : state === "inactive" || activeHere === false
          ? "inactive"
          : "main";
    const view: ScreenView = {
      kind,
      title: "",
      sub: "",
      short: "",
      canRetry: false,
      canOpenChat: false,
    };
    if (kind === "connect") {
      view.title = "Агент ждёт подключения";
      view.sub = "Нажмите «Подключиться» и разрешите микрофон";
    } else if (kind === "inactive") {
      view.sub = "Здесь он не слушает и не говорит";
      if (active === null) {
        view.title = "Ни одно устройство не активно";
        view.short = "агент нигде не активен";
      } else if (
        active === undefined ||
        active === link?.room.localParticipant.identity
      ) {
        view.title = "Микрофон этой страницы не включён";
      } else {
        const where = active.replace(/^user-/, "");
        view.title = `Агент сейчас на «${where}»`;
        view.short = `агент на «${where}»`;
      }
    } else if (kind === "offline") {
      view.title = "Ищу агента…";
      view.sub =
        retryText ??
        (connecting
          ? "Подключаюсь…"
          : link !== undefined
            ? "Агента нет в комнате — жду его"
            : "Переподключусь сам, как только сеть вернётся");
      view.canRetry = link === undefined && !connecting && wanted;
      view.canOpenChat = wasMine;
    }
    return view;
  };
  const update = () => {
    const state = eyeState();
    if (state !== "offline") {
      wasMine = isMine();
      lostPlayed = false;
    } else if (
      wasMine &&
      !lostPlayed &&
      connection !== ConnectionState.SignalReconnecting
    ) {
      lostPlayed = true;
      playSignal("error");
    }
    const marks = ringMarks();
    eye.set(state, marks);
    setPendingCount(
      state === "offline" || state === "inactive" ? 0 : marks.pending,
    );
    setState(stateLabel(state));
    const view = screenView(state);
    setScreen(view);
    setDevice({
      name: device,
      here: activeHere === true,
      where: view.kind === "connect" ? "не подключено" : view.short,
    });
    setHint(
      state === "waiting"
        ? "Позовите агента по имени"
        : state === "offline" || state === "inactive"
          ? null
          : ([...running.values()].at(-1) ?? null),
    );
    setThinking(state === "thinking");
  };
  const stopLevels = () => {
    micLevel?.stop();
    micLevel = undefined;
    agentLevel?.stop();
    agentLevel = undefined;
    eye.level(null);
  };
  mountModels(models, (value) => {
    if (asleep !== value) {
      asleep = value;
      update();
    }
  });
  const transition = async (): Promise<void> => {
    const current = link;
    if (current === undefined) {
      return;
    }
    const mine = active === current.room.localParticipant.identity;
    if (mine && !published) {
      let track: LocalAudioTrack | undefined;
      try {
        track = pending ?? (await captureMicrophone());
        pending = undefined;
        if (link !== current) {
          track.stop();
          return;
        }
        await current.publishMicrophone(track, microphone);
        if (link !== current) {
          track.stop();
          return;
        }
        published = true;
        micLevel?.stop();
        const context = audioContext();
        micLevel = context ? level(context, track.mediaStreamTrack) : undefined;
        setMicrophoneLabel(microphone);
        setErrorLine(errorLine(cardsState));
      } catch (error) {
        track?.stop();
        console.warn("microphone", error);
        setMicrophoneLabel(false);
        setErrorLine("микрофон выключен — нажмите «Активировать здесь»");
      }
    } else if (!mine) {
      if (published) {
        await current.unpublishMicrophone();
        if (link !== current) {
          return;
        }
        published = false;
      }
      micLevel?.stop();
      micLevel = undefined;
      pending?.stop();
      pending = undefined;
    }
    activeHere = mine && published;
    update();
  };
  const applyActive = () => {
    micChain = micChain
      .then(transition)
      .catch((error) => console.warn("microphone", error));
  };
  const stop = () => {
    wanted = false;
    connecting = false;
    generation += 1;
    clearTimeout(timer);
    timer = undefined;
    attempt = 0;
    retryText = undefined;
    setConnected(false);
  };
  const scheduleReconnect = () => {
    clearTimeout(timer);
    const delay = DELAYS[Math.min(attempt, DELAYS.length - 1)];
    attempt += 1;
    retryText = `переподключение через ${delay / 1000} с (попытка ${attempt})`;
    update();
    timer = setTimeout(() => {
      void reconnectNow();
    }, delay);
  };
  async function reconnectNow(): Promise<void> {
    if (!wanted || connecting || link !== undefined) {
      return;
    }
    clearTimeout(timer);
    timer = undefined;
    retryText = undefined;
    update();
    try {
      await open();
      attempt = 0;
    } catch (error) {
      console.warn("reconnect", error);
      if (wanted) {
        scheduleReconnect();
      }
    }
    update();
  }
  const handlersFor = (current: number): Handlers => {
    const live = () => current === generation;
    return {
      transcript(transcript) {
        if (live()) {
          upsertSegment(transcript);
          if (transcript.who === "агент") {
            clearTimeout(subtitleTimer);
            showSubtitle(transcript.text);
            if (transcript.final) {
              subtitleTimer = setTimeout(clearSubtitle, 2000);
            }
          } else if (transcript.who === "вы") {
            clearTimeout(captionTimer);
            eye.caption(transcript.text);
            if (transcript.final) {
              captionTimer = setTimeout(() => eye.caption(null), 2000);
            }
          }
        }
      },
      cards(state) {
        if (live()) {
          const previous = mode;
          const previousState = cardsState;
          mode = state.mode;
          cardsState = state;
          setCards(state);
          setMode(mode);
          active = state.active;
          applyActive();
          if (!isMine()) {
            cancelEnd();
          } else if (previous === "wait" && mode === "talk") {
            cancelEnd();
            playSignal("listen");
          } else if (previous === "talk" && mode === "wait") {
            armEnd();
          } else if (
            previousState !== undefined &&
            COMPONENTS.some(
              (key) =>
                previousState.components[key] === "ok" &&
                state.components[key] === "down",
            )
          ) {
            playSignal("error");
          }
          update();
        }
      },
      history(items) {
        if (live()) {
          replaceHistory(items);
          running.clear();
          update();
        }
      },
      tasks(items) {
        if (live()) {
          cards.clear();
          for (const card of items) {
            cards.set(card.tool_call_id, card);
          }
          replaceTasks(items);
          replaceChatCards(items);
          update();
        }
      },
      task(card) {
        if (live()) {
          const before = cards.get(card.tool_call_id)?.status;
          cards.set(card.tool_call_id, card);
          upsertTask(card);
          upsertChatCard(card);
          if (
            isMine() &&
            before !== card.status &&
            EVENT_STATUSES.has(card.status)
          ) {
            playSignal("event");
          }
          update();
        }
      },
      tool(call: ToolCall) {
        if (live()) {
          upsertChatTool(call);
          if (call.status === "running") {
            running.set(call.call_id, call.text);
          } else {
            running.delete(call.call_id);
          }
          update();
        }
      },
      agentState(state) {
        if (live()) {
          if (state === "speaking" && endWait === "window") {
            clearTimeout(endTimer);
            endTimer = undefined;
            endWait = "speech";
          }
          if (
            agent === "speaking" &&
            state !== "speaking" &&
            endWait === "speech"
          ) {
            endWait = "none";
            if (isMine()) {
              playSignal("end");
            }
          }
          if (agent === "speaking" && state !== "speaking") {
            clearTimeout(subtitleTimer);
            clearSubtitle();
          }
          agent = state;
          update();
        }
      },
      agentTrack(track) {
        if (!live()) {
          return;
        }
        agentLevel?.stop();
        agentLevel = undefined;
        const context = audioContext();
        if (track && context) {
          agentLevel = level(context, track);
        }
        const probe = agentLevel;
        eye.level(probe ? () => probe.read() : null);
      },
      connection(state) {
        if (!live()) {
          return;
        }
        connection = state;
        if (state === ConnectionState.Disconnected) {
          agent = undefined;
          mode = undefined;
          setMode(undefined);
          link = undefined;
          active = undefined;
          published = false;
          activeHere = undefined;
          cardsState = undefined;
          setCards(undefined);
          running.clear();
          stopLevels();
          clearTimeout(subtitleTimer);
          clearSubtitle();
          clearTimeout(captionTimer);
          eye.caption(null);
        }
        if (
          state === ConnectionState.Reconnecting ||
          state === ConnectionState.Disconnected
        ) {
          cancelEnd();
        }
        setConnected(wanted);
        update();
      },
      disconnected(reason) {
        if (!live()) {
          return;
        }
        if (reason !== undefined && FINAL_REASONS.has(reason)) {
          stop();
          setErrorLine(`отключено сервером: ${DisconnectReason[reason]}`);
          return;
        }
        if (wanted && !connecting && timer === undefined) {
          scheduleReconnect();
        }
      },
      microphone(enabled) {
        if (!live()) {
          return false;
        }
        setMicrophone(enabled);
        return true;
      },
      leave() {
        if (!live()) {
          return false;
        }
        setTimeout(() => {
          if (live()) {
            leave().catch((error) => console.warn("leave", error));
          }
        }, LEAVE_DELAY_MS);
        return true;
      },
    };
  };
  function setMicrophone(enabled: boolean): void {
    const changed = microphone !== enabled;
    microphone = enabled;
    setMicrophoneLabel(enabled);
    if (changed && isMine()) {
      playSignal(enabled ? "micOn" : "micOff");
    }
    update();
    if (link !== undefined && published) {
      setTrackMuted(link.room, enabled).catch((error) =>
        console.warn("microphone", error),
      );
    }
  }
  async function leave(): Promise<void> {
    const current = link;
    link = undefined;
    stop();
    connection = ConnectionState.Disconnected;
    agent = undefined;
    mode = undefined;
    active = undefined;
    published = false;
    pending?.stop();
    pending = undefined;
    setMode(undefined);
    activeHere = undefined;
    cardsState = undefined;
    setCards(undefined);
    stopLevels();
    cancelEnd();
    clearTimeout(subtitleTimer);
    clearSubtitle();
    clearTimeout(captionTimer);
    eye.caption(null);
    update();
    if (current !== undefined) {
      await disconnect(current.room);
    }
  }
  async function open(): Promise<void> {
    generation += 1;
    const current = generation;
    connecting = true;
    update();
    try {
      const opened = await connect(deviceName(), handlersFor(current));
      if (current === generation && wanted) {
        link = opened;
        retryText = undefined;
        applyActive();
      } else {
        await disconnect(opened.room);
      }
    } finally {
      if (current === generation) {
        connecting = false;
      }
    }
  }
  const failed = (error: unknown) => {
    stop();
    link = undefined;
    pending?.stop();
    pending = undefined;
    update();
    const message = error instanceof Error ? error.message : String(error);
    setErrorLine(`ошибка: ${message}`);
  };
  button.addEventListener("click", async () => {
    if (wanted) {
      return;
    }
    button.disabled = true;
    try {
      wanted = true;
      setConnected(true);
      unlockSignals();
      pending = await captureMicrophone();
      if (!wanted) {
        pending.stop();
        pending = undefined;
        return;
      }
      await open();
    } catch (error) {
      failed(error);
    } finally {
      button.disabled = false;
    }
  });
  for (const leaveButton of leaveButtons) {
    leaveButton.addEventListener("click", async () => {
      if (!wanted) {
        return;
      }
      leaveButton.disabled = true;
      try {
        await leave();
      } catch (error) {
        failed(error);
      } finally {
        leaveButton.disabled = false;
      }
    });
  }
  activateButton.addEventListener("click", async () => {
    const current = link;
    if (current === undefined) {
      return;
    }
    activateButton.disabled = true;
    try {
      pending?.stop();
      pending = await captureMicrophone();
      const result = await act(current.room, "voca.claim", {});
      if (!result.ok) {
        pending?.stop();
        pending = undefined;
        setErrorLine(`ошибка: ${result.error}`);
      } else if (active === current.room.localParticipant.identity) {
        applyActive();
      }
    } catch (error) {
      setErrorLine(
        `ошибка: ${error instanceof Error ? error.message : String(error)}`,
      );
    } finally {
      activateButton.disabled = false;
    }
  });
  retryButton.addEventListener("click", () => {
    void reconnectNow();
  });
  openChatButton.addEventListener("click", () => openPanel("history"));
  microphoneButton.addEventListener("click", () => {
    setMicrophone(!microphone);
  });
  update();
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
