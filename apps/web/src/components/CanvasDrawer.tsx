import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type {
  CanvasBlockDTO,
  CanvasBlockInputDTO,
  CanvasChecklistItemDTO,
  CanvasDTO,
  WorkspaceMemberDTO,
} from "@connect/shared-types";
import { ApiError, apiClient } from "../lib/api";
import { applyCanvasUpdatedToCache, canvasQueryKey } from "../lib/cache";
import { MarkdownText } from "./MarkdownText";

interface CanvasDrawerProps {
  open: boolean;
  workspaceSlug: string;
  accessToken: string;
  channelId: string | null;
  channelName?: string;
  currentUserId: string;
  membersByUserId: Map<string, WorkspaceMemberDTO>;
  onClose: () => void;
}

interface ConflictState {
  code: string;
  message: string;
  latestCanvas: CanvasDTO | null;
  pendingBlocks: CanvasBlockInputDTO[] | null;
}

function toBlockInputs(blocks: CanvasBlockDTO[]): CanvasBlockInputDTO[] {
  return blocks.map((b) => ({
    id: b.id,
    type: b.type,
    content: b.content,
    items: (b.items ?? []).map((it) => ({
      id: it.id,
      text: it.text,
      checked: it.checked,
    })),
  }));
}

function isBlockLockedByOther(block: CanvasBlockDTO, currentUserId: string): boolean {
  if (!block.lock_owner || block.lock_owner === currentUserId) return false;
  if (!block.lock_expires_at) return false;
  return new Date(block.lock_expires_at).getTime() > Date.now();
}

export function CanvasDrawer({
  open,
  workspaceSlug,
  accessToken,
  channelId,
  channelName,
  currentUserId,
  membersByUserId,
  onClose,
}: CanvasDrawerProps) {
  const queryClient = useQueryClient();

  const [editingBlockId, setEditingBlockId] = useState<string | null>(null);
  const [editingBaseVersion, setEditingBaseVersion] = useState<number | null>(null);
  const [draftContent, setDraftContent] = useState("");
  const [draftItems, setDraftItems] = useState<CanvasChecklistItemDTO[]>([]);
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState<ConflictState | null>(null);

  const canvasQuery = useQuery({
    queryKey: canvasQueryKey(workspaceSlug, channelId),
    queryFn: () => apiClient.getCanvas(workspaceSlug, accessToken, channelId!),
    enabled: Boolean(open && workspaceSlug && accessToken && channelId),
  });

  // Reset local editor & conflict state when channel changes or drawer closes
  useEffect(() => {
    setEditingBlockId(null);
    setEditingBaseVersion(null);
    setConflict(null);
  }, [channelId, open]);

  // Surface conflict alert if server version advances while user is actively editing a block
  useEffect(() => {
    if (!editingBlockId || editingBaseVersion === null || !canvasQuery.data) return;
    if (canvasQuery.data.version > editingBaseVersion) {
      setConflict((prev) =>
        prev ?? {
          code: "VERSION_CONFLICT",
          message: `Canvas was updated remotely to v${canvasQuery.data.version} while you were editing.`,
          latestCanvas: canvasQuery.data,
          pendingBlocks: null,
        }
      );
    }
  }, [canvasQuery.data, editingBlockId, editingBaseVersion]);

  if (!open || !channelId) return null;

  const canvas = canvasQuery.data;

  const resolveDisplayName = (uid: string | null | undefined) => {
    if (!uid) return "Teammate";
    if (uid === currentUserId) return "You";
    const m = membersByUserId.get(uid);
    return m?.user?.display_name ?? m?.user?.username ?? uid;
  };

  const handleApiConflict = (err: unknown, pendingBlocks: CanvasBlockInputDTO[] | null) => {
    if (err instanceof ApiError && err.status === 409) {
      const payload = (err.data ?? {}) as {
        code?: string;
        detail?: string;
        canvas?: CanvasDTO;
      };
      if (payload.canvas) {
        applyCanvasUpdatedToCache(queryClient, workspaceSlug, payload.canvas);
      }
      setConflict({
        code: payload.code ?? err.code ?? "CONFLICT",
        message: payload.detail ?? err.message,
        latestCanvas: payload.canvas ?? null,
        pendingBlocks,
      });
      return;
    }
    setConflict({
      code: "ERROR",
      message: err instanceof Error ? err.message : "Canvas update failed",
      latestCanvas: null,
      pendingBlocks: null,
    });
  };

  const handleStartEdit = async (block: CanvasBlockDTO) => {
    if (!canvas) return;
    setConflict(null);
    try {
      const locked = await apiClient.acquireCanvasLock(workspaceSlug, accessToken, channelId, {
        block_id: block.id,
        ttl_seconds: 60,
      });
      applyCanvasUpdatedToCache(queryClient, workspaceSlug, locked);
      const refreshedBlock = locked.blocks.find((b) => b.id === block.id) ?? block;
      setEditingBlockId(block.id);
      setEditingBaseVersion(locked.version);
      setDraftContent(refreshedBlock.content);
      setDraftItems(
        (refreshedBlock.items ?? []).map((it) => ({
          id: it.id,
          text: it.text,
          checked: it.checked,
        }))
      );
    } catch (err) {
      handleApiConflict(err, null);
    }
  };

  const handleCancelEdit = async () => {
    const targetBlockId = editingBlockId;
    setEditingBlockId(null);
    setEditingBaseVersion(null);
    setConflict(null);
    if (!targetBlockId) return;
    try {
      const updated = await apiClient.releaseCanvasLock(
        workspaceSlug,
        accessToken,
        channelId,
        targetBlockId
      );
      applyCanvasUpdatedToCache(queryClient, workspaceSlug, updated);
    } catch {
      // ignore unlock failures on cancel
    }
  };

  const handleSaveEdit = async () => {
    if (!canvas || !editingBlockId) return;
    setSaving(true);
    setConflict(null);

    const nextBlocks = toBlockInputs(canvas.blocks).map((b) =>
      b.id === editingBlockId
        ? {
            ...b,
            content: draftContent,
            items: b.type === "checklist" ? draftItems : [],
          }
        : b
    );
    const expectedVersion = editingBaseVersion ?? canvas.version;

    try {
      const saved = await apiClient.updateCanvas(workspaceSlug, accessToken, channelId, {
        expected_version: expectedVersion,
        blocks: nextBlocks,
      });
      applyCanvasUpdatedToCache(queryClient, workspaceSlug, saved);
      const unlocked = await apiClient.releaseCanvasLock(
        workspaceSlug,
        accessToken,
        channelId,
        editingBlockId
      );
      applyCanvasUpdatedToCache(queryClient, workspaceSlug, unlocked);
      setEditingBlockId(null);
      setEditingBaseVersion(null);
    } catch (err) {
      handleApiConflict(err, nextBlocks);
    } finally {
      setSaving(false);
    }
  };

  const handleAddBlock = async (type: "markdown" | "checklist") => {
    if (!canvas) return;
    setConflict(null);
    const newId = `blk-${crypto.randomUUID().slice(0, 8)}`;
    const newBlock: CanvasBlockInputDTO =
      type === "markdown"
        ? {
            id: newId,
            type: "markdown",
            content: "New note…",
            items: [],
          }
        : {
            id: newId,
            type: "checklist",
            content: "Checklist",
            items: [{ id: `chk-${crypto.randomUUID().slice(0, 6)}`, text: "First item", checked: false }],
          };
    const nextBlocks = [...toBlockInputs(canvas.blocks), newBlock];
    try {
      const saved = await apiClient.updateCanvas(workspaceSlug, accessToken, channelId, {
        expected_version: canvas.version,
        blocks: nextBlocks,
      });
      applyCanvasUpdatedToCache(queryClient, workspaceSlug, saved);
    } catch (err) {
      handleApiConflict(err, nextBlocks);
    }
  };

  const handleDeleteBlock = async (blockId: string) => {
    if (!canvas) return;
    setConflict(null);
    const nextBlocks = toBlockInputs(canvas.blocks).filter((b) => b.id !== blockId);
    try {
      const saved = await apiClient.updateCanvas(workspaceSlug, accessToken, channelId, {
        expected_version: canvas.version,
        blocks: nextBlocks,
      });
      applyCanvasUpdatedToCache(queryClient, workspaceSlug, saved);
      if (editingBlockId === blockId) {
        setEditingBlockId(null);
        setEditingBaseVersion(null);
      }
    } catch (err) {
      handleApiConflict(err, nextBlocks);
    }
  };

  const handleToggleChecklistItem = async (blockId: string, itemId: string) => {
    if (!canvas) return;
    setConflict(null);
    const nextBlocks = toBlockInputs(canvas.blocks).map((b) => {
      if (b.id !== blockId) return b;
      return {
        ...b,
        items: (b.items ?? []).map((it) =>
          it.id === itemId ? { ...it, checked: !it.checked } : it
        ),
      };
    });
    try {
      const saved = await apiClient.updateCanvas(workspaceSlug, accessToken, channelId, {
        expected_version: canvas.version,
        blocks: nextBlocks,
      });
      applyCanvasUpdatedToCache(queryClient, workspaceSlug, saved);
    } catch (err) {
      handleApiConflict(err, nextBlocks);
    }
  };

  const handleLoadLatestFromConflict = async () => {
    const heldBlockId = editingBlockId;
    setConflict(null);
    setEditingBlockId(null);
    setEditingBaseVersion(null);
    if (heldBlockId) {
      await apiClient
        .releaseCanvasLock(workspaceSlug, accessToken, channelId, heldBlockId)
        .catch(() => {});
    }
    await canvasQuery.refetch();
  };

  const handleOverwriteFromConflict = async () => {
    if (!conflict?.latestCanvas || !conflict.pendingBlocks) return;
    setSaving(true);
    try {
      const saved = await apiClient.updateCanvas(workspaceSlug, accessToken, channelId, {
        expected_version: conflict.latestCanvas.version,
        blocks: conflict.pendingBlocks,
      });
      applyCanvasUpdatedToCache(queryClient, workspaceSlug, saved);
      if (editingBlockId) {
        const unlocked = await apiClient.releaseCanvasLock(
          workspaceSlug,
          accessToken,
          channelId,
          editingBlockId
        );
        applyCanvasUpdatedToCache(queryClient, workspaceSlug, unlocked);
      }
      setConflict(null);
      setEditingBlockId(null);
      setEditingBaseVersion(null);
    } catch (err) {
      handleApiConflict(err, conflict.pendingBlocks);
    } finally {
      setSaving(false);
    }
  };

  return (
    <aside className="canvas-drawer" aria-label={`Channel canvas for #${channelName ?? "channel"}`}>
      <div className="thread-header">
        <div className="canvas-header-title">
          <h2 className="thread-title">📝 Canvas</h2>
          <span className="thread-subtitle">
            #{channelName ?? "channel"} {canvas ? `· v${canvas.version}` : ""}
          </span>
        </div>
        <button
          type="button"
          className="icon-button"
          onClick={onClose}
          aria-label="Close canvas drawer"
        >
          ✕
        </button>
      </div>

      <div className="canvas-drawer-body">
        {conflict && (
          <div className="canvas-conflict-banner" role="alert">
            <div className="canvas-conflict-text">
              <strong>{conflict.code === "LOCK_CONFLICT" ? "Editing lock conflict" : "Version conflict"}:</strong>{" "}
              {conflict.message}
            </div>
            <div className="canvas-conflict-actions">
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void handleLoadLatestFromConflict()}
              >
                Load latest
              </button>
              {conflict.code === "VERSION_CONFLICT" &&
                conflict.latestCanvas &&
                conflict.pendingBlocks && (
                  <button
                    type="button"
                    className="btn-primary"
                    disabled={saving}
                    onClick={() => void handleOverwriteFromConflict()}
                  >
                    Overwrite with my edits
                  </button>
                )}
            </div>
          </div>
        )}

        <div className="canvas-toolbar">
          <button
            type="button"
            className="btn-secondary"
            disabled={!canvas}
            onClick={() => void handleAddBlock("markdown")}
          >
            + Markdown block
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={!canvas}
            onClick={() => void handleAddBlock("checklist")}
          >
            + Checklist block
          </button>
        </div>

        {canvasQuery.isLoading ? (
          <div className="skeleton-stack" aria-label="Loading canvas">
            <div className="skeleton-line skeleton-text" />
            <div className="skeleton-line skeleton-text short" />
          </div>
        ) : canvasQuery.error ? (
          <div className="pane-error" role="alert">
            <span>
              {canvasQuery.error instanceof Error
                ? canvasQuery.error.message
                : "Failed to load canvas"}
            </span>
            <button type="button" className="btn-secondary" onClick={() => void canvasQuery.refetch()}>
              Retry
            </button>
          </div>
        ) : (
          <div className="canvas-blocks-list">
            {(canvas?.blocks ?? []).map((block) => {
              const isEditing = editingBlockId === block.id;
              const lockedByOther = isBlockLockedByOther(block, currentUserId);
              const lockLabel = block.lock_owner
                ? block.lock_owner === currentUserId
                  ? "🔒 Editing (You)"
                  : `🔒 Locked by ${resolveDisplayName(block.lock_owner)}`
                : null;

              return (
                <section
                  key={block.id}
                  className={`canvas-block-card ${lockedByOther ? "is-locked-other" : ""} ${
                    isEditing ? "is-editing" : ""
                  }`}
                  aria-label={`${block.type} block`}
                >
                  <div className="canvas-block-head">
                    <span className="canvas-block-kind">{block.type}</span>
                    {lockLabel && <span className="canvas-lock-badge">{lockLabel}</span>}
                    <div className="canvas-block-actions">
                      {!isEditing && (
                        <>
                          <button
                            type="button"
                            className="link-button"
                            disabled={lockedByOther}
                            aria-label={`Edit ${block.type} block`}
                            onClick={() => void handleStartEdit(block)}
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            className="link-button danger"
                            disabled={lockedByOther}
                            aria-label={`Delete ${block.type} block`}
                            onClick={() => void handleDeleteBlock(block.id)}
                          >
                            Delete
                          </button>
                        </>
                      )}
                    </div>
                  </div>

                  {isEditing ? (
                    <div className="canvas-block-editor">
                      {block.type === "markdown" ? (
                        <textarea
                          className="field-input canvas-editor-textarea"
                          rows={5}
                          value={draftContent}
                          onChange={(e) => setDraftContent(e.target.value)}
                          aria-label="Markdown block content"
                        />
                      ) : (
                        <div className="canvas-checklist-editor">
                          <input
                            className="field-input"
                            value={draftContent}
                            onChange={(e) => setDraftContent(e.target.value)}
                            placeholder="Checklist title"
                            aria-label="Checklist block title"
                          />
                          {draftItems.map((item, idx) => (
                            <div key={item.id} className="canvas-checklist-edit-row">
                              <input
                                type="checkbox"
                                checked={item.checked}
                                aria-label={`Toggle item ${idx + 1}`}
                                onChange={(e) =>
                                  setDraftItems((prev) =>
                                    prev.map((it) =>
                                      it.id === item.id ? { ...it, checked: e.target.checked } : it
                                    )
                                  )
                                }
                              />
                              <input
                                className="field-input"
                                value={item.text}
                                aria-label={`Checklist item ${idx + 1} text`}
                                onChange={(e) =>
                                  setDraftItems((prev) =>
                                    prev.map((it) =>
                                      it.id === item.id ? { ...it, text: e.target.value } : it
                                    )
                                  )
                                }
                              />
                              <button
                                type="button"
                                className="link-button"
                                aria-label={`Remove item ${idx + 1}`}
                                onClick={() =>
                                  setDraftItems((prev) => prev.filter((it) => it.id !== item.id))
                                }
                              >
                                ✕
                              </button>
                            </div>
                          ))}
                          <button
                            type="button"
                            className="btn-secondary"
                            onClick={() =>
                              setDraftItems((prev) => [
                                ...prev,
                                {
                                  id: `chk-${crypto.randomUUID().slice(0, 6)}`,
                                  text: "New checklist item",
                                  checked: false,
                                },
                              ])
                            }
                          >
                            + Add item
                          </button>
                        </div>
                      )}

                      <div className="canvas-editor-footer">
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => void handleCancelEdit()}
                        >
                          Cancel
                        </button>
                        <button
                          type="button"
                          className="btn-primary"
                          disabled={saving}
                          onClick={() => void handleSaveEdit()}
                        >
                          {saving ? "Saving…" : "Save block"}
                        </button>
                      </div>
                    </div>
                  ) : block.type === "markdown" ? (
                    <div className="canvas-block-markdown">
                      <MarkdownText text={block.content} />
                    </div>
                  ) : (
                    <div className="canvas-checklist-view">
                      {block.content && <div className="canvas-checklist-title">{block.content}</div>}
                      <ul className="canvas-checklist-items">
                        {(block.items ?? []).map((item) => (
                          <li key={item.id} className="canvas-checklist-item">
                            <label className="canvas-checklist-label">
                              <input
                                type="checkbox"
                                checked={item.checked}
                                disabled={lockedByOther}
                                onChange={() => void handleToggleChecklistItem(block.id, item.id)}
                              />
                              <span className={item.checked ? "is-checked" : ""}>{item.text}</span>
                            </label>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </section>
              );
            })}
          </div>
        )}
      </div>
    </aside>
  );
}
