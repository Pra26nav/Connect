import type { QueryClient } from "@tanstack/react-query";
import type { CanvasDTO, ChannelDTO, LinkUnfurlDTO, MessageDTO } from "@connect/shared-types";

export type OptimisticStatus = "sending" | "queued" | "sent" | "failed";

export interface ClientMessage extends MessageDTO {
  client_status?: OptimisticStatus;
  error_message?: string;
}

export interface MessagePageCache {
  items: ClientMessage[];
  has_more: boolean;
  next_cursor?: string | null;
}

export const channelsQueryKey = (workspaceSlug: string | null) =>
  ["channels", workspaceSlug] as const;

export const messagesQueryKey = (workspaceSlug: string | null, channelId: string | null) =>
  ["messages", workspaceSlug, channelId] as const;

export const threadQueryKey = (
  workspaceSlug: string | null,
  channelId: string | null,
  threadRootId: string | null
) => ["thread", workspaceSlug, channelId, threadRootId] as const;

export const canvasQueryKey = (workspaceSlug: string | null, channelId: string | null) =>
  ["canvas", workspaceSlug, channelId] as const;

export function applyCanvasUpdatedToCache(
  queryClient: QueryClient,
  workspaceSlug: string,
  canvas: CanvasDTO
): void {
  queryClient.setQueryData<CanvasDTO>(canvasQueryKey(workspaceSlug, canvas.channel_id), canvas);
}

export function applyCanvasLockAcquiredToCache(
  queryClient: QueryClient,
  workspaceSlug: string,
  channelId: string,
  payload: { block_id?: string | null; lock_owner: string; lock_expires_at: string }
): void {
  queryClient.setQueryData<CanvasDTO>(canvasQueryKey(workspaceSlug, channelId), (prev) => {
    if (!prev) return prev;
    return {
      ...prev,
      lock_owner: payload.lock_owner,
      lock_expires_at: payload.lock_expires_at,
      blocks: payload.block_id
        ? prev.blocks.map((b) =>
            b.id === payload.block_id
              ? {
                  ...b,
                  lock_owner: payload.lock_owner,
                  lock_expires_at: payload.lock_expires_at,
                }
              : b
          )
        : prev.blocks,
    };
  });
}

export function applyCanvasLockReleasedToCache(
  queryClient: QueryClient,
  workspaceSlug: string,
  channelId: string,
  payload: { block_id?: string | null; released_by: string }
): void {
  queryClient.setQueryData<CanvasDTO>(canvasQueryKey(workspaceSlug, channelId), (prev) => {
    if (!prev) return prev;
    const nextBlocks = prev.blocks.map((b) => {
      if (payload.block_id) {
        return b.id === payload.block_id
          ? { ...b, lock_owner: null, lock_expires_at: null }
          : b;
      }
      return b.lock_owner === payload.released_by
        ? { ...b, lock_owner: null, lock_expires_at: null }
        : b;
    });
    const remainingLocked = nextBlocks.find((b) => Boolean(b.lock_owner));
    return {
      ...prev,
      blocks: nextBlocks,
      lock_owner: remainingLocked?.lock_owner ?? null,
      lock_expires_at: remainingLocked?.lock_expires_at ?? null,
    };
  });
}

function mergeChronologicalMessage(
  existing: ClientMessage[],
  incoming: ClientMessage
): ClientMessage[] {
  const matchIdx = existing.findIndex(
    (m) =>
      m.id === incoming.id ||
      (incoming.client_msg_id && m.client_msg_id === incoming.client_msg_id)
  );

  if (matchIdx >= 0) {
    const copy = [...existing];
    copy[matchIdx] = incoming;
    return sortMessagesChronologically(copy);
  }
  return sortMessagesChronologically([...existing, incoming]);
}

export function sortMessagesChronologically(items: ClientMessage[]): ClientMessage[] {
  return [...items].sort((a, b) => {
    const aPending = a.seq <= 0;
    const bPending = b.seq <= 0;
    if (aPending !== bPending) return aPending ? 1 : -1;
    if (a.seq !== b.seq) return a.seq - b.seq;
    return a.created_at.localeCompare(b.created_at);
  });
}

export function upsertOptimisticMessage(
  queryClient: QueryClient,
  workspaceSlug: string,
  channelId: string,
  optimistic: ClientMessage
): void {
  const key = optimistic.thread_root_id
    ? threadQueryKey(workspaceSlug, channelId, optimistic.thread_root_id)
    : messagesQueryKey(workspaceSlug, channelId);

  queryClient.setQueryData<MessagePageCache>(key, (prev) => {
    const current = prev ?? { items: [], has_more: false, next_cursor: null };
    return {
      ...current,
      items: mergeChronologicalMessage(current.items, optimistic),
    };
  });
}

export function updateOptimisticStatus(
  queryClient: QueryClient,
  workspaceSlug: string,
  channelId: string,
  clientMsgId: string,
  status: OptimisticStatus,
  options?: { errorMessage?: string; threadRootId?: string | null }
): void {
  const key = options?.threadRootId
    ? threadQueryKey(workspaceSlug, channelId, options.threadRootId)
    : messagesQueryKey(workspaceSlug, channelId);

  queryClient.setQueryData<MessagePageCache>(key, (prev) => {
    if (!prev) return prev;
    return {
      ...prev,
      items: prev.items.map((item) =>
        item.client_msg_id === clientMsgId
          ? {
              ...item,
              status,
              client_status: status,
              error_message: options?.errorMessage,
            }
          : item
      ),
    };
  });
}

export function removeOptimisticMessage(
  queryClient: QueryClient,
  workspaceSlug: string,
  channelId: string,
  clientMsgId: string,
  threadRootId?: string | null
): void {
  const key = threadRootId
    ? threadQueryKey(workspaceSlug, channelId, threadRootId)
    : messagesQueryKey(workspaceSlug, channelId);

  queryClient.setQueryData<MessagePageCache>(key, (prev) => {
    if (!prev) return prev;
    return {
      ...prev,
      items: prev.items.filter((item) => item.client_msg_id !== clientMsgId),
    };
  });
}

export function applyConfirmedMessageToCache(
  queryClient: QueryClient,
  workspaceSlug: string,
  incoming: MessageDTO,
  options: {
    activeChannelId: string | null;
    currentUserId: string | null;
    replayed?: boolean;
  }
): void {
  const confirmed: ClientMessage = {
    ...incoming,
    status: "sent",
    client_status: "sent",
    error_message: undefined,
  };

  if (incoming.thread_root_id) {
    let wasAlreadyConfirmed = false;
    queryClient.setQueryData<MessagePageCache>(
      threadQueryKey(workspaceSlug, incoming.channel_id, incoming.thread_root_id),
      (prev) => {
        if (!prev) {
          return { items: [confirmed], has_more: false, next_cursor: null };
        }
        wasAlreadyConfirmed = prev.items.some(
          (item) => item.id === confirmed.id && item.client_status !== "sending"
        );
        return {
          ...prev,
          items: mergeChronologicalMessage(prev.items, confirmed),
        };
      }
    );

    if (!options.replayed && !wasAlreadyConfirmed) {
      queryClient.setQueryData<MessagePageCache>(
        messagesQueryKey(workspaceSlug, incoming.channel_id),
        (prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            items: prev.items.map((m) =>
              m.id === incoming.thread_root_id
                ? { ...m, reply_count: m.reply_count + 1 }
                : m
            ),
          };
        }
      );
    }
  } else {
    queryClient.setQueryData<MessagePageCache>(
      messagesQueryKey(workspaceSlug, incoming.channel_id),
      (prev) => {
        if (!prev) {
          return { items: [confirmed], has_more: false, next_cursor: null };
        }
        return {
          ...prev,
          items: mergeChronologicalMessage(prev.items, confirmed),
        };
      }
    );
  }

  queryClient.setQueryData<ChannelDTO[]>(channelsQueryKey(workspaceSlug), (prev) => {
    if (!prev) return prev;
    return prev.map((ch) => {
      if (ch.id !== incoming.channel_id) return ch;
      const isUnreadIncrement =
        !options.replayed &&
        incoming.channel_id !== options.activeChannelId &&
        incoming.author_id !== options.currentUserId &&
        incoming.seq > ch.last_seq;

      return {
        ...ch,
        last_seq: Math.max(ch.last_seq, incoming.seq),
        last_message: incoming.thread_root_id
          ? ch.last_message
          : {
              message_id: incoming.id,
              seq: incoming.seq,
              author_id: incoming.author_id,
              text: incoming.text,
              created_at: incoming.created_at,
            },
        unread_count: isUnreadIncrement ? ch.unread_count + 1 : ch.unread_count,
      };
    });
  });
}

export function prependOlderMessagesToCache(
  queryClient: QueryClient,
  workspaceSlug: string,
  channelId: string,
  olderItems: MessageDTO[],
  hasMore: boolean,
  nextCursor?: string | null
): void {
  queryClient.setQueryData<MessagePageCache>(
    messagesQueryKey(workspaceSlug, channelId),
    (prev) => {
      const current = prev ?? { items: [], has_more: false, next_cursor: null };
      let merged = current.items;
      for (const msg of olderItems) {
        merged = mergeChronologicalMessage(merged, { ...msg, client_status: "sent" });
      }
      return {
        items: merged,
        has_more: hasMore,
        next_cursor: nextCursor ?? null,
      };
    }
  );
}

function mapAcrossChannelAndThread(
  queryClient: QueryClient,
  workspaceSlug: string,
  channelId: string,
  updater: (msg: ClientMessage) => ClientMessage
): void {
  queryClient.setQueryData<MessagePageCache>(
    messagesQueryKey(workspaceSlug, channelId),
    (prev) => (prev ? { ...prev, items: prev.items.map(updater) } : prev)
  );
  queryClient.setQueriesData<MessagePageCache>(
    { queryKey: ["thread", workspaceSlug, channelId] },
    (prev) => (prev ? { ...prev, items: prev.items.map(updater) } : prev)
  );
}

export function applyUpdatedMessageToCache(
  queryClient: QueryClient,
  workspaceSlug: string,
  updated: MessageDTO
): void {
  mapAcrossChannelAndThread(queryClient, workspaceSlug, updated.channel_id, (m) =>
    m.id === updated.id ? { ...updated, client_status: "sent" } : m
  );
}

export function applySoftDeletedMessageToCache(
  queryClient: QueryClient,
  workspaceSlug: string,
  channelId: string,
  messageId: string,
  deletedAt: string
): void {
  mapAcrossChannelAndThread(queryClient, workspaceSlug, channelId, (m) =>
    m.id === messageId
      ? { ...m, is_deleted: true, deleted_at: deletedAt, text: "" }
      : m
  );
}

export function applyReactionUpdatedToCache(
  queryClient: QueryClient,
  workspaceSlug: string,
  channelId: string,
  messageId: string,
  reactions: Record<string, number>
): void {
  mapAcrossChannelAndThread(queryClient, workspaceSlug, channelId, (m) =>
    m.id === messageId ? { ...m, reactions } : m
  );
}

export function applyUnfurlsUpdatedToCache(
  queryClient: QueryClient,
  workspaceSlug: string,
  channelId: string,
  messageId: string,
  unfurls: LinkUnfurlDTO[]
): void {
  mapAcrossChannelAndThread(queryClient, workspaceSlug, channelId, (m) =>
    m.id === messageId ? { ...m, unfurls } : m
  );
}

export function applyChannelUnreadToCache(
  queryClient: QueryClient,
  workspaceSlug: string,
  channelId: string,
  lastSeq: number,
  unreadCount?: number
): void {
  queryClient.setQueryData<ChannelDTO[]>(channelsQueryKey(workspaceSlug), (prev) => {
    if (!prev) return prev;
    return prev.map((ch) => {
      if (ch.id !== channelId) return ch;
      const nextLastSeq = Math.max(ch.last_seq, lastSeq);
      const computedUnread =
        unreadCount !== undefined
          ? unreadCount
          : Math.max(0, nextLastSeq - (ch.last_read_seq ?? 0));
      return {
        ...ch,
        last_seq: nextLastSeq,
        unread_count: computedUnread,
      };
    });
  });
}
