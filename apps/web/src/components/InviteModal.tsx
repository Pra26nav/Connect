import { FormEvent, useState } from "react";
import type { InviteDTO, WorkspaceRole } from "@connect/shared-types";
import { Modal } from "./Modal";

interface InviteModalProps {
  open: boolean;
  workspaceSlug: string;
  onClose: () => void;
  onCreateInvite: (role: WorkspaceRole) => Promise<InviteDTO>;
}

export function InviteModal({
  open,
  workspaceSlug,
  onClose,
  onCreateInvite,
}: InviteModalProps) {
  const [role, setRole] = useState<WorkspaceRole>("member");
  const [invite, setInvite] = useState<InviteDTO | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const created = await onCreateInvite(role);
      setInvite(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create invite");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal open={open} title={`Invite people to ${workspaceSlug}`} onClose={onClose}>
      <form className="modal-form" onSubmit={handleCreate}>
        <label className="field-label">
          Role
          <select
            className="field-input"
            value={role}
            onChange={(e) => setRole(e.target.value as WorkspaceRole)}
          >
            <option value="member">Member</option>
            <option value="guest">Guest</option>
            <option value="admin">Admin</option>
          </select>
        </label>

        {error && (
          <div className="pane-error" role="alert">
            {error}
          </div>
        )}

        {invite && (
          <div className="invite-result">
            <div className="invite-code-label">Shareable invite code</div>
            <code className="invite-code-box">{invite.code}</code>
          </div>
        )}

        <div className="modal-actions">
          <button type="button" className="btn-secondary" onClick={onClose}>
            Close
          </button>
          <button type="submit" className="btn-primary" disabled={loading}>
            {loading ? "Generating..." : "Generate Invite"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
