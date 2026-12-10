import {
  type ConnectionState,
  createLocalAudioTrack,
  type DisconnectReason,
  type LocalAudioTrack,
  type Participant,
  Room,
  RoomEvent,
  Track,
} from "livekit-client";
import { ClientTiming } from "./timing";

const DEVICE_RE = /^[a-z0-9-]{1,32}$/;
const DEVICE_KEY = "voca-device";
const AGENT_STATE = "lk.agent.state";
const METRICS_TOPIC = "voca.metrics";
const HISTORY_TOPIC = "voca.history";
const BAD_REQUEST = JSON.stringify({ ok: false, error: "неверный запрос" });

function answer(done: boolean): string {
  return JSON.stringify(
    done ? { ok: true } : { ok: false, error: "устаревшее подключение" },
  );
}

function muteRequest(payload: string): boolean {
  try {
    const request: unknown = JSON.parse(payload);
    return (
      typeof request === "object" &&
      request !== null &&
      !Array.isArray(request) &&
      Object.keys(request).length === 1 &&
      (request as Record<string, unknown>).enabled === false
    );
  } catch {
    return false;
  }
}

export interface Transcript {
  segment: string;
  who: string;
  text: string;
  final: boolean;
}

export type Mode = "off" | "wait" | "talk";

export interface CardsState {
  instructions_sha256: string;
  instructions_source: "fresh" | "last_valid";
  instructions_error: string | null;
  components: {
    stt: "ok" | "down";
    llm: "ok" | "down";
    tts: "ok" | "down";
  };
  mode: Mode;
  active: string | null;
}

export interface HistoryItem {
  id: string;
  at: number;
  who: "вы" | "агент" | "сжатие" | "инструмент";
  text: string;
  name?: string;
  skill?: boolean;
  status?: "done" | "error";
}

export type ToolStatus = "running" | "done" | "error" | "cancelled";

export interface ToolCall {
  call_id: string;
  name: string;
  text: string;
  skill: boolean;
  status: ToolStatus;
  at: number;
}

export type TaskStatus =
  | "queued"
  | "running"
  | "waiting_approval"
  | "waiting_answer"
  | "unknown"
  | "succeeded"
  | "failed";

export interface TaskApproval {
  description: string | null;
  command: string | null;
  choices: string[] | null;
  request_id: string | null;
}

export interface TaskQuestion {
  question: string;
  choices: string[];
}

export interface TaskCard {
  tool_call_id: string;
  status: TaskStatus;
  text: string;
  result: string | null;
  error: string | null;
  created_at: number;
  delivered_at: number | null;
  approval: TaskApproval | null;
  question: TaskQuestion | null;
}

export interface Handlers {
  transcript(transcript: Transcript): void;
  cards(state: CardsState): void;
  history(items: HistoryItem[]): void;
  tasks(cards: TaskCard[]): void;
  task(card: TaskCard): void;
  tool(call: ToolCall): void;
  agentState(state: string | undefined): void;
  agentTrack(track: MediaStreamTrack | undefined): void;
  connection(state: ConnectionState): void;
  disconnected(reason: DisconnectReason | undefined): void;
  microphone(enabled: false): boolean;
  leave(): boolean;
}

function randomDevice(): string {
  const alphabet = "abcdefghijklmnopqrstuvwxyz0123456789";
  const bytes = crypto.getRandomValues(new Uint8Array(8));
  return `browser-${Array.from(bytes, (byte) => alphabet[byte % alphabet.length]).join("")}`;
}

export function deviceName(): string {
  const fromQuery = new URLSearchParams(location.search).get("device");
  if (fromQuery !== null) {
    if (!DEVICE_RE.test(fromQuery)) {
      throw new Error(`device must match ${DEVICE_RE.source}`);
    }
    return fromQuery;
  }
  const stored = localStorage.getItem(DEVICE_KEY);
  if (stored !== null && DEVICE_RE.test(stored)) {
    return stored;
  }
  const device = randomDevice();
  localStorage.setItem(DEVICE_KEY, device);
  return device;
}

function isAgent(participant: Participant): boolean {
  return (
    participant.isAgent || participant.attributes[AGENT_STATE] !== undefined
  );
}

function reportAgent(
  participant: Participant,
  handlers: Handlers,
  onState: (state: string) => void,
): void {
  const state = participant.attributes[AGENT_STATE];
  if (state !== undefined) {
    handlers.agentState(state);
    onState(state);
  }
}

async function requestToken(
  device: string,
): Promise<{ token: string; url: string }> {
  const response = await fetch("/api/token", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ device }),
  });
  if (!response.ok) {
    throw new Error(`/api/token: ${response.status}`);
  }
  return (await response.json()) as { token: string; url: string };
}

export async function captureMicrophone(): Promise<LocalAudioTrack> {
  return createLocalAudioTrack({
    echoCancellation: true,
    noiseSuppression: true,
    autoGainControl: true,
  });
}

export interface Link {
  room: Room;
  publishMicrophone(track: LocalAudioTrack, enabled: boolean): Promise<void>;
  unpublishMicrophone(): Promise<void>;
}

export async function connect(
  device: string,
  handlers: Handlers,
): Promise<Link> {
  let timing: ClientTiming | null = null;
  const measure = (action: (t: ClientTiming) => void): void => {
    const current = timing;
    if (current === null) {
      return;
    }
    try {
      action(current);
    } catch (error) {
      console.warn(METRICS_TOPIC, error);
      timing = null;
      try {
        current.stop();
      } catch (stopError) {
        console.warn(METRICS_TOPIC, stopError);
      }
    }
  };
  const onState = (state: string): void => {
    measure((t) => t.agentState(state));
  };
  try {
    timing = new ClientTiming((m) => {
      room.localParticipant
        .sendText(JSON.stringify({ type: "client_e2e", ...m }), {
          topic: METRICS_TOPIC,
        })
        .catch((error) => console.warn(METRICS_TOPIC, error));
    });
  } catch (error) {
    console.warn(METRICS_TOPIC, error);
  }
  let credentials: { token: string; url: string };
  try {
    credentials = await requestToken(device);
  } catch (error) {
    measure((t) => t.stop());
    throw error;
  }
  const { token, url } = credentials;
  const room = new Room();
  room.registerTextStreamHandler(
    "lk.transcription",
    async (reader, { identity }) => {
      const attributes = reader.info.attributes ?? {};
      const segment = attributes["lk.segment_id"] ?? reader.info.id;
      const sender = room.remoteParticipants.get(identity);
      const who = sender !== undefined && isAgent(sender) ? "агент" : "вы";
      const final = attributes["lk.transcription_final"] === "true";
      let text = "";
      for await (const chunk of reader) {
        text += chunk;
        handlers.transcript({ segment, who, text, final });
      }
      handlers.transcript({
        segment,
        who,
        text,
        final: reader.info.attributes?.["lk.transcription_final"] === "true",
      });
    },
  );
  room.registerTextStreamHandler("voca.cards", async (reader) => {
    try {
      const message = JSON.parse(await reader.readAll());
      if (message.type === "state") {
        handlers.cards(message as CardsState);
      } else if (message.type === "tasks" && Array.isArray(message.tasks)) {
        handlers.tasks(message.tasks as TaskCard[]);
      } else if (message.type === "task") {
        handlers.task(message as TaskCard);
      } else if (
        message.type === "tool" &&
        typeof message.call_id === "string"
      ) {
        handlers.tool(message as ToolCall);
      }
    } catch (error) {
      console.warn("voca.cards", error);
    }
  });
  room.registerTextStreamHandler(HISTORY_TOPIC, async (reader) => {
    try {
      const message = JSON.parse(await reader.readAll());
      if (message.type === "history" && Array.isArray(message.items)) {
        handlers.history(message.items as HistoryItem[]);
      }
    } catch (error) {
      console.warn("voca.history", error);
    }
  });
  room.registerRpcMethod("voca.microphone", async (data) => {
    if (!muteRequest(data.payload)) {
      return BAD_REQUEST;
    }
    return answer(handlers.microphone(false));
  });
  room.registerRpcMethod("voca.leave", async () => answer(handlers.leave()));
  room.on(RoomEvent.TrackSubscribed, (track, _publication, participant) => {
    if (track.kind === Track.Kind.Audio && isAgent(participant)) {
      document.body.append(track.attach());
      measure((t) => t.addAgent(track.mediaStreamTrack));
      handlers.agentTrack(track.mediaStreamTrack);
    }
  });
  room.on(RoomEvent.TrackUnsubscribed, (track, _publication, participant) => {
    if (track.kind === Track.Kind.Audio && isAgent(participant)) {
      handlers.agentTrack(undefined);
    }
    for (const element of track.detach()) {
      element.remove();
    }
  });
  room.on(RoomEvent.ParticipantAttributesChanged, (_changed, participant) => {
    reportAgent(participant, handlers, onState);
  });
  room.on(RoomEvent.ParticipantConnected, (participant) => {
    reportAgent(participant, handlers, onState);
  });
  room.on(RoomEvent.ParticipantDisconnected, (participant) => {
    if (isAgent(participant)) {
      handlers.agentState(undefined);
      handlers.agentTrack(undefined);
    }
  });
  room.on(RoomEvent.ConnectionStateChanged, (state) => {
    handlers.connection(state);
  });
  room.on(RoomEvent.Disconnected, (reason) => {
    measure((t) => t.stop());
    handlers.disconnected(reason);
  });
  try {
    await room.connect(url, token);
  } catch (error) {
    measure((t) => t.stop());
    throw error;
  }
  try {
    for (const participant of room.remoteParticipants.values()) {
      reportAgent(participant, handlers, onState);
    }
  } catch (error) {
    measure((t) => t.stop());
    await room.disconnect();
    throw error;
  }
  return {
    room,
    async publishMicrophone(track, enabled) {
      if (!enabled) {
        await track.mute();
      }
      await room.localParticipant.publishTrack(track);
      measure((t) => t.start(track.mediaStreamTrack));
    },
    async unpublishMicrophone() {
      const track = room.localParticipant.getTrackPublication(
        Track.Source.Microphone,
      )?.track;
      if (track !== undefined) {
        await room.localParticipant.unpublishTrack(track, true);
      }
    },
  };
}

export async function disconnect(room: Room): Promise<void> {
  await room.disconnect();
}

export async function setTrackMuted(
  room: Room,
  enabled: boolean,
): Promise<void> {
  const track = room.localParticipant.getTrackPublication(
    Track.Source.Microphone,
  )?.track;
  if (track === undefined) {
    return;
  }
  if (enabled) {
    await track.unmute();
  } else {
    await track.mute();
  }
}

export interface ActionResult {
  ok: boolean;
  error?: string;
}

export async function act(
  room: Room,
  method:
    | "voca.approve"
    | "voca.cancel_task"
    | "voca.activation"
    | "voca.claim",
  payload: Record<string, string>,
): Promise<ActionResult> {
  const agent = [...room.remoteParticipants.values()].find(isAgent);
  if (agent === undefined) {
    return { ok: false, error: "агент не в комнате" };
  }
  try {
    const response = await room.localParticipant.performRpc({
      destinationIdentity: agent.identity,
      method,
      payload: JSON.stringify(payload),
      responseTimeout: 45000,
    });
    return JSON.parse(response) as ActionResult;
  } catch (error) {
    return { ok: false, error: String(error) };
  }
}
