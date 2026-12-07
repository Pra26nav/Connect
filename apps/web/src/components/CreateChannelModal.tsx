import { FormEvent, useState } from "react";
import type { ChannelType } from "@connect/shared-types";
import { Modal } from "./Modal";

interface CreateChannelModalProps {
  open: boolean;
  onClose: () => void;
  onSubmit: (payload: {
    name: string;
    topic?: string;
    channel_type: ChannelType;
  }) => Promise<void>;
}

export function CreateChannelModal({ open, onClose, onSubmit }: CreateChannelModalProps) {
  const [name, setName] = useState("");
  const [topic, setTopic] = useState("");
  const [channelType, setChannelType] = useState<ChannelType>("public");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSubmitting(true);
    setError(null);
    try {
      await onSubmit({
        name: name.trim(),
        topic: topic.trim() || undefined,
        channel_type: channelType,
      });
      setName("");
      setTopic("");
      setChannelType("public");
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create channel");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal open={open} title="Create a channel" onClose={onClose}>
      <form className="modal-form" onSubmit={handleSubmit}>
        <label className="field-label">
          Channel type
          <select
            className="field-input"
            value={channelType}
            onChange={(e) => setChannelType(e.target.value as ChannelType)}
          >
            <option value="public">Public channel</option>
            <option value="private">Private channel</option>
          </select>
        </label>

        <label className="field-label">
          Name
          <input
            className="field-input"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. product-launch"
            maxLength={80}
            required
          />
        </label>

        <label className="field-label">
          Topic (optional)
          <input
            className="field-input"
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            placeholder="What is this channel about?"
          />
        </label>

        {error && (
          <div className="pane-error" role="alert">
            {error}
          </div>
        )}

        <div className="modal-actions">
          <button type="button" className="btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn-primary" disabled={submitting || !name.trim()}>
            {submitting ? "Creating..." : "Create"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
