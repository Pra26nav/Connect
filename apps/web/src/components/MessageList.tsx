import { useEffect, useRef } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import type { WorkspaceMemberDTO } from "@connect/shared-types";
import type { ClientMessage } from "../lib/cache";

interface MessageListProps {
  messages: ClientMessage[];
  membersByUserId: Map<string, WorkspaceMemberDTO>;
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
}

export function MessageList({
  messages,
  membersByUserId,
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
}: MessageListProps) {
  const parentRef = useRef<HTMLDivElement>(null);

  const virtualizer = useVirtualizer({
    count: messages.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 78,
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
          const isSending = message.client_status === "sending";
          const isFailed = message.client_status === "failed";

          return (
            <article
              key={message.client_msg_id ?? message.id}
              data-index={virtualRow.index}
              ref={virtualizer.measureElement}
              className={`message-row ${isSending ? "is-sending" : ""} ${isFailed ? "is-failed" : ""}`}
              style={{
                position: "absolute",
                top: 0,
                left: 0,
                width: "100%",
                transform: `translateY(${virtualRow.start}px)`,
              }}
            >
              <div className="message-avatar" aria-hidden="true">
                {initials}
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
                  {isSending && <span className="status-sending">Sending…</span>}
                  {isFailed && <span className="status-failed">Failed to send</span>}
                </div>

                <div className="message-body">{message.text}</div>

                <div className="message-actions-row">
                  {!isSending && !isFailed && (
                    <button
                      type="button"
                      className="thread-trigger"
                      onClick={() => onOpenThread(message.id)}
                    >
                      {message.reply_count > 0
                        ? `${message.reply_count} ${message.reply_count === 1 ? "reply" : "replies"}`
                        : "Reply in thread"}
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
