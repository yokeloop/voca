import {
  ConnectionState,
  DisconnectReason,
  type LocalAudioTrack,
} from "livekit-client";
import { mountModels } from "./models";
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
} from "./room";
import {
  chime,
  errorLine,
  render,
  replaceHistory,
  replaceTasks,
  setActive,
  setCards,
  setConnected,
  setErrorLine,
  setMicrophoneLabel,
  setMode,
  setModeAction,
  setState,
  setTaskActions,
  stateLabel,
  unlockChime,
  upsertSegment,
  upsertTask,
} from "./ui";

const DELAYS = [1000, 2000, 4000, 8000, 15000];
const LEAVE_DELAY_MS = 250;
const FINAL_REASONS = new Set<DisconnectReason>([
  DisconnectReason.DUPLICATE_IDENTITY,
  DisconnectReason.PARTICIPANT_REMOVED,
]);

const app = document.querySelector<HTMLElement>("#app");
if (app) {
  const {
    connect: button,
    activate: activateButton,
    microphone: microphoneButton,
  } = render(app);
  mountModels(app, () => {});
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
  let cardsState: CardsState | undefined;
  let micChain: Promise<void> = Promise.resolve();
  const update = () =>
    setState(
      stateLabel(
        connection,
        agent,
        mode,
        active === undefined
          ? undefined
          : active === link?.room.localParticipant.identity,
      ),
    );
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
        setMicrophoneLabel(microphone);
        setErrorLine(errorLine(cardsState));
      } catch (error) {
        track?.stop();
        console.warn("microphone", error);
        setMicrophoneLabel(false);
        setErrorLine("микрофон выключен — нажмите «Активировать»");
      }
    } else if (!mine) {
      if (published) {
        await current.unpublishMicrophone();
        if (link !== current) {
          return;
        }
        published = false;
      }
      pending?.stop();
      pending = undefined;
    }
    setActive(mine && published);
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
    setConnected(false);
  };
  const scheduleReconnect = () => {
    clearTimeout(timer);
    const delay = DELAYS[Math.min(attempt, DELAYS.length - 1)];
    attempt += 1;
    setState(`переподключение через ${delay / 1000} с (попытка ${attempt})`);
    timer = setTimeout(async () => {
      timer = undefined;
      if (!wanted) {
        return;
      }
      try {
        await open();
        attempt = 0;
      } catch (error) {
        console.warn("reconnect", error);
        if (wanted) {
          scheduleReconnect();
        }
      }
    }, delay);
  };
  const handlersFor = (current: number): Handlers => {
    const live = () => current === generation;
    return {
      transcript(transcript) {
        if (live()) {
          upsertSegment(transcript);
        }
      },
      cards(state) {
        if (live()) {
          const previous = mode;
          mode = state.mode;
          if (previous === "wait" && mode === "talk") {
            chime();
          }
          cardsState = state;
          setCards(state);
          setMode(mode);
          active = state.active;
          applyActive();
          update();
        }
      },
      history(items) {
        if (live()) {
          replaceHistory(items);
        }
      },
      tasks(cards) {
        if (live()) {
          replaceTasks(cards);
        }
      },
      task(card) {
        if (live()) {
          upsertTask(card);
        }
      },
      agentState(state) {
        if (live()) {
          agent = state;
          update();
        }
      },
      agentTrack() {},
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
          setActive(undefined);
          cardsState = undefined;
          setCards(undefined);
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
    microphone = enabled;
    setMicrophoneLabel(enabled);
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
    setActive(undefined);
    cardsState = undefined;
    setCards(undefined);
    update();
    if (current !== undefined) {
      await disconnect(current.room);
    }
  }
  async function open(): Promise<void> {
    generation += 1;
    const current = generation;
    connecting = true;
    try {
      const opened = await connect(deviceName(), handlersFor(current));
      if (current === generation && wanted) {
        link = opened;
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
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      if (!wanted) {
        wanted = true;
        setConnected(true);
        unlockChime();
        pending = await captureMicrophone();
        await open();
      } else {
        await leave();
      }
    } catch (error) {
      stop();
      link = undefined;
      pending?.stop();
      pending = undefined;
      setState(error instanceof Error ? error.message : String(error));
    } finally {
      button.disabled = false;
    }
  });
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
  microphoneButton.addEventListener("click", () => {
    setMicrophone(!microphone);
  });
  update();
}
