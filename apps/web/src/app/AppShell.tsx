import {
  ChangeEvent,
  DragEvent,
  FormEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type {
  ChannelType,
  MessageAttachmentDTO,
  WorkspaceMemberDTO,
  WorkspaceRole,
} from "@connect/shared-types";
import { useFocusTrap, useGlobalEscape } from "../lib/a11y";
import { apiClient } from "../lib/api";
import {
  applyReactionUpdatedToCache,
  applySoftDeletedMessageToCache,
  applyUpdatedMessageToCache,
  channelsQueryKey,
  messagesQueryKey,
  prependOlderMessagesToCache,
  removeOptimisticMessage,
  sortMessagesChronologically,
  threadQueryKey,
  updateOptimisticStatus,
  upsertOptimisticMessage,
  type ClientMessage,
  type MessagePageCache,
} from "../lib/cache";
import { flushOutboxQueue, listOutboxMessages } from "../lib/outbox";
import { applyTenantTheme } from "../lib/themeInjector";
import { useHuddleController } from "../lib/huddle-rtc";
import { useRealtimeSync } from "../lib/ws-client";
import { MessageList, useOptimisticSend } from "../features/timeline";
import { useAppStore, type ThemeMode } from "../stores/appStore";
import { AdminAnalyticsModal } from "../components/AdminAnalyticsModal";
import { AskWorkspaceDrawer, type AiDrawerMode } from "../components/AskWorkspaceDrawer";
import { AuthScreen } from "../components/AuthScreen";
import { CanvasDrawer } from "../components/CanvasDrawer";
import { CommandPalette } from "../components/CommandPalette";
import { CreateChannelModal } from "../components/CreateChannelModal";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { HuddleBar } from "../components/HuddleBar";
import { InviteModal } from "../components/InviteModal";
import { RichComposer } from "../components/RichComposer";
import { ScheduledModal } from "../components/ScheduledModal";
import { ShortcutsModal } from "../components/ShortcutsModal";
import { Sidebar } from "../components/Sidebar";
import { ThreadPanel } from "../components/ThreadPanel";

export function AppShell() {
  const queryClient = useQueryClient();
  const {
    accessToken,
    workspaceSlug,
    activeWorkspaceId,
    activeChannelId,
    activeThreadRootId,
    currentUser,
    currentMembership,
    isSidebarOpen,
    isMobileDrawerOpen,
    mobileTab,
    wsStatus,
    typingByChannel,
    presenceByUser,
    editingMessageId,
    liveAnnouncement,
    alertAnnouncement,
    theme,
    huddleByChannel,
    huddleSpeakingByUser,
    huddleMaxParticipants,
    huddleError,
    setHuddleError,
    setSession,
    clearSession,
    setActiveChannelId,
    setActiveThreadRootId,
    setPresenceBulk,
    setEditingMessageId,
    toggleSidebar,
    setMobileDrawerOpen,
    setMobileTab,
    announceAlert,
    setTheme,
  } = useAppStore();

  const [draft, setDraft] = useState("");
  const [bootstrappingSession, setBootstrappingSession] = useState(Boolean(workspaceSlug));
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [createChannelOpen, setCreateChannelOpen] = useState(false);
  const [inviteModalOpen, setInviteModalOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [adminModalOpen, setAdminModalOpen] = useState(false);
  const [scheduledModalOpen, setScheduledModalOpen] = useState(false);
  const [aiDrawerMode, setAiDrawerMode] = useState<AiDrawerMode>("closed");
  const [canvasOpen, setCanvasOpen] = useState(false);
  const [isOnline, setIsOnline] = useState<boolean>(
    typeof navigator !== "undefined" ? navigator.onLine : true
  );
  const [outboxCount, setOutboxCount] = useState(0);
  const [draftSyncedLabel, setDraftSyncedLabel] = useState<string | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);
  const [uploads, setUploads] = useState<
    Array<{
      localId: string;
      filename: string;
      progress: number;
      status: "uploading" | "done" | "error";
      error?: string;
      attachment?: MessageAttachmentDTO;
    }>
  >([]);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const drawerClusterRef = useRef<HTMLDivElement>(null);
  const clearAckTimerRef = useRef<(clientMsgId: string) => void>(() => {});
  const typingTimeoutRef = useRef<number | null>(null);
  const lastTypingSentAtRef = useRef<number>(0);
  const draftSyncTimerRef = useRef<number | null>(null);
  const loadedDraftChannelRef = useRef<string | null>(null);
  const [unreadBoundaryByChannel, setUnreadBoundaryByChannel] = useState<
    Record<string, number | null>
  >({});

  const anyModalOpen =
    createChannelOpen ||
    inviteModalOpen ||
    paletteOpen ||
    shortcutsOpen ||
    adminModalOpen ||
    scheduledModalOpen;

  useFocusTrap(drawerClusterRef, isMobileDrawerOpen, () => setMobileDrawerOpen(false));
  useGlobalEscape(
    () => {
      if (editingMessageId) {
        setEditingMessageId(null);
      } else if (canvasOpen) {
        setCanvasOpen(false);
      } else if (aiDrawerMode !== "closed") {
        setAiDrawerMode("closed");
      } else if (activeThreadRootId) {
        setActiveThreadRootId(null);
        setMobileTab("messages");
      }
    },
    Boolean(
      !anyModalOpen &&
        !isMobileDrawerOpen &&
        (editingMessageId || canvasOpen || aiDrawerMode !== "closed" || activeThreadRootId)
    )
  );

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") {
      root.removeAttribute("data-theme");
    } else {
      root.setAttribute("data-theme", theme);
    }
  }, [theme]);

  // Global Cmd/Ctrl+K (Command Palette) & ? (Keyboard Shortcuts)
  useEffect(() => {
    const handleGlobalKey = (event: globalThis.KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        if (accessToken) {
          event.preventDefault();
          setPaletteOpen((prev) => !prev);
        }
        return;
      }

      if (event.key === "?" && !event.metaKey && !event.ctrlKey) {
        const target = event.target as HTMLElement | null;
        const tag = target?.tagName.toLowerCase();
        const isTyping =
          tag === "input" ||
          tag === "textarea" ||
          tag === "select" ||
          Boolean(target?.isContentEditable);
        if (!isTyping && accessToken) {
          event.preventDefault();
          setShortcutsOpen((prev) => !prev);
        }
      }
    };
    window.addEventListener("keydown", handleGlobalKey);
    return () => window.removeEventListener("keydown", handleGlobalKey);
  }, [accessToken]);

  // Attempt silent refresh from httpOnly cookie if workspaceSlug is persisted
  useEffect(() => {
    let active = true;
    if (accessToken || !workspaceSlug) {
      setBootstrappingSession(false);
      return;
    }
    apiClient
      .refresh(workspaceSlug)
      .then((res) => {
        if (!active) return;
        setSession({
          accessToken: res.access_token,
          workspaceSlug,
          workspaceId: res.membership.workspace_id,
          user: res.user,
          membership: res.membership,
        });
      })
      .catch(() => {
        // No valid refresh cookie; show AuthScreen
      })
      .finally(() => {
        if (active) setBootstrappingSession(false);
      });
    return () => {
      active = false;
    };
  }, [accessToken, workspaceSlug, setSession]);

  const workspacesQuery = useQuery({
    queryKey: ["workspaces"],
    queryFn: apiClient.listWorkspaces,
  });

  const channelsQuery = useQuery({
    queryKey: channelsQueryKey(workspaceSlug),
    queryFn: () => apiClient.listChannels(workspaceSlug!, accessToken!),
    enabled: Boolean(workspaceSlug && accessToken),
  });

  const membersQuery = useQuery({
    queryKey: ["members", workspaceSlug],
    queryFn: () => apiClient.listMembers(workspaceSlug!, accessToken!),
    enabled: Boolean(workspaceSlug && accessToken),
  });

  const scheduledQuery = useQuery({
    queryKey: ["scheduled", workspaceSlug],
    queryFn: () => apiClient.listScheduledMessages(workspaceSlug!, accessToken!),
    enabled: Boolean(workspaceSlug && accessToken),
  });

  const draftsQuery = useQuery({
    queryKey: ["drafts", workspaceSlug],
    queryFn: () => apiClient.listDrafts(workspaceSlug!, accessToken!),
    enabled: Boolean(workspaceSlug && accessToken),
  });

  useEffect(() => {
    const handleOnline = () => setIsOnline(true);
    const handleOffline = () => setIsOnline(false);
    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    return () => {
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
    };
  }, []);

  useEffect(() => {
    if (!workspaceSlug || !accessToken) {
      applyTenantTheme(null);
      return;
    }
    apiClient
      .getWorkspaceTheme(workspaceSlug, accessToken)
      .then((wsTheme) => applyTenantTheme(wsTheme))
      .catch(() => {});
  }, [workspaceSlug, accessToken]);

  useEffect(() => {
    if (!workspaceSlug || !accessToken) return;
    apiClient
      .getPresence(workspaceSlug, accessToken)
      .then((res) => setPresenceBulk(res.statuses))
      .catch(() => {});
  }, [workspaceSlug, accessToken, setPresenceBulk]);

  useEffect(() => {
    if (!activeChannelId && channelsQuery.data?.length) {
      const defaultChannel =
        channelsQuery.data.find((c) => c.slug === "general") ??
        channelsQuery.data.find((c) => c.channel_type === "public") ??
        channelsQuery.data[0];
      setActiveChannelId(defaultChannel.id);
    }
  }, [activeChannelId, channelsQuery.data, setActiveChannelId]);

  const messagesQuery = useQuery<MessagePageCache>({
    queryKey: messagesQueryKey(workspaceSlug, activeChannelId),
    queryFn: async () => {
      const res = await apiClient.listMessages(workspaceSlug!, accessToken!, activeChannelId!, {
        limit: 50,
      });
      const queued = await listOutboxMessages(workspaceSlug!);
      const channelQueued: ClientMessage[] = queued
        .filter((q) => q.channel_id === activeChannelId && !q.thread_root_id)
        .map((q) => ({
          id: `optimistic:${q.client_msg_id}`,
          workspace_id: q.workspace_id,
          channel_id: q.channel_id,
          seq: 0,
          author_id: q.author_id,
          text: q.text,
          status: "queued" as const,
          client_msg_id: q.client_msg_id,
          thread_root_id: q.thread_root_id,
          reply_count: 0,
          attachments: q.attachments,
          reactions: {},
          schema_version: 1,
          created_at: q.created_at,
          client_status: "queued" as const,
        }));
      const chronological = sortMessagesChronologically([
        ...res.items.map((m) => ({
          ...m,
          status: "sent" as const,
          client_status: "sent" as const,
        })),
        ...channelQueued,
      ]);
      return {
        items: chronological,
        has_more: res.has_more,
        next_cursor: res.next_cursor,
      };
    },
    enabled: Boolean(workspaceSlug && accessToken && activeChannelId),
  });

  const threadQuery = useQuery<MessagePageCache>({
    queryKey: threadQueryKey(workspaceSlug, activeChannelId, activeThreadRootId),
    queryFn: async () => {
      const res = await apiClient.listMessages(workspaceSlug!, accessToken!, activeChannelId!, {
        limit: 50,
        threadRootId: activeThreadRootId!,
      });
      return {
        items: sortMessagesChronologically(
          res.items.map((m) => ({
            ...m,
            status: "sent" as const,
            client_status: "sent" as const,
          }))
        ),
        has_more: res.has_more,
        next_cursor: res.next_cursor,
      };
    },
    enabled: Boolean(workspaceSlug && accessToken && activeChannelId && activeThreadRootId),
  });

  const socketClient = useRealtimeSync(queryClient, {
    accessToken,
    workspaceSlug,
    activeChannelId,
    currentUserId: currentUser?.id ?? null,
    onAck: (clientMsgId, ok, err) => {
      clearAckTimerRef.current(clientMsgId);
      if (!ok && workspaceSlug && activeChannelId) {
        updateOptimisticStatus(queryClient, workspaceSlug, activeChannelId, clientMsgId, "failed", {
          errorMessage: err ?? "Delivery failed",
        });
      }
    },
  });

  const {
    activeHuddleChannelId,
    huddleMuted,
    huddleListenOnly,
    joinHuddle,
    leaveHuddle,
    toggleMute: toggleHuddleMute,
  } = useHuddleController({
    socketClient,
    workspaceSlug,
    accessToken,
    currentUserId: currentUser?.id ?? null,
  });

  const { sendMessage: dispatchOptimisticMessage, clearAckTimer } = useOptimisticSend({
    queryClient,
    workspaceSlug,
    accessToken,
    activeWorkspaceId,
    activeChannelId,
    currentUserId: currentUser?.id ?? null,
    isOnline,
    socketClient,
    announceAlert,
    onOutboxCountChange: setOutboxCount,
  });
  clearAckTimerRef.current = clearAckTimer;

  // Refresh outbox count and flush IndexedDB outbox queue when back online or WS connected
  useEffect(() => {
    if (!workspaceSlug || !accessToken) {
      setOutboxCount(0);
      return;
    }
    let active = true;
    void listOutboxMessages(workspaceSlug).then((items) => {
      if (active) setOutboxCount(items.length);
    });
    if (isOnline) {
      void flushOutboxQueue(workspaceSlug, accessToken, queryClient, (remaining) => {
        if (active) setOutboxCount(remaining);
      }).then((flushed) => {
        if (active && flushed > 0) {
          announceAlert(`Synced ${flushed} offline queued ${flushed === 1 ? "message" : "messages"}`);
        }
      });
    }
    return () => {
      active = false;
    };
  }, [workspaceSlug, accessToken, isOnline, wsStatus, queryClient, announceAlert]);

  // Hydrate channel draft from server cross-device drafts on channel switch
  useEffect(() => {
    if (!activeChannelId) {
      loadedDraftChannelRef.current = null;
      setDraft("");
      setDraftSyncedLabel(null);
      return;
    }
    if (loadedDraftChannelRef.current !== activeChannelId && draftsQuery.data) {
      loadedDraftChannelRef.current = activeChannelId;
      const serverDraft = draftsQuery.data.find(
        (d) => d.channel_id === activeChannelId && !d.thread_root_id
      );
      setDraft(serverDraft?.text ?? "");
      setDraftSyncedLabel(serverDraft ? "Synced draft" : null);
    }
  }, [activeChannelId, draftsQuery.data]);

  // Seed last_seq into WebSocket client after initial REST load
  useEffect(() => {
    if (!socketClient || !activeChannelId || !messagesQuery.data?.items.length) return;
    const maxSeq = messagesQuery.data.items.reduce(
      (max, m) => (m.seq > max ? m.seq : max),
      0
    );
    if (maxSeq > 0) {
      socketClient.seedChannelLastSeq(activeChannelId, maxSeq);
    }
  }, [socketClient, activeChannelId, messagesQuery.data?.items]);

  // Capture initial unread boundary per channel on open so "New messages" divider persists
  useEffect(() => {
    if (!activeChannelId || !channelsQuery.data) return;
    if (activeChannelId in unreadBoundaryByChannel) return;
    const ch = channelsQuery.data.find((c) => c.id === activeChannelId);
    if (!ch) return;
    const boundary =
      ch.is_member && ch.unread_count > 0 ? (ch.last_read_seq ?? 0) : null;
    setUnreadBoundaryByChannel((prev) => ({ ...prev, [activeChannelId]: boundary }));
  }, [activeChannelId, channelsQuery.data, unreadBoundaryByChannel]);

  const handleMarkRead = useCallback(
    (seq: number) => {
      if (!workspaceSlug || !accessToken || !activeChannelId) return;
      const ch = channelsQuery.data?.find((c) => c.id === activeChannelId);
      if (!ch || !ch.is_member) return;
      const prevRead = ch.last_read_seq ?? 0;
      if (seq <= prevRead) return;

      void apiClient
        .markChannelRead(workspaceSlug, accessToken, activeChannelId, seq)
        .then((cm) => {
          queryClient.setQueryData(
            channelsQueryKey(workspaceSlug),
            (prev: typeof channelsQuery.data) =>
              prev?.map((item) =>
                item.id === activeChannelId
                  ? {
                      ...item,
                      last_read_seq: cm.last_read_seq,
                      unread_count: Math.max(0, item.last_seq - cm.last_read_seq),
                    }
                  : item
              )
          );
        })
        .catch(() => {});
    },
    [workspaceSlug, accessToken, activeChannelId, channelsQuery.data, queryClient]
  );

  const membersByUserId = useMemo(() => {
    const map = new Map<string, WorkspaceMemberDTO>();
    for (const member of membersQuery.data ?? []) {
      map.set(member.user_id, member);
    }
    return map;
  }, [membersQuery.data]);

  const activeWorkspace = workspacesQuery.data?.find((w) => w.id === activeWorkspaceId);
  const activeChannel = channelsQuery.data?.find((c) => c.id === activeChannelId);

  const rootMessageForThread = useMemo(
    () => messagesQuery.data?.items.find((m) => m.id === activeThreadRootId),
    [messagesQuery.data?.items, activeThreadRootId]
  );

  const handleUploadFiles = async (files: FileList | File[]) => {
    if (!workspaceSlug || !accessToken || !activeChannelId) return;
    for (const file of Array.from(files)) {
      const localId = crypto.randomUUID();
      setUploads((prev) => [
        ...prev,
        { localId, filename: file.name, progress: 0, status: "uploading" },
      ]);

      try {
        const presigned = await apiClient.presignUpload(workspaceSlug, accessToken, {
          filename: file.name,
          content_type: file.type || "application/octet-stream",
          size_bytes: file.size,
          channel_id: activeChannelId,
        });
        await apiClient.uploadFileToPresignedUrl(presigned.upload_url, file, (percent) => {
          setUploads((prev) =>
            prev.map((u) => (u.localId === localId ? { ...u, progress: percent } : u))
          );
        });
        const attachment: MessageAttachmentDTO = {
          key: presigned.key,
          filename: presigned.filename,
          content_type: presigned.content_type,
          size_bytes: presigned.size_bytes,
          url: presigned.get_url,
        };
        setUploads((prev) =>
          prev.map((u) =>
            u.localId === localId
              ? { ...u, progress: 100, status: "done", attachment }
              : u
          )
        );
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Upload failed";
        setUploads((prev) =>
          prev.map((u) =>
            u.localId === localId ? { ...u, status: "error", error: msg } : u
          )
        );
      }
    }
  };

  const handleDrop = (e: DragEvent<HTMLElement>) => {
    e.preventDefault();
    setIsDragOver(false);
    if (e.dataTransfer.files?.length) {
      void handleUploadFiles(e.dataTransfer.files);
    }
  };

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    if (e.target.files?.length) {
      void handleUploadFiles(e.target.files);
      e.target.value = "";
    }
  };

  const handleToggleMute = async () => {
    if (!workspaceSlug || !accessToken || !activeChannel) return;
    try {
      const updated = await apiClient.muteChannel(
        workspaceSlug,
        accessToken,
        activeChannel.id,
        !activeChannel.muted
      );
      queryClient.setQueryData(
        channelsQueryKey(workspaceSlug),
        (prev: typeof channelsQuery.data) =>
          prev?.map((c) => (c.id === activeChannel.id ? { ...c, muted: updated.muted } : c))
      );
    } catch (err) {
      announceAlert(err instanceof Error ? err.message : "Failed to update mute setting");
    }
  };

  const clearServerDraft = useCallback(
    (channelId: string) => {
      if (!workspaceSlug || !accessToken || !isOnline) return;
      if (draftSyncTimerRef.current !== null) {
        window.clearTimeout(draftSyncTimerRef.current);
        draftSyncTimerRef.current = null;
      }
      setDraftSyncedLabel(null);
      void apiClient
        .upsertDraft(workspaceSlug, accessToken, { channel_id: channelId, text: "" })
        .then(() => draftsQuery.refetch())
        .catch(() => {});
    },
    [workspaceSlug, accessToken, isOnline, draftsQuery]
  );

  const handleSubmitMessage = (e: FormEvent) => {
    e.preventDefault();
    const readyAttachments = uploads
      .filter((u) => u.status === "done" && u.attachment)
      .map((u) => u.attachment!);
    const trimmed = draft.trim() || (readyAttachments.length > 0 ? "Shared attachment" : "");
    if (!trimmed || !activeChannelId || !workspaceSlug || !accessToken) return;
    setDraft("");
    setUploads((prev) => prev.filter((u) => u.status === "uploading"));
    if (typingTimeoutRef.current !== null) {
      window.clearTimeout(typingTimeoutRef.current);
      typingTimeoutRef.current = null;
    }
    socketClient?.sendFrame({ type: "typing.stop", channel_id: activeChannelId });
    clearServerDraft(activeChannelId);

    const isSlashCmd = /^\/(poll|remind|giphy)(\s|$)/i.test(trimmed);
    if (isSlashCmd) {
      void apiClient
        .executeSlashCommand(workspaceSlug, accessToken, activeChannelId, {
          command_text: trimmed,
          client_msg_id: crypto.randomUUID(),
        })
        .then((res) => {
          if (res.message) {
            upsertOptimisticMessage(queryClient, workspaceSlug, activeChannelId, {
              ...res.message,
              status: "sent",
              client_status: "sent",
            });
          }
          if (res.scheduled_message) {
            void scheduledQuery.refetch();
            announceAlert(res.detail);
          }
        })
        .catch((err) => {
          announceAlert(err instanceof Error ? err.message : "Slash command failed");
        });
      return;
    }

    void dispatchOptimisticMessage(trimmed, { attachments: readyAttachments });
  };

  const handleScheduleMessage = async (runAtIso: string) => {
    if (!workspaceSlug || !accessToken || !activeChannelId) return;
    const trimmed = draft.trim();
    if (!trimmed) return;
    try {
      await apiClient.createScheduledMessage(workspaceSlug, accessToken, {
        channel_id: activeChannelId,
        text: trimmed,
        run_at: runAtIso,
        kind: "scheduled",
        client_msg_id: crypto.randomUUID(),
      });
      setDraft("");
      clearServerDraft(activeChannelId);
      await scheduledQuery.refetch();
      announceAlert(`Scheduled message for ${new Date(runAtIso).toLocaleString()}`);
    } catch (err) {
      announceAlert(err instanceof Error ? err.message : "Failed to schedule message");
    }
  };

  const handleVotePoll = async (pollId: string, optionIndex: number) => {
    if (!workspaceSlug || !accessToken || !activeChannelId) return;
    try {
      const updated = await apiClient.votePoll(
        workspaceSlug,
        accessToken,
        activeChannelId,
        pollId,
        optionIndex
      );
      const msgs = messagesQuery.data?.items ?? [];
      const target = msgs.find((m) => m.poll_id === pollId);
      if (target) {
        applyUpdatedMessageToCache(queryClient, workspaceSlug, {
          ...target,
          poll_data: {
            poll_id: updated.id,
            question: updated.question,
            options: updated.options,
            total_votes: updated.total_votes,
            closed: updated.closed,
          },
        });
      }
    } catch (err) {
      announceAlert(err instanceof Error ? err.message : "Vote failed");
    }
  };

  const handleDraftChange = (val: string) => {
    setDraft(val);
    if (!activeChannelId) return;

    if (workspaceSlug && accessToken && isOnline) {
      if (draftSyncTimerRef.current !== null) {
        window.clearTimeout(draftSyncTimerRef.current);
      }
      const targetChannelId = activeChannelId;
      draftSyncTimerRef.current = window.setTimeout(() => {
        void apiClient
          .upsertDraft(workspaceSlug, accessToken, {
            channel_id: targetChannelId,
            text: val,
          })
          .then((saved) => {
            setDraftSyncedLabel(saved ? "Draft saved" : null);
          })
          .catch(() => {});
      }, 700);
    }

    if (!socketClient) return;
    const now = Date.now();
    if (val.trim() && now - lastTypingSentAtRef.current >= 3000) {
      lastTypingSentAtRef.current = now;
      socketClient.sendFrame({ type: "typing.start", channel_id: activeChannelId });
    }

    if (typingTimeoutRef.current !== null) {
      window.clearTimeout(typingTimeoutRef.current);
    }
    typingTimeoutRef.current = window.setTimeout(() => {
      lastTypingSentAtRef.current = 0;
      socketClient.sendFrame({ type: "typing.stop", channel_id: activeChannelId });
    }, 3000);
  };

  const handleComposerArrowUpEmpty = () => {
    if (!currentUser) return;
    const items = messagesQuery.data?.items ?? [];
    for (let i = items.length - 1; i >= 0; i -= 1) {
      const msg = items[i];
      if (
        msg.author_id === currentUser.id &&
        !msg.is_deleted &&
        msg.client_status !== "sending" &&
        msg.client_status !== "failed"
      ) {
        setEditingMessageId(msg.id);
        return;
      }
    }
  };

  const handleToggleReaction = async (messageId: string, emoji: string) => {
    if (!workspaceSlug || !accessToken || !activeChannelId) return;
    try {
      const res = await apiClient.toggleReaction(
        workspaceSlug,
        accessToken,
        activeChannelId,
        messageId,
        emoji
      );
      applyReactionUpdatedToCache(
        queryClient,
        workspaceSlug,
        activeChannelId,
        messageId,
        res.reactions
      );
    } catch (err) {
      announceAlert(err instanceof Error ? err.message : "Reaction failed");
    }
  };

  const handleSaveEdit = async (messageId: string, text: string) => {
    if (!workspaceSlug || !accessToken || !activeChannelId) return;
    try {
      const updated = await apiClient.updateMessage(
        workspaceSlug,
        accessToken,
        activeChannelId,
        messageId,
        text
      );
      applyUpdatedMessageToCache(queryClient, workspaceSlug, updated);
      setEditingMessageId(null);
    } catch (err) {
      announceAlert(err instanceof Error ? err.message : "Failed to save edit");
    }
  };

  const handleDeleteMessage = async (messageId: string) => {
    if (!workspaceSlug || !accessToken || !activeChannelId) return;
    try {
      await apiClient.deleteMessage(workspaceSlug, accessToken, activeChannelId, messageId);
      applySoftDeletedMessageToCache(
        queryClient,
        workspaceSlug,
        activeChannelId,
        messageId,
        new Date().toISOString()
      );
    } catch (err) {
      announceAlert(err instanceof Error ? err.message : "Failed to delete message");
    }
  };

  const handleLoadOlder = async () => {
    if (
      !workspaceSlug ||
      !accessToken ||
      !activeChannelId ||
      !messagesQuery.data?.next_cursor ||
      loadingOlder
    ) {
      return;
    }
    setLoadingOlder(true);
    try {
      const older = await apiClient.listMessages(workspaceSlug, accessToken, activeChannelId, {
        beforeId: messagesQuery.data.next_cursor,
        limit: 50,
      });
      prependOlderMessagesToCache(
        queryClient,
        workspaceSlug,
        activeChannelId,
        older.items,
        older.has_more,
        older.next_cursor
      );
    } finally {
      setLoadingOlder(false);
    }
  };

  const handleSwitchWorkspace = async (targetSlug: string) => {
    if (targetSlug === workspaceSlug) return;
    try {
      const res = await apiClient.refresh(targetSlug);
      setSession({
        accessToken: res.access_token,
        workspaceSlug: targetSlug,
        workspaceId: res.membership.workspace_id,
        user: res.user,
        membership: res.membership,
      });
    } catch {
      clearSession();
      useAppStore.getState().setWorkspaceSlug(targetSlug);
    }
  };

  const handleJoinActiveChannel = async () => {
    if (!workspaceSlug || !accessToken || !activeChannelId) return;
    await apiClient.joinChannel(workspaceSlug, accessToken, activeChannelId);
    await channelsQuery.refetch();
  };

  const handleLogout = async () => {
    try {
      await apiClient.logout(workspaceSlug ?? undefined);
    } finally {
      clearSession();
    }
  };

  if (bootstrappingSession) {
    return (
      <div className="auth-page">
        <div className="auth-card" aria-label="Restoring session">
          <div className="skeleton-stack">
            <div className="skeleton-line skeleton-author" />
            <div className="skeleton-line skeleton-text" />
            <div className="skeleton-line skeleton-text short" />
          </div>
        </div>
      </div>
    );
  }

  if (!accessToken || !workspaceSlug || !currentUser) {
    return (
      <>
        <a href="#main-content" className="skip-link">
          Skip to main content
        </a>
        <ErrorBoundary fallbackTitle="Sign-in view error">
          <AuthScreen
            workspaces={workspacesQuery.data ?? []}
            workspacesLoading={workspacesQuery.isLoading}
            workspacesError={
              workspacesQuery.error instanceof Error ? workspacesQuery.error.message : null
            }
            onRetryWorkspaces={() => void workspacesQuery.refetch()}
          />
        </ErrorBoundary>
      </>
    );
  }

  const typingUserIds = activeChannelId ? typingByChannel[activeChannelId] ?? [] : [];
  const typingNames = typingUserIds.map(
    (uid) => membersByUserId.get(uid)?.user?.display_name ?? "Someone"
  );

  return (
    <div
      className={`app-shell ${isSidebarOpen ? "sidebar-open" : "sidebar-collapsed"} ${
        activeThreadRootId || aiDrawerMode !== "closed" || canvasOpen ? "thread-open" : ""
      } ${isMobileDrawerOpen ? "mobile-drawer-open" : ""}`}
    >
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>

      {/* ARIA live regions for screen readers */}
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {liveAnnouncement}
      </div>
      <div className="sr-only" aria-live="assertive" aria-atomic="true">
        {alertAnnouncement}
      </div>

      {isMobileDrawerOpen && (
        <div
          className="mobile-drawer-backdrop"
          aria-hidden="true"
          onClick={() => setMobileDrawerOpen(false)}
        />
      )}

      <div ref={drawerClusterRef} className="nav-drawer-cluster" tabIndex={-1}>
        <aside className="workspace-rail" aria-label="Workspaces">
          {workspacesQuery.isLoading ? (
            <div className="skeleton-rail" aria-label="Loading workspaces">
              <div className="skeleton-pill" />
              <div className="skeleton-pill" />
            </div>
          ) : workspacesQuery.error ? (
            <button
              type="button"
              className="workspace-pill"
              onClick={() => void workspacesQuery.refetch()}
              title="Retry loading workspaces"
            >
              ↻
            </button>
          ) : (
            (workspacesQuery.data ?? []).map((ws) => (
              <button
                key={ws.id}
                type="button"
                className={`workspace-pill ${ws.slug === workspaceSlug ? "active" : ""}`}
                onClick={() => void handleSwitchWorkspace(ws.slug)}
                title={`${ws.name} (${ws.slug})`}
                aria-label={`Switch to ${ws.name}`}
              >
                {ws.theme?.logo_url ? (
                  <img
                    src={ws.theme.logo_url}
                    alt={ws.name}
                    className="workspace-logo-img"
                  />
                ) : (
                  ws.name.slice(0, 2).toUpperCase()
                )}
              </button>
            ))
          )}
        </aside>

        <ErrorBoundary fallbackTitle="Sidebar failed to load">
          <Sidebar
            workspaceName={activeWorkspace?.name ?? workspaceSlug}
            workspaceRole={currentMembership?.role}
            channels={channelsQuery.data ?? []}
            members={membersQuery.data ?? []}
            presenceByUser={presenceByUser}
            activeChannelId={activeChannelId}
            isLoading={channelsQuery.isLoading}
            error={channelsQuery.error instanceof Error ? channelsQuery.error.message : null}
            onRetry={() => void channelsQuery.refetch()}
            onSelectChannel={(id) => setActiveChannelId(id)}
            onOpenCreateChannel={() => setCreateChannelOpen(true)}
            onOpenInvite={() => setInviteModalOpen(true)}
            onLogout={() => void handleLogout()}
          />
        </ErrorBoundary>
      </div>

      <main
        id="main-content"
        className={`main-pane ${mobileTab === "thread" && activeThreadRootId ? "mobile-hidden" : ""} ${
          isDragOver ? "drag-active" : ""
        }`}
        tabIndex={-1}
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragOver(true);
        }}
        onDragLeave={() => setIsDragOver(false)}
        onDrop={handleDrop}
      >
        <header className="main-header">
          <div className="header-left">
            <button
              type="button"
              className="icon-button desktop-only-btn"
              onClick={toggleSidebar}
              aria-label={isSidebarOpen ? "Collapse sidebar" : "Expand sidebar"}
              aria-expanded={isSidebarOpen}
            >
              ☰
            </button>
            <button
              type="button"
              className="icon-button mobile-only-btn"
              onClick={() => setMobileDrawerOpen(!isMobileDrawerOpen)}
              aria-label="Open workspace navigation"
              aria-expanded={isMobileDrawerOpen}
            >
              ☰
            </button>
            <div className="header-title-group">
              <span className="header-title">
                {activeChannel
                  ? `${activeChannel.is_private ? "🔒" : "#"} ${activeChannel.name}`
                  : "Select a channel"}
              </span>
              {activeChannel?.topic && (
                <span className="header-topic">{activeChannel.topic}</span>
              )}
            </div>
          </div>

          <div className="header-right">
            {(currentMembership?.role === "owner" || currentMembership?.role === "admin") && (
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setAdminModalOpen(true)}
                title="Admin Analytics & Workspace Theme"
              >
                📊 Admin
              </button>
            )}
            {activeChannelId && (
              <button
                type="button"
                className="btn-secondary"
                onClick={() => {
                  setActiveThreadRootId(null);
                  setCanvasOpen(false);
                  setAiDrawerMode((prev) => (prev === "catchup" ? "closed" : "catchup"));
                }}
                title="Summarize unread messages in this channel"
              >
                ⚡ Catch Me Up
              </button>
            )}
            <button
              type="button"
              className="btn-secondary"
              onClick={() => {
                setActiveThreadRootId(null);
                setCanvasOpen(false);
                setAiDrawerMode((prev) => (prev === "ask" ? "closed" : "ask"));
              }}
              title="Ask AI across workspace channels"
            >
              ✨ Ask Workspace
            </button>
            {activeChannelId && (
              <button
                type="button"
                className={`btn-secondary canvas-header-btn ${canvasOpen ? "is-active" : ""}`}
                aria-label="Channel canvas"
                aria-pressed={canvasOpen}
                onClick={() => {
                  setActiveThreadRootId(null);
                  setAiDrawerMode("closed");
                  setCanvasOpen((prev) => !prev);
                }}
                title="Toggle collaborative channel canvas"
              >
                📝 Canvas
              </button>
            )}
            <button
              type="button"
              className="btn-secondary"
              onClick={() => setPaletteOpen(true)}
              title="Search & jump (Ctrl/Cmd+K)"
            >
              🔍 Search <kbd className="kbd-inline">⌘K</kbd>
            </button>
            <button
              type="button"
              className="icon-button"
              onClick={() => setShortcutsOpen(true)}
              title="Keyboard shortcuts (?)"
              aria-label="Keyboard shortcuts"
            >
              ?
            </button>
            {activeChannel?.is_member && (
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void handleToggleMute()}
                title={activeChannel.muted ? "Unmute channel notifications" : "Mute channel"}
              >
                {activeChannel.muted ? "🔕 Muted" : "🔔 Mute"}
              </button>
            )}
            {activeChannel && activeChannel.is_member && (() => {
              const chParticipants = huddleByChannel[activeChannel.id] ?? [];
              const inThisHuddle = activeHuddleChannelId === activeChannel.id;
              const isFull = chParticipants.length >= huddleMaxParticipants && !inThisHuddle;
              return (
                <button
                  type="button"
                  className={`btn-secondary huddle-header-btn ${inThisHuddle ? "is-active" : ""}`}
                  aria-pressed={inThisHuddle}
                  disabled={isFull}
                  aria-label={
                    inThisHuddle
                      ? `Leave audio huddle in #${activeChannel.name}`
                      : isFull
                        ? `Audio huddle in #${activeChannel.name} is full (${chParticipants.length} of ${huddleMaxParticipants})`
                        : chParticipants.length > 0
                          ? `Join audio huddle in #${activeChannel.name} (${chParticipants.length} of ${huddleMaxParticipants})`
                          : `Start audio huddle in #${activeChannel.name}`
                  }
                  onClick={() => {
                    if (inThisHuddle) {
                      leaveHuddle(activeChannel.id);
                    } else {
                      void joinHuddle(activeChannel.id);
                    }
                  }}
                >
                  🎧 Huddle{chParticipants.length > 0 ? ` (${chParticipants.length}/${huddleMaxParticipants})` : ""}
                </button>
              );
            })()}
            <span className={`ws-status-pill status-${wsStatus}`} title={`WebSocket: ${wsStatus}`}>
              <span className="ws-status-dot" aria-hidden="true" />
              {wsStatus === "connected"
                ? "Live"
                : wsStatus === "reconnecting"
                  ? "Reconnecting…"
                  : wsStatus === "connecting"
                    ? "Connecting…"
                    : "Offline"}
            </span>
            <select
              className="theme-select"
              value={theme}
              onChange={(e) => setTheme(e.target.value as ThemeMode)}
              aria-label="Color theme"
            >
              <option value="system">System</option>
              <option value="light">Light</option>
              <option value="dark">Dark</option>
            </select>
          </div>
        </header>

        {(!isOnline || outboxCount > 0) && (
          <div className="offline-sync-banner" role="status">
            <span>
              {!isOnline
                ? `Offline mode — ${outboxCount} message${outboxCount === 1 ? "" : "s"} queued locally in IndexedDB`
                : `Syncing ${outboxCount} queued offline message${outboxCount === 1 ? "" : "s"}…`}
            </span>
          </div>
        )}

        {activeChannel && !activeChannel.is_member && activeChannel.channel_type === "public" && (
          <div className="join-banner">
            <span>You are previewing #{activeChannel.name}.</span>
            <button type="button" className="btn-primary" onClick={() => void handleJoinActiveChannel()}>
              Join channel
            </button>
          </div>
        )}

        {activeChannel && (
          <HuddleBar
            channelName={activeChannel.name}
            participants={huddleByChannel[activeChannel.id] ?? []}
            maxParticipants={huddleMaxParticipants}
            isJoined={activeHuddleChannelId === activeChannel.id}
            muted={huddleMuted}
            listenOnly={huddleListenOnly}
            currentUserId={currentUser.id}
            membersByUserId={membersByUserId}
            speakingByUser={huddleSpeakingByUser}
            error={huddleError}
            onJoin={() => void joinHuddle(activeChannel.id)}
            onLeave={() => leaveHuddle(activeChannel.id)}
            onToggleMute={() => void toggleHuddleMute()}
            onDismissError={() => setHuddleError(null)}
          />
        )}

        <ErrorBoundary fallbackTitle="Message timeline error">
          <MessageList
            channelId={activeChannelId}
            messages={messagesQuery.data?.items ?? []}
            membersByUserId={membersByUserId}
            presenceByUser={presenceByUser}
            currentUserId={currentUser.id}
            currentRole={currentMembership?.role}
            editingMessageId={editingMessageId}
            unreadBoundarySeq={
              activeChannelId ? (unreadBoundaryByChannel[activeChannelId] ?? null) : null
            }
            currentLastReadSeq={activeChannel?.last_read_seq ?? 0}
            isLoading={messagesQuery.isLoading}
            error={messagesQuery.error instanceof Error ? messagesQuery.error.message : null}
            hasMore={Boolean(messagesQuery.data?.has_more)}
            loadingMore={loadingOlder}
            channelName={activeChannel?.name}
            onRetryLoad={() => void messagesQuery.refetch()}
            onLoadOlder={() => void handleLoadOlder()}
            onMarkRead={handleMarkRead}
            onRetryMessage={(msg) =>
              void dispatchOptimisticMessage(msg.text, {
                existingClientMsgId: msg.client_msg_id ?? undefined,
              })
            }
            onDismissFailed={(msg) => {
              if (msg.client_msg_id && workspaceSlug && activeChannelId) {
                removeOptimisticMessage(queryClient, workspaceSlug, activeChannelId, msg.client_msg_id);
              }
            }}
            onOpenThread={(messageId) => {
              setAiDrawerMode("closed");
              setCanvasOpen(false);
              setActiveThreadRootId(messageId);
            }}
            onToggleReaction={(messageId, emoji) => void handleToggleReaction(messageId, emoji)}
            onStartEdit={(messageId) => setEditingMessageId(messageId)}
            onCancelEdit={() => setEditingMessageId(null)}
            onSaveEdit={handleSaveEdit}
            onDeleteMessage={(messageId) => void handleDeleteMessage(messageId)}
            onVotePoll={(pollId, optionIndex) => void handleVotePoll(pollId, optionIndex)}
          />
        </ErrorBoundary>

        <div className="typing-indicator" aria-live="polite">
          {typingNames.length > 0 && `${typingNames.join(", ")} typing…`}
        </div>

        <div className="composer">
          {uploads.length > 0 && (
            <div className="upload-queue" aria-label="File uploads">
              {uploads.map((u) => (
                <div key={u.localId} className={`upload-item status-${u.status}`}>
                  <div className="upload-item-head">
                    <span>{u.filename}</span>
                    <span>
                      {u.status === "uploading"
                        ? `${u.progress}%`
                        : u.status === "done"
                          ? "Ready"
                          : u.error ?? "Error"}
                    </span>
                    <button
                      type="button"
                      className="link-button"
                      onClick={() =>
                        setUploads((prev) => prev.filter((item) => item.localId !== u.localId))
                      }
                      aria-label={`Remove ${u.filename}`}
                    >
                      ✕
                    </button>
                  </div>
                  <div className="upload-progress-track">
                    <div
                      className="upload-progress-bar"
                      style={{ width: `${u.progress}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}

          <input
            ref={fileInputRef}
            type="file"
            multiple
            className="sr-only"
            onChange={handleFileChange}
            aria-label="Attach files"
          />
          <RichComposer
            value={draft}
            placeholder={
              activeChannel
                ? `Message #${activeChannel.name} (supports Markdown, @mentions, #channels, /poll, /remind, /giphy)`
                : "Select a channel..."
            }
            disabled={!activeChannelId}
            canSend={
              Boolean(draft.trim() || uploads.some((u) => u.status === "done")) &&
              Boolean(activeChannelId)
            }
            isOnline={isOnline}
            scheduledCount={scheduledQuery.data?.length ?? 0}
            draftSyncedLabel={draftSyncedLabel}
            members={membersQuery.data ?? []}
            channels={channelsQuery.data ?? []}
            onChange={handleDraftChange}
            onSubmit={handleSubmitMessage}
            onSchedule={handleScheduleMessage}
            onOpenScheduledList={() => setScheduledModalOpen(true)}
            onArrowUpEmpty={handleComposerArrowUpEmpty}
            onAttachClick={() => fileInputRef.current?.click()}
          />
        </div>
      </main>

      {activeThreadRootId && (
        <ErrorBoundary fallbackTitle="Thread panel error">
          <ThreadPanel
            rootMessage={rootMessageForThread}
            replies={threadQuery.data?.items ?? []}
            membersByUserId={membersByUserId}
            isLoading={threadQuery.isLoading}
            error={threadQuery.error instanceof Error ? threadQuery.error.message : null}
            onRetryLoad={() => void threadQuery.refetch()}
            onClose={() => {
              setActiveThreadRootId(null);
              setMobileTab("messages");
            }}
            onSendReply={(text) =>
              void dispatchOptimisticMessage(text, { threadRootId: activeThreadRootId })
            }
            onRetryReply={(msg) =>
              void dispatchOptimisticMessage(msg.text, {
                existingClientMsgId: msg.client_msg_id ?? undefined,
                threadRootId: activeThreadRootId,
              })
            }
            onDismissFailed={(msg) => {
              if (msg.client_msg_id && workspaceSlug && activeChannelId) {
                removeOptimisticMessage(
                  queryClient,
                  workspaceSlug,
                  activeChannelId,
                  msg.client_msg_id,
                  activeThreadRootId
                );
              }
            }}
            onToggleReaction={(messageId, emoji) => void handleToggleReaction(messageId, emoji)}
          />
        </ErrorBoundary>
      )}

      {aiDrawerMode !== "closed" && (
        <ErrorBoundary fallbackTitle="AI assistant error">
          <AskWorkspaceDrawer
            mode={aiDrawerMode}
            workspaceSlug={workspaceSlug}
            accessToken={accessToken}
            activeChannelId={activeChannelId}
            activeChannelName={activeChannel?.name}
            onModeChange={(next) => setAiDrawerMode(next)}
            onJumpToChannel={(channelId) => setActiveChannelId(channelId)}
          />
        </ErrorBoundary>
      )}

      {canvasOpen && activeChannelId && (
        <ErrorBoundary fallbackTitle="Channel canvas error">
          <CanvasDrawer
            open={canvasOpen}
            workspaceSlug={workspaceSlug}
            accessToken={accessToken}
            channelId={activeChannelId}
            channelName={activeChannel?.name}
            currentUserId={currentUser.id}
            membersByUserId={membersByUserId}
            onClose={() => setCanvasOpen(false)}
          />
        </ErrorBoundary>
      )}

      {/* Mobile bottom navigation bar */}
      <nav className="mobile-bottom-nav" aria-label="Mobile navigation">
        <button
          type="button"
          className={`mobile-nav-btn ${isMobileDrawerOpen ? "active" : ""}`}
          onClick={() => {
            setMobileDrawerOpen(true);
            setMobileTab("channels");
          }}
        >
          Channels
        </button>
        <button
          type="button"
          className={`mobile-nav-btn ${!isMobileDrawerOpen && mobileTab === "messages" ? "active" : ""}`}
          onClick={() => {
            setMobileDrawerOpen(false);
            setMobileTab("messages");
          }}
        >
          Messages
        </button>
        <button
          type="button"
          className={`mobile-nav-btn ${mobileTab === "thread" ? "active" : ""}`}
          disabled={!activeThreadRootId}
          onClick={() => {
            setMobileDrawerOpen(false);
            setMobileTab("thread");
          }}
        >
          Thread
        </button>
      </nav>

      <CreateChannelModal
        open={createChannelOpen}
        onClose={() => setCreateChannelOpen(false)}
        onSubmit={async (payload: {
          name: string;
          topic?: string;
          channel_type: ChannelType;
        }) => {
          const created = await apiClient.createChannel(workspaceSlug, accessToken, payload);
          await channelsQuery.refetch();
          setActiveChannelId(created.id);
        }}
      />

      <InviteModal
        open={inviteModalOpen}
        workspaceSlug={workspaceSlug}
        onClose={() => setInviteModalOpen(false)}
        onCreateInvite={(role: WorkspaceRole) =>
          apiClient.createInvite(workspaceSlug, accessToken, { role })
        }
      />

      <CommandPalette
        open={paletteOpen}
        workspaceSlug={workspaceSlug}
        accessToken={accessToken}
        channels={channelsQuery.data ?? []}
        members={membersQuery.data ?? []}
        onClose={() => setPaletteOpen(false)}
        onSelectChannel={(channelId) => setActiveChannelId(channelId)}
        onSelectMessage={(hit) => {
          setActiveChannelId(hit.channel_id);
          if (hit.thread_root_id) {
            setActiveThreadRootId(hit.thread_root_id);
          }
        }}
      />

      <ShortcutsModal open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />

      <AdminAnalyticsModal
        open={adminModalOpen}
        workspaceSlug={workspaceSlug}
        accessToken={accessToken}
        channels={channelsQuery.data ?? []}
        initialTheme={activeWorkspace?.theme}
        onClose={() => setAdminModalOpen(false)}
      />

      <ScheduledModal
        open={scheduledModalOpen}
        items={scheduledQuery.data ?? []}
        channels={channelsQuery.data ?? []}
        loading={scheduledQuery.isLoading}
        onCancelItem={async (scheduledId) => {
          await apiClient.cancelScheduledMessage(workspaceSlug, accessToken, scheduledId);
          await scheduledQuery.refetch();
        }}
        onClose={() => setScheduledModalOpen(false)}
      />
    </div>
  );
}
