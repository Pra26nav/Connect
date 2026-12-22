import { useEffect, useRef } from "react";
import type { QueryClient } from "@tanstack/react-query";
import type { ClientWSFrame, ServerWSFrame } from "@connect/shared-types";
import {
  applyCanvasLockAcquiredToCache,
  applyCanvasLockReleasedToCache,
  applyCanvasUpdatedToCache,
  applyChannelUnreadToCache,
  applyConfirmedMessageToCache,
  applyReactionUpdatedToCache,
  applySoftDeletedMessageToCache,
  applyUnfurlsUpdatedToCache,
  applyUpdatedMessageToCache,
  channelsQueryKey,
} from "./cache";
import { applyTenantTheme } from "./themeInjector";
import { useAppStore, type WSStatus } from "../stores/appStore";

function resolveWsBase(): string {
  const explicit = import.meta.env.VITE_WS_URL;
  if (explicit) return explicit;
  if (typeof window !== "undefined") {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${proto}//${window.location.host}`;
  }
  return "ws://localhost:8000";
}

const WS_BASE = resolveWsBase();
const PRESENCE_HEARTBEAT_MS = 25_000;
const TYPING_EXPIRY_MS = 5_000;

interface SocketCallbacks {
  onStatusChange: (status: WSStatus) => void;
  onFrame: (frame: ServerWSFrame) => void;
}

export type HuddleSignalFrame = Extract<
  ServerWSFrame,
  { type: "huddle.offer" | "huddle.answer" | "huddle.ice" }
>;

export class RealtimeSocketClient {
  private ws: WebSocket | null = null;
  private attempt = 0;
  private reconnectTimer: number | null = null;
  private pingTimer: number | null = null;
  private presenceTimer: number | null = null;
  private manuallyClosed = false;
  private activeChannelIds = new Set<string>();
  private lastSeqByChannel = new Map<string, number>();
  private huddleSignalListeners = new Set<(frame: HuddleSignalFrame) => void>();

  onHuddleSignal(listener: (frame: HuddleSignalFrame) => void): () => void {
    this.huddleSignalListeners.add(listener);
    return () => {
      this.huddleSignalListeners.delete(listener);
    };
  }

  emitHuddleSignal(frame: HuddleSignalFrame): void {
    for (const listener of this.huddleSignalListeners) {
      listener(frame);
    }
  }

  constructor(
    private readonly token: string,
    private readonly callbacks: SocketCallbacks
  ) {}

  connect(): void {
    this.manuallyClosed = false;
    this.openSocket();
  }

  disconnect(): void {
    this.manuallyClosed = true;
    this.clearTimers();
    if (this.ws) {
      this.ws.close(1000, "Client disconnect");
      this.ws = null;
    }
    this.callbacks.onStatusChange("disconnected");
  }

  seedChannelLastSeq(channelId: string, seq: number): void {
    const prev = this.lastSeqByChannel.get(channelId) ?? 0;
    if (seq > prev) {
      this.lastSeqByChannel.set(channelId, seq);
    }
  }

  subscribeChannel(channelId: string): void {
    this.activeChannelIds.add(channelId);
    if (this.ws?.readyState === WebSocket.OPEN) {
      const lastSeq = this.lastSeqByChannel.get(channelId);
      const frame: ClientWSFrame =
        lastSeq !== undefined
          ? { type: "channel.subscribe", channel_id: channelId, last_seq: lastSeq }
          : { type: "channel.subscribe", channel_id: channelId };
      this.ws.send(JSON.stringify(frame));
    }
  }

  unsubscribeChannel(channelId: string): void {
    this.activeChannelIds.delete(channelId);
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: "channel.unsubscribe", channel_id: channelId }));
    }
  }

  sendFrame(frame: ClientWSFrame): boolean {
    if (this.ws?.readyState !== WebSocket.OPEN) {
      return false;
    }
    this.ws.send(JSON.stringify(frame));
    return true;
  }

  private sendPresenceHeartbeat(): void {
    if (this.ws?.readyState !== WebSocket.OPEN) return;
    const status =
      typeof document !== "undefined" && document.visibilityState === "hidden"
        ? "away"
        : "online";
    this.ws.send(
      JSON.stringify({
        type: "presence.heartbeat",
        status,
      } satisfies ClientWSFrame)
    );
  }

  private openSocket(): void {
    this.clearTimers();
    this.callbacks.onStatusChange(this.attempt > 0 ? "reconnecting" : "connecting");

    const ws = new WebSocket(`${WS_BASE}/ws?token=${encodeURIComponent(this.token)}`);
    this.ws = ws;

    ws.onopen = () => {
      this.attempt = 0;
      this.callbacks.onStatusChange("connected");

      for (const channelId of this.activeChannelIds) {
        const lastSeq = this.lastSeqByChannel.get(channelId);
        const subFrame: ClientWSFrame =
          lastSeq !== undefined
            ? { type: "channel.subscribe", channel_id: channelId, last_seq: lastSeq }
            : { type: "channel.subscribe", channel_id: channelId };
        ws.send(JSON.stringify(subFrame));
      }

      this.sendPresenceHeartbeat();
      this.presenceTimer = window.setInterval(() => {
        this.sendPresenceHeartbeat();
      }, PRESENCE_HEARTBEAT_MS);

      this.pingTimer = window.setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(
            JSON.stringify({
              type: "ws.ping",
              timestamp: new Date().toISOString(),
            } satisfies ClientWSFrame)
          );
        }
      }, 25_000);
    };

    ws.onmessage = (event) => {
      try {
        const frame = JSON.parse(event.data) as ServerWSFrame;
        if (frame.type === "message.created") {
          this.seedChannelLastSeq(frame.channel_id, frame.message.seq);
        } else if (frame.type === "channel.subscribed") {
          if (!this.lastSeqByChannel.has(frame.channel_id)) {
            this.lastSeqByChannel.set(frame.channel_id, frame.last_seq);
          }
        } else if (frame.type === "channel.catchup_complete") {
          this.seedChannelLastSeq(frame.channel_id, frame.last_seq);
        }
        this.callbacks.onFrame(frame);
      } catch {
        // Ignore malformed frames
      }
    };

    ws.onclose = (event) => {
      this.clearTimers();
      if (this.manuallyClosed || event.code === 4401 || event.code === 4403) {
        this.callbacks.onStatusChange("disconnected");
        return;
      }
      this.scheduleReconnect();
    };

    ws.onerror = () => {
      // onclose handles reconnect backoff
    };
  }

  private scheduleReconnect(): void {
    const capMs = Math.min(30_000, 500 * 2 ** this.attempt);
    const delayMs = Math.round(capMs * (0.5 + Math.random() * 0.5));
    this.attempt += 1;
    this.callbacks.onStatusChange("reconnecting");

    this.reconnectTimer = window.setTimeout(() => {
      if (!this.manuallyClosed) {
        this.openSocket();
      }
    }, delayMs);
  }

  private clearTimers(): void {
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.pingTimer !== null) {
      window.clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
    if (this.presenceTimer !== null) {
      window.clearInterval(this.presenceTimer);
      this.presenceTimer = null;
    }
  }
}

export function useRealtimeSync(
  queryClient: QueryClient,
  options: {
    accessToken: string | null;
    workspaceSlug: string | null;
    activeChannelId: string | null;
    currentUserId: string | null;
    onAck?: (clientMsgId: string, ok: boolean, error?: string) => void;
  }
): RealtimeSocketClient | null {
  const clientRef = useRef<RealtimeSocketClient | null>(null);
  const typingExpiryRef = useRef<Map<string, number>>(new Map());
  const { accessToken, workspaceSlug, activeChannelId } = options;

  const latestRef = useRef(options);
  latestRef.current = options;

  const setWsStatus = useAppStore((s) => s.setWsStatus);
  const setTypingUser = useAppStore((s) => s.setTypingUser);
  const setPresence = useAppStore((s) => s.setPresence);
  const setHuddleState = useAppStore((s) => s.setHuddleState);
  const setHuddleError = useAppStore((s) => s.setHuddleError);
  const setActiveHuddleChannelId = useAppStore((s) => s.setActiveHuddleChannelId);
  const announce = useAppStore((s) => s.announce);
  const announceAlert = useAppStore((s) => s.announceAlert);

  useEffect(() => {
    if (!accessToken || !workspaceSlug) {
      clientRef.current?.disconnect();
      clientRef.current = null;
      return;
    }

    const expiryTimers = typingExpiryRef.current;

    const clearTypingExpiry = (channelId: string, userId: string) => {
      const k = `${channelId}:${userId}`;
      const existing = expiryTimers.get(k);
      if (existing !== undefined) {
        window.clearTimeout(existing);
        expiryTimers.delete(k);
      }
    };

    const client = new RealtimeSocketClient(accessToken, {
      onStatusChange: (status) => setWsStatus(status),
      onFrame: (frame) => {
        const ctx = latestRef.current;
        if (!ctx.workspaceSlug) return;

        if (frame.type === "message.created") {
          applyConfirmedMessageToCache(queryClient, ctx.workspaceSlug, frame.message, {
            activeChannelId: ctx.activeChannelId,
            currentUserId: ctx.currentUserId,
            replayed: frame.replayed,
          });
          if (frame.message.client_msg_id) {
            ctx.onAck?.(frame.message.client_msg_id, true);
          }
          if (frame.message.author_id !== ctx.currentUserId && !frame.replayed) {
            announce(`New message: ${frame.message.text.slice(0, 120)}`);
          }
        } else if (frame.type === "message.ack") {
          applyConfirmedMessageToCache(queryClient, ctx.workspaceSlug, frame.message, {
            activeChannelId: ctx.activeChannelId,
            currentUserId: ctx.currentUserId,
          });
          if (frame.client_msg_id) {
            ctx.onAck?.(frame.client_msg_id, true);
          }
        } else if (frame.type === "message.updated") {
          applyUpdatedMessageToCache(queryClient, ctx.workspaceSlug, frame.message);
        } else if (frame.type === "message.deleted") {
          applySoftDeletedMessageToCache(
            queryClient,
            ctx.workspaceSlug,
            frame.channel_id,
            frame.message_id,
            frame.deleted_at
          );
        } else if (frame.type === "channel.unread") {
          applyChannelUnreadToCache(
            queryClient,
            ctx.workspaceSlug,
            frame.channel_id,
            frame.last_seq,
            frame.unread_count
          );
        } else if (frame.type === "channel.created") {
          queryClient.setQueryData(
            channelsQueryKey(ctx.workspaceSlug),
            (prev: Array<{ id: string }> | undefined) =>
              prev && !prev.some((c) => c.id === frame.channel.id)
                ? [...prev, frame.channel]
                : prev
          );
        } else if (frame.type === "reaction.updated") {
          applyReactionUpdatedToCache(
            queryClient,
            ctx.workspaceSlug,
            frame.channel_id,
            frame.message_id,
            frame.reactions
          );
        } else if (frame.type === "message.unfurls_updated") {
          applyUnfurlsUpdatedToCache(
            queryClient,
            ctx.workspaceSlug,
            frame.channel_id,
            frame.message_id,
            frame.unfurls
          );
        } else if (frame.type === "presence.update") {
          setPresence(frame.user_id, frame.status);
        } else if (frame.type === "workspace.theme_updated") {
          applyTenantTheme(frame.theme);
        } else if (frame.type === "typing.start") {
          if (frame.user_id !== ctx.currentUserId) {
            setTypingUser(frame.channel_id, frame.user_id, true);
            clearTypingExpiry(frame.channel_id, frame.user_id);
            const t = window.setTimeout(() => {
              expiryTimers.delete(`${frame.channel_id}:${frame.user_id}`);
              setTypingUser(frame.channel_id, frame.user_id, false);
            }, TYPING_EXPIRY_MS);
            expiryTimers.set(`${frame.channel_id}:${frame.user_id}`, t);
          }
        } else if (frame.type === "typing.stop") {
          clearTypingExpiry(frame.channel_id, frame.user_id);
          setTypingUser(frame.channel_id, frame.user_id, false);
        } else if (frame.type === "huddle.state") {
          setHuddleState(
            frame.channel_id,
            frame.participants,
            frame.max_participants,
            frame.ice_servers
          );
          const currentHuddleCh = useAppStore.getState().activeHuddleChannelId;
          if (
            currentHuddleCh === frame.channel_id &&
            ctx.currentUserId &&
            !frame.participants.some((p) => p.user_id === ctx.currentUserId)
          ) {
            setActiveHuddleChannelId(null);
          }
        } else if (
          frame.type === "huddle.offer" ||
          frame.type === "huddle.answer" ||
          frame.type === "huddle.ice"
        ) {
          client.emitHuddleSignal(frame);
        } else if (frame.type === "ws.error" && frame.code?.startsWith("HUDDLE_")) {
          setHuddleError(frame.message);
          announceAlert(frame.message);
          if (frame.code === "HUDDLE_FULL" && frame.channel_id) {
            const activeHuddle = useAppStore.getState().activeHuddleChannelId;
            if (activeHuddle === frame.channel_id) {
              setActiveHuddleChannelId(null);
            }
          }
        } else if (frame.type === "canvas.updated") {
          applyCanvasUpdatedToCache(queryClient, ctx.workspaceSlug, frame.canvas);
        } else if (frame.type === "canvas.lock.acquired") {
          applyCanvasLockAcquiredToCache(
            queryClient,
            ctx.workspaceSlug,
            frame.channel_id,
            frame
          );
        } else if (frame.type === "canvas.lock.released") {
          applyCanvasLockReleasedToCache(
            queryClient,
            ctx.workspaceSlug,
            frame.channel_id,
            frame
          );
        }
      },
    });

    clientRef.current = client;
    client.connect();

    const handleVisibilityChange = () => {
      const status = document.visibilityState === "hidden" ? "away" : "online";
      client.sendFrame({ type: "presence.heartbeat", status });
    };
    document.addEventListener("visibilitychange", handleVisibilityChange);

    return () => {
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      for (const timer of expiryTimers.values()) {
        window.clearTimeout(timer);
      }
      expiryTimers.clear();
      client.disconnect();
      if (clientRef.current === client) {
        clientRef.current = null;
      }
    };
  }, [
    accessToken,
    workspaceSlug,
    queryClient,
    setWsStatus,
    setTypingUser,
    setPresence,
    setHuddleState,
    setHuddleError,
    setActiveHuddleChannelId,
    announce,
    announceAlert,
  ]);

  useEffect(() => {
    const client = clientRef.current;
    if (!client || !activeChannelId) return;
    client.subscribeChannel(activeChannelId);
    return () => {
      client.unsubscribeChannel(activeChannelId);
    };
  }, [activeChannelId, accessToken]);

  return clientRef.current;
}
