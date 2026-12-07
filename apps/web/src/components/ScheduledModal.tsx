import type { ChannelDTO, ScheduledMessageDTO } from "@connect/shared-types";
import { Modal } from "./Modal";

interface ScheduledModalProps {
  open: boolean;
  items: ScheduledMessageDTO[];
  channels: ChannelDTO[];
  loading: boolean;
  onCancelItem: (scheduledId: string) => Promise<void>;
  onClose: () => void;
}

export function ScheduledModal({
  open,
  items,
  channels,
  loading,
  onCancelItem,
  onClose,
}: ScheduledModalProps) {
  const channelMap = new Map(channels.map((c) => [c.id, c]));

  return (
    <Modal open={open} title="Scheduled Messages & Reminders" onClose={onClose}>
      {loading ? (
        <div className="skeleton-stack">
          <div className="skeleton-line skeleton-text" />
          <div className="skeleton-line skeleton-text short" />
        </div>
      ) : items.length === 0 ? (
        <div className="palette-empty">
          No pending scheduled messages or reminders. Use the ⏰ Send Later button or{" "}
          <code>/remind in 10m ...</code> to schedule one.
        </div>
      ) : (
        <div className="scheduled-list">
          {items.map((item) => {
            const ch = channelMap.get(item.channel_id);
            return (
              <div key={item.id} className="scheduled-item">
                <div className="scheduled-item-meta">
                  <span className={`role-badge ${item.kind === "reminder" ? "bot-badge" : ""}`}>
                    {item.kind === "reminder" ? "⏰ Reminder" : "🕒 Scheduled"}
                  </span>
                  <span className="scheduled-channel">
                    #{ch?.slug ?? item.channel_id.slice(-6)}
                  </span>
                  <span className="scheduled-time">
                    {new Date(item.run_at).toLocaleString()}
                  </span>
                </div>
                <div className="scheduled-text">{item.text}</div>
                <div className="scheduled-actions">
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={() => void onCancelItem(item.id)}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </Modal>
  );
}
