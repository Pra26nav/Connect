import { lazy, Suspense, useEffect, useRef, useState, type FormEvent } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import type { PresenceStatus, WorkspaceMemberDTO, WorkspaceRole } from "@connect/shared-types";
import type { ClientMessage } from "../lib/cache";
import { LazyImage } from "./LazyImage";
import { MarkdownText } from "./MarkdownText";

const EmojiPicker = lazy(() => import("./EmojiPicker"));

interface MessageListProps {
  messages: ClientMessage[];
  membersByUserId: Map<string, WorkspaceMemberDTO>;
  presenceByUser: Record<string, PresenceStatus>;
  currentUserId: string | null;
  currentRole?: WorkspaceRole;
  editingMessageId: string | null;
  isLoading: boolean;
  error: string | null;
  hasMore: boolean;
  loadingMore: boolean;
  channelName?: string;
  onRetryLoad: () => void;
  onLoadOlder: () => void;
  onRetryMessage: (msg: ClientMessage) => void;
  onDismissFailed: (msg: ClientMessage) => void;
  onOpenThread: (messageId: string) => void;
  onToggleReaction: (messageId: string, emoji: string) => void;
  onStartEdit: (messageId: string) => void;
  onCancelEdit: () => void;
  onSaveEdit: (messageId: string, text: string) => Promise<void>;
  onDeleteMessage: (messageId: string) => void;
}

export function MessageList({
  messages,
  membersByUserId,
  presenceByUser,
  currentUserId,
  currentRole,
  editingMessageId,
  isLoading,
  error,
  hasMore,
  loadingMore,
  channelName,
  onRetryLoad,
  onLoadOlder,
  onRetryMessage,
  onDismissFailed,
  onOpenThread,
  onToggleReaction,
  onStartEdit,
  onCancelEdit,
  onSaveEdit,
  onDeleteMessage,
}: MessageListProps) {
  const parentRef = useRef<HTMLDivElement>(null);
  const [pickerForMessageId, setPickerForMessageId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [savingEdit, setSavingEdit] = useState(false);

  const virtualizer = useVirtualizer({
    count: messages.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 84,
    overscan: 8,
  });

  useEffect(() => {
    if (messages.length > 0 && parentRef.current) {
      const el = parentRef.current;
      const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 180;
      if (nearBottom) {
        virtualizer.scrollToIndex(messages.length - 1, { align: "end" });
      }
    }
  }, [messages.length, virtualizer]);

  useEffect(() => {
    if (!editingMessageId) {
      setEditDraft("");
      return;
    }
    const target = messages.find((m) => m.id === editingMessageId);
    if (target) {
      setEditDraft(target.text);
      const idx = messages.findIndex((m) => m.id === editingMessageId);
      if (idx >= 0) {
        virtualizer.scrollToIndex(idx, { align: "auto" });
      }
    }
  }, [editingMessageId, messages, virtualizer]);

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

  return (
    <div ref={parentRef} className="message-scroll-container">
      {hasMore && (
        <div className="load-older-bar">
          <button
            type="button"
            className="btn-secondary"
            onClick={onLoadOlder}
            disabled={loadingMore}
          >
            {loadingMore ? "Loading older..." : "Load older messages"}
          </button>
        </div>
      )}

      <div
        style={{
          height: `${virtualizer.getTotalSize()}px`,
          width: "100%",
          position: "relative",
        }}
      >
        {virtualizer.getVirtualItems().map((virtualRow) => {
          const message = messages[virtualRow.index];
          const member = membersByUserId.get(message.author_id);
          const authorName =
            member?.user?.display_name ?? member?.user?.username ?? message.author_id;
          const initials = authorName.slice(0, 2).toUpperCase();
          const presence = presenceByUser[message.author_id] ?? "offline";
          const isSending = message.client_status === "sending";
          const isFailed = message.client_status === "failed";
          const isDeleted = Boolean(message.is_deleted);
          const isOwn = message.author_id === currentUserId;
          const canDelete =
            !isSending &&
            !isFailed &&
            !isDeleted &&
            (isOwn || currentRole === "owner" || currentRole === "admin");
          const canEdit = !isSending && !isFailed && !isDeleted && isOwn;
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
              key={message.client_msg_id ?? message.id}
              data-index={virtualRow.index}
              ref={virtualizer.measureElement}
              className={`message-row ${isSending ? "is-sending" : ""} ${isFailed ? "is-failed" : ""} ${isDeleted ? "is-deleted" : ""}`}
              style={{
                position: "absolute",
                top: 0,
                left: 0,
                width: "100%",
                transform: `translateY(${virtualRow.start}px)`,
              }}
            >
              {!isSending && !isFailed && !isDeleted && (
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
                  <Suspense fallback={<div className="emoji-picker-loading">Loading emojis…</div>}>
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
                  {member?.role && <span className="role-badge">{member.role}</span>}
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
                      {`${message.reply_count} ${message.reply_count === 1 ? "reply" : "replies"}`}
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
  );
}
