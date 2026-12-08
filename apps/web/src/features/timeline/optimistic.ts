import { useCallback, useRef } from "react";
import type { QueryClient } from "@tanstack/react-query";
import type { MessageAttachmentDTO } from "@connect/shared-types";
import { apiClient, ApiError } from "../../lib/api";
import {
  updateOptimisticStatus,
  upsertOptimisticMessage,
  type ClientMessage,
} from "../../lib/cache";
import { enqueueOutboxMessage, listOutboxMessages } from "../../lib/outbox";
import type { RealtimeSocketClient } from "../../lib/ws-client";

export interface UseOptimisticSendParams {
  queryClient: QueryClient;
  workspaceSlug: string | null;
  accessToken: string | null;
  activeWorkspaceId: string | null;
  activeChannelId: string | null;
  currentUserId: string | null;
  isOnline: boolean;
  socketClient: RealtimeSocketClient | null;
  announceAlert: (msg: string) => void;
  onOutboxCountChange: (count: number) => void;
}

export function buildOptimisticMessage(params: {
  clientMsgId: string;
  workspaceId: string;
  channelId: string;
  authorId: string;
  text: string;
  threadRootId: string | null;
  attachments: MessageAttachmentDTO[];
}): ClientMessage {
  return {
    id: `optimistic:${params.clientMsgId}`,
    workspace_id: params.workspaceId,
    channel_id: params.channelId,
    seq: 0,
    author_id: params.authorId,
    text: params.text,
    status: "sending",
    client_status: "sending",
    client_msg_id: params.clientMsgId,
    thread_root_id: params.threadRootId,
    reply_count: 0,
    attachments: params.attachments,
    reactions: {},
    schema_version: 1,
    created_at: new Date().toISOString(),
  };
}

export function useOptimisticSend({
  queryClient,
  workspaceSlug,
  accessToken,
  activeWorkspaceId,
  activeChannelId,
  currentUserId,
  isOnline,
  socketClient,
  announceAlert,
  onOutboxCountChange,
}: UseOptimisticSendParams) {
  const pendingAckTimers = useRef<Map<string, number>>(new Map());

  const clearAckTimer = useCallback((clientMsgId: string) => {
    const timer = pendingAckTimers.current.get(clientMsgId);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      pendingAckTimers.current.delete(clientMsgId);
    }
  }, []);

  const sendMessage = useCallback(
    async (
      text: string,
      options?: {
        existingClientMsgId?: string;
        threadRootId?: string | null;
        attachments?: MessageAttachmentDTO[];
      }
    ) => {
      if (!workspaceSlug || !accessToken || !activeChannelId || !currentUserId) return;

      const clientMsgId = options?.existingClientMsgId ?? crypto.randomUUID();
      const threadRootId = options?.threadRootId ?? null;
      const attachments = options?.attachments ?? [];

      if (options?.existingClientMsgId) {
        updateOptimisticStatus(
          queryClient,
          workspaceSlug,
          activeChannelId,
          clientMsgId,
          "sending",
          { threadRootId }
        );
      } else {
        const optimistic = buildOptimisticMessage({
          clientMsgId,
          workspaceId: activeWorkspaceId ?? "",
          channelId: activeChannelId,
          authorId: currentUserId,
          text,
          threadRootId,
          attachments,
        });
        upsertOptimisticMessage(queryClient, workspaceSlug, activeChannelId, optimistic);
      }

      if (!isOnline) {
        await enqueueOutboxMessage({
          client_msg_id: clientMsgId,
          workspace_slug: workspaceSlug,
          workspace_id: activeWorkspaceId ?? "",
          channel_id: activeChannelId,
          author_id: currentUserId,
          text,
          thread_root_id: threadRootId,
          attachments,
          created_at: new Date().toISOString(),
          attempts: 0,
        });
        updateOptimisticStatus(
          queryClient,
          workspaceSlug,
          activeChannelId,
          clientMsgId,
          "queued",
          { threadRootId }
        );
        const queued = await listOutboxMessages(workspaceSlug);
        onOutboxCountChange(queued.length);
        return;
      }

      const sentViaWs =
        attachments.length === 0 &&
        (socketClient?.sendFrame({
          type: "message.send",
          channel_id: activeChannelId,
          text,
          client_msg_id: clientMsgId,
          thread_root_id: threadRootId,
        }) ??
          false);

      if (sentViaWs) {
        const timeoutId = window.setTimeout(() => {
          pendingAckTimers.current.delete(clientMsgId);
          updateOptimisticStatus(
            queryClient,
            workspaceSlug,
            activeChannelId,
            clientMsgId,
            "failed",
            {
              errorMessage: "Timed out waiting for server confirmation",
              threadRootId,
            }
          );
          announceAlert("Message failed to send. Press Retry to resend.");
        }, 8000);
        pendingAckTimers.current.set(clientMsgId, timeoutId);
        return;
      }

      try {
        const confirmed = await apiClient.sendMessage(
          workspaceSlug,
          accessToken,
          activeChannelId,
          {
            text,
            client_msg_id: clientMsgId,
            thread_root_id: threadRootId,
            attachments,
          }
        );
        upsertOptimisticMessage(queryClient, workspaceSlug, activeChannelId, {
          ...confirmed,
          status: "sent",
          client_status: "sent",
        });
      } catch (err) {
        if (!(err instanceof ApiError)) {
          await enqueueOutboxMessage({
            client_msg_id: clientMsgId,
            workspace_slug: workspaceSlug,
            workspace_id: activeWorkspaceId ?? "",
            channel_id: activeChannelId,
            author_id: currentUserId,
            text,
            thread_root_id: threadRootId,
            attachments,
            created_at: new Date().toISOString(),
            attempts: 1,
            last_error: err instanceof Error ? err.message : "Network error",
          });
          updateOptimisticStatus(
            queryClient,
            workspaceSlug,
            activeChannelId,
            clientMsgId,
            "queued",
            { threadRootId }
          );
          const queued = await listOutboxMessages(workspaceSlug);
          onOutboxCountChange(queued.length);
          return;
        }
        const msg = err.message;
        updateOptimisticStatus(
          queryClient,
          workspaceSlug,
          activeChannelId,
          clientMsgId,
          "failed",
          { errorMessage: msg, threadRootId }
        );
        announceAlert(`Message failed to send: ${msg}`);
      }
    },
    [
      workspaceSlug,
      accessToken,
      activeChannelId,
      activeWorkspaceId,
      currentUserId,
      isOnline,
      queryClient,
      socketClient,
      announceAlert,
      onOutboxCountChange,
    ]
  );

  return { sendMessage, clearAckTimer };
}
