import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import type { PresenceStatus, WorkspaceMemberDTO, WorkspaceRole } from "@connect/shared-types";
import type { ClientMessage } from "../lib/cache";
import { buildTimelineItems } from "../lib/timeline";
import { LazyImage } from "./LazyImage";
import { MarkdownText } from "./MarkdownText";

const EmojiPicker = lazy(() => import("./EmojiPicker"));

interface MessageListProps {
  channelId: string | null;
  messages: ClientMessage[];
  membersByUserId: Map<string, WorkspaceMemberDTO>;
  presenceByUser: Record<string, PresenceStatus>;
  currentUserId: string | null;
  currentRole?: WorkspaceRole;
  editingMessageId: string | null;
  unreadBoundarySeq: number | null;
  currentLastReadSeq: number;
  isLoading: boolean;
  error: string | null;
  hasMore: boolean;
  loadingMore: boolean;
  channelName?: string;
  onRetryLoad: () => void;
  onLoadOlder: () => void;
  onMarkRead: (seq: number) => void;
  onRetryMessage: (msg: ClientMessage) => void;
  onDismissFailed: (msg: ClientMessage) => void;
  onOpenThread: (messageId: string) => void;
  onToggleReaction: (messageId: string, emoji: string) => void;
  onStartEdit: (messageId: string) => void;
  onCancelEdit: () => void;
  onSaveEdit: (messageId: string, text: string) => Promise<void>;
  onDeleteMessage: (messageId: string) => void;
  onVotePoll?: (pollId: string, optionIndex: number) => void;
}

interface PrependAnchor {
  firstMessageId: string;
  prevScrollTop: number;
  prevScrollHeight: number;
}

export function MessageList({
  channelId,
  messages,
  membersByUserId,
  presenceByUser,
  currentUserId,
  currentRole,
  editingMessageId,
  unreadBoundarySeq,
  currentLastReadSeq,
  isLoading,
  error,
  hasMore,
  loadingMore,
  channelName,
  onRetryLoad,
  onLoadOlder,
  onMarkRead,
  onRetryMessage,
  onDismissFailed,
  onOpenThread,
  onToggleReaction,
  onStartEdit,
  onCancelEdit,
  onSaveEdit,
  onDeleteMessage,
  onVotePoll,
}: MessageListProps) {
  const parentRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLDivElement>(null);
  const [pickerForMessageId, setPickerForMessageId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [savingEdit, setSavingEdit] = useState(false);
  const [isScrolledUp, setIsScrolledUp] = useState(false);
  const [newWhileScrolled, setNewWhileScrolled] = useState(0);

  const prependAnchorRef = useRef<PrependAnchor | null>(null);
  const anchorSettleUntilRef = useRef<number>(0);
  const lastSettledHeightRef = useRef<number>(0);
  const prevTailIdRef = useRef<string | null>(null);
  const prevHeadIdRef = useRef<string | null>(null);
  const initialScrollDoneForChannelRef = useRef<string | null>(null);

  const highestObservedSeqRef = useRef<number>(currentLastReadSeq);
  const readDebounceRef = useRef<number | null>(null);
  const observerRef = useRef<IntersectionObserver | null>(null);
  const observedElementsRef = useRef<WeakSet<Element>>(new WeakSet());

  const timelineItems = useMemo(
    () => buildTimelineItems(messages, unreadBoundarySeq),
    [messages, unreadBoundarySeq]
  );

  const virtualizer = useVirtualizer({
    count: timelineItems.length,
    getScrollElement: () => parentRef.current,
    getItemKey: (index) => timelineItems[index]?.key ?? index,
    estimateSize: (index) => (timelineItems[index]?.kind === "message" ? 84 : 36),
    overscan: 8,
  });

  // Reset per-channel tracking when switching channels
  useEffect(() => {
    prependAnchorRef.current = null;
    anchorSettleUntilRef.current = 0;
    prevTailIdRef.current = null;
    prevHeadIdRef.current = null;
    initialScrollDoneForChannelRef.current = null;
    highestObservedSeqRef.current = currentLastReadSeq;
    setIsScrolledUp(false);
    setNewWhileScrolled(0);
  }, [channelId, currentLastReadSeq]);

  // Trigger upward infinite scroll & track "Jump to latest" state
  const captureAnchorAndLoadOlder = useCallback(() => {
    const el = parentRef.current;
    const firstMsg = messages[0];
    if (el && firstMsg && !prependAnchorRef.current) {
      prependAnchorRef.current = {
        firstMessageId: firstMsg.id,
        prevScrollTop: el.scrollTop,
        prevScrollHeight: el.scrollHeight,
      };
    }
    onLoadOlder();
  }, [messages, onLoadOlder]);

  const handleScroll = useCallback(() => {
    const el = parentRef.current;
    if (!el) return;

    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const scrolledUp = distanceFromBottom > 220;
    setIsScrolledUp(scrolledUp);
    if (!scrolledUp) {
      setNewWhileScrolled(0);
    }

    if (el.scrollTop < 220 && hasMore && !loadingMore) {
      captureAnchorAndLoadOlder();
    }
  }, [hasMore, loadingMore, captureAnchorAndLoadOlder]);

  // Exact scroll anchoring on prepend (runs synchronously before paint)
  useLayoutEffect(() => {
    const el = parentRef.current;
    if (!el || messages.length === 0) return;

    const currentHeadId = messages[0]?.id ?? null;
    const currentTailId = messages[messages.length - 1]?.id ?? null;
    const anchor = prependAnchorRef.current;

    if (anchor && currentHeadId !== anchor.firstMessageId) {
      const delta = el.scrollHeight - anchor.prevScrollHeight;
      if (delta > 0) {
        el.scrollTop = anchor.prevScrollTop + delta;
      }
      lastSettledHeightRef.current = el.scrollHeight;
      anchorSettleUntilRef.current = performance.now() + 300;
      prependAnchorRef.current = null;
      prevHeadIdRef.current = currentHeadId;
      prevTailIdRef.current = currentTailId;
      return;
    }

    // Initial jump to bottom (or unread divider) on channel open
    if (channelId && initialScrollDoneForChannelRef.current !== channelId) {
      initialScrollDoneForChannelRef.current = channelId;
      const unreadIdx = timelineItems.findIndex((item) => item.kind === "unread");
      if (unreadIdx >= 0) {
        virtualizer.scrollToIndex(unreadIdx, { align: "center" });
      } else {
        virtualizer.scrollToIndex(timelineItems.length - 1, { align: "end" });
      }
      prevHeadIdRef.current = currentHeadId;
      prevTailIdRef.current = currentTailId;
      return;
    }

    // Auto-scroll on newly appended tail messages only when near bottom or sent by self
    if (prevTailIdRef.current && currentTailId !== prevTailIdRef.current) {
      const tailMsg = messages[messages.length - 1];
      const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
      if (distanceFromBottom < 220 || tailMsg?.author_id === currentUserId) {
        virtualizer.scrollToIndex(timelineItems.length - 1, { align: "end" });
        setNewWhileScrolled(0);
      } else {
        setNewWhileScrolled((prev) => prev + 1);
      }
    }

    prevHeadIdRef.current = currentHeadId;
    prevTailIdRef.current = currentTailId;
  }, [channelId, messages, timelineItems, virtualizer, currentUserId]);

  // Keep scroll anchored while newly prepended rows finish dynamic height measurement
  useEffect(() => {
    const canvas = canvasRef.current;
    const el = parentRef.current;
    if (!canvas || !el || typeof ResizeObserver === "undefined") return;

    const ro = new ResizeObserver(() => {
      if (performance.now() <= anchorSettleUntilRef.current) {
        const diff = el.scrollHeight - lastSettledHeightRef.current;
        if (diff !== 0) {
          el.scrollTop += diff;
          lastSettledHeightRef.current = el.scrollHeight;
        }
      }
    });
    ro.observe(canvas);
    return () => ro.disconnect();
  }, [messages.length]);

  // IntersectionObserver-driven read-receipt updates (last_read_seq)
  useEffect(() => {
    const root = parentRef.current;
    if (!root || typeof IntersectionObserver === "undefined") return;

    const flushReadReceipt = () => {
      if (readDebounceRef.current !== null) {
        window.clearTimeout(readDebounceRef.current);
      }
      readDebounceRef.current = window.setTimeout(() => {
        const targetSeq = highestObservedSeqRef.current;
        if (targetSeq > currentLastReadSeq) {
          onMarkRead(targetSeq);
        }
      }, 350);
    };

    const observer = new IntersectionObserver(
      (entries) => {
        let updated = false;
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const rawSeq = (entry.target as HTMLElement).dataset.seq;
          const seq = rawSeq ? Number(rawSeq) : 0;
          if (seq > highestObservedSeqRef.current) {
            highestObservedSeqRef.current = seq;
            updated = true;
          }
        }
        if (updated) {
          flushReadReceipt();
        }
      },
      { root, threshold: 0.5 }
    );

    observerRef.current = observer;
    observedElementsRef.current = new WeakSet();

    return () => {
      if (readDebounceRef.current !== null) {
        window.clearTimeout(readDebounceRef.current);
        readDebounceRef.current = null;
      }
      observer.disconnect();
      observerRef.current = null;
    };
  }, [channelId, currentLastReadSeq, onMarkRead]);

  useEffect(() => {
    if (!editingMessageId) {
      setEditDraft("");
      return;
    }
    const target = messages.find((m) => m.id === editingMessageId);
    if (target) {
      setEditDraft(target.text);
      const idx = timelineItems.findIndex(
        (item) => item.kind === "message" && item.message.id === editingMessageId
      );
      if (idx >= 0) {
        virtualizer.scrollToIndex(idx, { align: "auto" });
      }
    }
  }, [editingMessageId, messages, timelineItems, virtualizer]);

  const attachMessageRowRef = useCallback(
    (el: HTMLElement | null) => {
      if (!el) return;
      virtualizer.measureElement(el);
      const observer = observerRef.current;
      if (observer && !observedElementsRef.current.has(el)) {
        observedElementsRef.current.add(el);
        observer.observe(el);
      }
    },
    [virtualizer]
  );

  const scrollToLatest = () => {
    if (timelineItems.length === 0) return;
    virtualizer.scrollToIndex(timelineItems.length - 1, { align: "end" });
    setIsScrolledUp(false);
    setNewWhileScrolled(0);
  };

  if (isLoading) {
    return (
      <div className="message-scroll-container" aria-label="Loading messages">
        <div className="skeleton-message-list">
          {Array.from({ length: 6 }).map((_, idx) => (
            <div key={idx} className="skeleton-message-row">
              <div className="skeleton-avatar" />
              <div className="skeleton-message-lines">
                <div className="skeleton-line skeleton-author" />
                <div className="skeleton-line skeleton-text" />
                {idx % 2 === 0 && <div className="skeleton-line skeleton-text short" />}
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="pane-state-center">
        <div className="pane-error-card" role="alert">
          <h3>Could not load messages</h3>
          <p>{error}</p>
          <button type="button" className="btn-primary" onClick={onRetryLoad}>
            Retry
          </button>
        </div>
      </div>
    );
  }

  if (messages.length === 0) {
    return (
      <div className="pane-state-center">
        <div className="empty-hero">
          <h3>Welcome to #{channelName ?? "channel"}</h3>
          <p>This is the very beginning of the channel. Send a message below to get started.</p>
        </div>
      </div>
    );
  }

  const virtualRows = virtualizer.getVirtualItems();
  const currentScrollTop = parentRef.current?.scrollTop ?? 0;
  let stickyDateLabel: string | null = null;
  for (const vRow of virtualRows) {
    if (vRow.end > currentScrollTop + 12) {
      const item = timelineItems[vRow.index];
      if (item?.kind === "date") {
        stickyDateLabel = item.label;
        break;
      }
      if (item?.kind === "message") {
        stickyDateLabel = item.dayLabel;
        break;
      }
    }
  }

  return (
    <div className="timeline-viewport-wrap">
      <div
        ref={parentRef}
        className="message-scroll-container"
        onScroll={handleScroll}
      >
        {stickyDateLabel && (
          <div className="sticky-date-header" aria-hidden="true">
            <span className="sticky-date-pill">{stickyDateLabel}</span>
          </div>
        )}

        {hasMore && (
          <div className="load-older-bar">
            <button
              type="button"
              className="btn-secondary"
              onClick={captureAnchorAndLoadOlder}
              disabled={loadingMore}
            >
              {loadingMore ? "Loading older..." : "Load older messages"}
            </button>
          </div>
        )}

        <div
          ref={canvasRef}
          className="virtual-canvas"
          style={{
            height: `${virtualizer.getTotalSize()}px`,
            width: "100%",
            position: "relative",
          }}
        >
          {virtualRows.map((virtualRow) => {
            const item = timelineItems[virtualRow.index];
            if (!item) return null;

            if (item.kind === "date") {
              return (
                <div
                  key={item.key}
                  data-index={virtualRow.index}
                  ref={virtualizer.measureElement}
                  className="date-divider-row virtual-timeline-item"
                  style={{
                    position: "absolute",
                    top: 0,
                    left: 0,
                    width: "100%",
                    transform: `translateY(${virtualRow.start}px)`,
                  }}
                >
                  <span className="date-divider-line" />
                  <span className="date-divider-pill">{item.label}</span>
                  <span className="date-divider-line" />
                </div>
              );
            }

            if (item.kind === "unread") {
              return (
                <div
                  key={item.key}
                  data-index={virtualRow.index}
                  ref={virtualizer.measureElement}
                  className="unread-divider-row virtual-timeline-item"
                  role="separator"
                  aria-label="New messages"
                  style={{
                    position: "absolute",
                    top: 0,
                    left: 0,
                    width: "100%",
                    transform: `translateY(${virtualRow.start}px)`,
                  }}
                >
                  <span className="unread-divider-line" />
                  <span className="unread-divider-pill">New messages</span>
                  <span className="unread-divider-line" />
                </div>
              );
            }

            const message = item.message;
            const member = membersByUserId.get(message.author_id);
            const authorName =
              message.bot_name ??
              member?.user?.display_name ??
              member?.user?.username ??
              message.author_id;
            const initials = authorName.slice(0, 2).toUpperCase();
            const presence = presenceByUser[message.author_id] ?? "offline";
            const isSending =
              message.client_status === "sending" || message.status === "sending";
            const isQueued =
              message.client_status === "queued" || message.status === "queued";
            const isFailed =
              message.client_status === "failed" || message.status === "failed";
            const isDeleted = Boolean(message.is_deleted);
            const isOwn = message.author_id === currentUserId;
            const canDelete =
              !isSending &&
              !isQueued &&
              !isFailed &&
              !isDeleted &&
              (isOwn || currentRole === "owner" || currentRole === "admin");
            const canEdit = !isSending && !isQueued && !isFailed && !isDeleted && isOwn;
            const isEditing = editingMessageId === message.id;
            const reactionEntries = Object.entries(message.reactions ?? {}).filter(
              ([, count]) => count > 0
            );

            const handleEditSubmit = async (e: FormEvent) => {
              e.preventDefault();
              const trimmed = editDraft.trim();
              if (!trimmed || savingEdit) return;
              setSavingEdit(true);
              try {
                await onSaveEdit(message.id, trimmed);
              } finally {
                setSavingEdit(false);
              }
            };

            return (
              <article
                key={item.key}
                data-index={virtualRow.index}
                data-seq={message.seq > 0 ? message.seq : undefined}
                ref={attachMessageRowRef}
                className={`message-row virtual-timeline-item ${isSending ? "is-sending" : ""} ${
                  isQueued ? "is-queued" : ""
                } ${isFailed ? "is-failed" : ""} ${isDeleted ? "is-deleted" : ""}`}
                style={{
                  position: "absolute",
                  top: 0,
                  left: 0,
                  width: "100%",
                  transform: `translateY(${virtualRow.start}px)`,
                }}
              >
                {!isSending && !isQueued && !isFailed && !isDeleted && (
                  <div className="message-hover-toolbar" role="toolbar" aria-label="Message actions">
                    <button
                      type="button"
                      className="toolbar-btn"
                      onClick={() =>
                        setPickerForMessageId(
                          pickerForMessageId === message.id ? null : message.id
                        )
                      }
                      title="Add reaction"
                      aria-label="Add reaction"
                    >
                      😊+
                    </button>
                    <button
                      type="button"
                      className="toolbar-btn"
                      onClick={() => onOpenThread(message.id)}
                      title="Reply in thread"
                      aria-label="Reply in thread"
                    >
                      💬
                    </button>
                    {canEdit && (
                      <button
                        type="button"
                        className="toolbar-btn"
                        onClick={() => onStartEdit(message.id)}
                        title="Edit message"
                        aria-label="Edit message"
                      >
                        ✎
                      </button>
                    )}
                    {canDelete && (
                      <button
                        type="button"
                        className="toolbar-btn danger"
                        onClick={() => onDeleteMessage(message.id)}
                        title="Delete message"
                        aria-label="Delete message"
                      >
                        🗑
                      </button>
                    )}
                  </div>
                )}

                {pickerForMessageId === message.id && (
                  <div className="emoji-picker-anchor">
                    <Suspense
                      fallback={<div className="emoji-picker-loading">Loading emojis…</div>}
                    >
                      <EmojiPicker
                        onSelect={(emoji) => onToggleReaction(message.id, emoji)}
                        onClose={() => setPickerForMessageId(null)}
                      />
                    </Suspense>
                  </div>
                )}

                <div className="message-avatar-wrap" aria-hidden="true">
                  <div className="message-avatar">{initials}</div>
                  <span className={`avatar-presence-dot status-${presence}`} />
                </div>

                <div className="message-content">
                  <div className="message-meta">
                    <span className="message-author">{authorName}</span>
                    {message.bot_name ? (
                      <span className="role-badge bot-badge">BOT</span>
                    ) : (
                      member?.role && <span className="role-badge">{member.role}</span>
                    )}
                    <span className="message-time">
                      {new Date(message.created_at).toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </span>
                    {message.edited_at && !isDeleted && (
                      <span className="edited-tag">(edited)</span>
                    )}
                    {isSending && <span className="status-sending">Sending…</span>}
                    {isQueued && (
                      <span className="status-queued">Queued offline (will sync)</span>
                    )}
                    {isFailed && <span className="status-failed">Failed to send</span>}
                  </div>

                  {isDeleted ? (
                    <div className="message-deleted-body">This message was deleted.</div>
                  ) : isEditing ? (
                    <form className="inline-edit-form" onSubmit={handleEditSubmit}>
                      <input
                        className="field-input inline-edit-input"
                        value={editDraft}
                        onChange={(e) => setEditDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Escape") {
                            e.preventDefault();
                            onCancelEdit();
                          }
                        }}
                        autoFocus
                        aria-label="Edit message text"
                      />
                      <div className="inline-edit-actions">
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={onCancelEdit}
                        >
                          Cancel (Esc)
                        </button>
                        <button
                          type="submit"
                          className="btn-primary"
                          disabled={!editDraft.trim() || savingEdit}
                        >
                          {savingEdit ? "Saving…" : "Save"}
                        </button>
                      </div>
                    </form>
                  ) : (
                    <div className="message-body">
                      <MarkdownText text={message.text} />
                    </div>
                  )}

                  {!isDeleted && message.poll_data && (
                    <div className="poll-card" role="group" aria-label={message.poll_data.question}>
                      <div className="poll-card-title">{message.poll_data.question}</div>
                      <div className="poll-options">
                        {message.poll_data.options.map((opt) => {
                          const total = Math.max(1, message.poll_data!.total_votes);
                          const pct =
                            message.poll_data!.total_votes > 0
                              ? Math.round((opt.count / total) * 100)
                              : 0;
                          const voted = Boolean(currentUserId && opt.votes.includes(currentUserId));
                          return (
                            <button
                              key={opt.index}
                              type="button"
                              className={`poll-option-btn ${voted ? "voted" : ""}`}
                              onClick={() => onVotePoll?.(message.poll_data!.poll_id, opt.index)}
                            >
                              <span
                                className="poll-option-fill"
                                style={{ width: `${pct}%` }}
                                aria-hidden="true"
                              />
                              <span className="poll-option-label">
                                {voted ? "✓ " : ""}
                                {opt.text}
                              </span>
                              <span className="poll-option-stats">
                                {opt.count} ({pct}%)
                              </span>
                            </button>
                          );
                        })}
                      </div>
                      <div className="poll-card-footer">
                        {message.poll_data.total_votes}{" "}
                        {message.poll_data.total_votes === 1 ? "vote" : "votes"} · Click an option to
                        vote
                      </div>
                    </div>
                  )}

                  {!isDeleted && message.attachments && message.attachments.length > 0 && (
                    <div className="attachments-list">
                      {message.attachments.map((att) => {
                        const isImage = att.content_type.startsWith("image/") && att.url;
                        return isImage ? (
                          <div key={att.key} className="attachment-image-card">
                            <LazyImage src={att.url!} alt={att.filename} />
                            <span className="attachment-caption">{att.filename}</span>
                          </div>
                        ) : (
                          <a
                            key={att.key}
                            href={att.url ?? "#"}
                            target="_blank"
                            rel="noreferrer"
                            className="attachment-file-chip"
                          >
                            <span>📎 {att.filename}</span>
                            <span className="attachment-size">
                              {Math.max(1, Math.round(att.size_bytes / 1024))} KB
                            </span>
                          </a>
                        );
                      })}
                    </div>
                  )}

                  {!isDeleted && message.unfurls && message.unfurls.length > 0 && (
                    <div className="unfurls-list">
                      {message.unfurls.map((unfurl) => (
                        <a
                          key={unfurl.url}
                          href={unfurl.url}
                          target="_blank"
                          rel="noreferrer"
                          className="unfurl-card"
                        >
                          <div className="unfurl-meta">
                            {unfurl.site_name && (
                              <span className="unfurl-site">{unfurl.site_name}</span>
                            )}
                            {unfurl.title && (
                              <span className="unfurl-title">{unfurl.title}</span>
                            )}
                            {unfurl.description && (
                              <span className="unfurl-desc">{unfurl.description}</span>
                            )}
                          </div>
                          {unfurl.image && (
                            <LazyImage
                              src={unfurl.image}
                              alt={unfurl.title ?? "Link preview"}
                              className="unfurl-thumb"
                            />
                          )}
                        </a>
                      ))}
                    </div>
                  )}

                  {reactionEntries.length > 0 && !isDeleted && (
                    <div className="reactions-bar" role="group" aria-label="Reactions">
                      {reactionEntries.map(([emoji, count]) => (
                        <button
                          key={`${emoji}-${count}`}
                          type="button"
                          className="reaction-pill pop-animate"
                          onClick={() => onToggleReaction(message.id, emoji)}
                          aria-label={`Toggle ${emoji} reaction (${count})`}
                        >
                          <span className="reaction-emoji">{emoji}</span>
                          <span className="reaction-count">{count}</span>
                        </button>
                      ))}
                    </div>
                  )}

                  <div className="message-actions-row">
                    {!isSending && !isFailed && !isDeleted && message.reply_count > 0 && (
                      <button
                        type="button"
                        className="thread-trigger"
                        onClick={() => onOpenThread(message.id)}
                      >
                        {`${message.reply_count} ${
                          message.reply_count === 1 ? "reply" : "replies"
                        }`}
                      </button>
                    )}

                    {isFailed && (
                      <div className="failed-actions">
                        <span className="failed-reason">
                          {message.error_message ?? "Network error"}
                        </span>
                        <button
                          type="button"
                          className="btn-retry"
                          onClick={() => onRetryMessage(message)}
                        >
                          Retry
                        </button>
                        <button
                          type="button"
                          className="link-button"
                          onClick={() => onDismissFailed(message)}
                        >
                          Dismiss
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      </div>

      {isScrolledUp && (
        <button
          type="button"
          className="jump-to-latest-pill"
          onClick={scrollToLatest}
          aria-label="Jump to latest messages"
        >
          {newWhileScrolled > 0
            ? `↓ ${newWhileScrolled} new ${newWhileScrolled === 1 ? "message" : "messages"}`
            : "↓ Jump to latest"}
        </button>
      )}
    </div>
  );
}
