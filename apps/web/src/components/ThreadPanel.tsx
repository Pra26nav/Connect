import { FormEvent, lazy, Suspense, useState } from "react";
import type { WorkspaceMemberDTO } from "@connect/shared-types";
import type { ClientMessage } from "../lib/cache";
import { MarkdownText } from "./MarkdownText";

const EmojiPicker = lazy(() => import("./EmojiPicker"));

interface ThreadPanelProps {
  rootMessage: ClientMessage | undefined;
  replies: ClientMessage[];
  membersByUserId: Map<string, WorkspaceMemberDTO>;
  isLoading: boolean;
  error: string | null;
  onRetryLoad: () => void;
  onClose: () => void;
  onSendReply: (text: string) => void;
  onRetryReply: (msg: ClientMessage) => void;
  onDismissFailed: (msg: ClientMessage) => void;
  onToggleReaction: (messageId: string, emoji: string) => void;
}

export function ThreadPanel({
  rootMessage,
  replies,
  membersByUserId,
  isLoading,
  error,
  onRetryLoad,
  onClose,
  onSendReply,
  onRetryReply,
  onDismissFailed,
  onToggleReaction,
}: ThreadPanelProps) {
  const [replyDraft, setReplyDraft] = useState("");
  const [pickerReplyId, setPickerReplyId] = useState<string | null>(null);

  const renderAuthor = (authorId: string) => {
    const member = membersByUserId.get(authorId);
    return member?.user?.display_name ?? member?.user?.username ?? authorId;
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = replyDraft.trim();
    if (!trimmed) return;
    onSendReply(trimmed);
    setReplyDraft("");
  };

  return (
    <aside className="thread-pane" aria-label="Thread replies">
      <div className="thread-header">
        <div>
          <h2 className="thread-title">Thread</h2>
          {rootMessage && (
            <span className="thread-subtitle">
              {renderAuthor(rootMessage.author_id)}
            </span>
          )}
        </div>
        <button
          type="button"
          className="icon-button"
          onClick={onClose}
          aria-label="Close thread panel"
        >
          ✕
        </button>
      </div>

      <div className="thread-scroll">
        {rootMessage && (
          <div className="thread-root-card">
            <div className="message-meta">
              <span className="message-author">{renderAuthor(rootMessage.author_id)}</span>
              <span className="message-time">
                {new Date(rootMessage.created_at).toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                })}
              </span>
            </div>
            <div className="message-body">{rootMessage.text}</div>
          </div>
        )}

        <div className="thread-divider">
          <span>
            {replies.length} {replies.length === 1 ? "reply" : "replies"}
          </span>
        </div>

        {isLoading ? (
          <div className="skeleton-stack" aria-label="Loading thread replies">
            <div className="skeleton-line skeleton-text" />
            <div className="skeleton-line skeleton-text short" />
            <div className="skeleton-line skeleton-text" />
          </div>
        ) : error ? (
          <div className="pane-error" role="alert">
            <span>{error}</span>
            <button type="button" className="btn-secondary" onClick={onRetryLoad}>
              Retry
            </button>
          </div>
        ) : replies.length === 0 ? (
          <div className="thread-empty">No replies yet. Add to the thread below.</div>
        ) : (
          <div className="thread-replies-list">
            {replies.map((reply) => {
              const authorName = renderAuthor(reply.author_id);
              const isSending = reply.client_status === "sending";
              const isFailed = reply.client_status === "failed";
              const isDeleted = Boolean(reply.is_deleted);
              const reactionEntries = Object.entries(reply.reactions ?? {}).filter(
                ([, count]) => count > 0
              );

              return (
                <div
                  key={reply.client_msg_id ?? reply.id}
                  className={`thread-reply-item ${isSending ? "is-sending" : ""} ${isFailed ? "is-failed" : ""}`}
                >
                  <div className="message-avatar small" aria-hidden="true">
                    {authorName.slice(0, 2).toUpperCase()}
                  </div>
                  <div className="message-content">
                    <div className="message-meta">
                      <span className="message-author">{authorName}</span>
                      {isSending && <span className="status-sending">Sending…</span>}
                      {isFailed && <span className="status-failed">Failed</span>}
                      {!isSending && !isFailed && !isDeleted && (
                        <button
                          type="button"
                          className="toolbar-btn"
                          onClick={() =>
                            setPickerReplyId(pickerReplyId === reply.id ? null : reply.id)
                          }
                          title="Add reaction"
                          aria-label="Add reaction to reply"
                        >
                          😊+
                        </button>
                      )}
                    </div>
                    {pickerReplyId === reply.id && (
                      <div className="emoji-picker-anchor">
                        <Suspense fallback={<div className="emoji-picker-loading">Loading…</div>}>
                          <EmojiPicker
                            onSelect={(emoji) => onToggleReaction(reply.id, emoji)}
                            onClose={() => setPickerReplyId(null)}
                          />
                        </Suspense>
                      </div>
                    )}
                    <div className="message-body">
                      {isDeleted ? (
                        <span className="message-deleted-body">This message was deleted.</span>
                      ) : (
                        <MarkdownText text={reply.text} />
                      )}
                    </div>
                    {reactionEntries.length > 0 && !isDeleted && (
                      <div className="reactions-bar">
                        {reactionEntries.map(([emoji, count]) => (
                          <button
                            key={`${emoji}-${count}`}
                            type="button"
                            className="reaction-pill pop-animate"
                            onClick={() => onToggleReaction(reply.id, emoji)}
                          >
                            <span className="reaction-emoji">{emoji}</span>
                            <span className="reaction-count">{count}</span>
                          </button>
                        ))}
                      </div>
                    )}
                    {isFailed && (
                      <div className="failed-actions">
                        <button
                          type="button"
                          className="btn-retry"
                          onClick={() => onRetryReply(reply)}
                        >
                          Retry
                        </button>
                        <button
                          type="button"
                          className="link-button"
                          onClick={() => onDismissFailed(reply)}
                        >
                          Dismiss
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="thread-composer">
        <form className="composer-form" onSubmit={handleSubmit}>
          <input
            className="composer-input"
            placeholder="Reply in thread..."
            value={replyDraft}
            onChange={(e) => setReplyDraft(e.target.value)}
            aria-label="Reply in thread"
          />
          <button className="composer-button" type="submit" disabled={!replyDraft.trim()}>
            Reply
          </button>
        </form>
      </div>
    </aside>
  );
}
