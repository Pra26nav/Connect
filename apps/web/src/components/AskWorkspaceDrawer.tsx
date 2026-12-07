import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import type { RagCitationDTO } from "@connect/shared-types";
import { apiClient } from "../lib/api";
import { MarkdownText } from "./MarkdownText";

export type AiDrawerMode = "closed" | "ask" | "catchup";

interface AskWorkspaceDrawerProps {
  mode: AiDrawerMode;
  workspaceSlug: string;
  accessToken: string;
  activeChannelId: string | null;
  activeChannelName?: string;
  onModeChange: (mode: AiDrawerMode) => void;
  onJumpToChannel: (channelId: string) => void;
}

export function AskWorkspaceDrawer({
  mode,
  workspaceSlug,
  accessToken,
  activeChannelId,
  activeChannelName,
  onModeChange,
  onJumpToChannel,
}: AskWorkspaceDrawerProps) {
  const [question, setQuestion] = useState("");
  const [askAnswer, setAskAnswer] = useState("");
  const [citations, setCitations] = useState<RagCitationDTO[]>([]);
  const [askStreaming, setAskStreaming] = useState(false);
  const [askError, setAskError] = useState<string | null>(null);

  const [catchupText, setCatchupText] = useState("");
  const [catchupCached, setCatchupCached] = useState(false);
  const [catchupStreaming, setCatchupStreaming] = useState(false);
  const [catchupError, setCatchupError] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);

  const runCatchMeUp = useCallback(async () => {
    if (!activeChannelId) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setCatchupText("");
    setCatchupCached(false);
    setCatchupError(null);
    setCatchupStreaming(true);

    try {
      await apiClient.streamCatchMeUp(
        workspaceSlug,
        accessToken,
        activeChannelId,
        {
          onMeta: (meta) => setCatchupCached(Boolean(meta.cached)),
          onToken: (delta) => setCatchupText((prev) => prev + delta),
        },
        controller.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setCatchupError(err instanceof Error ? err.message : "Catch Me Up failed");
      }
    } finally {
      setCatchupStreaming(false);
    }
  }, [workspaceSlug, accessToken, activeChannelId]);

  useEffect(() => {
    if (mode === "catchup" && activeChannelId) {
      void runCatchMeUp();
    }
    return () => {
      abortRef.current?.abort();
    };
  }, [mode, activeChannelId, runCatchMeUp]);

  if (mode === "closed") return null;

  const runAsk = async (q: string) => {
    const trimmed = q.trim();
    if (!trimmed) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setAskAnswer("");
    setCitations([]);
    setAskError(null);
    setAskStreaming(true);

    try {
      await apiClient.streamAskWorkspace(
        workspaceSlug,
        accessToken,
        trimmed,
        {
          onCitations: (items) => setCitations(items),
          onToken: (delta) => setAskAnswer((prev) => prev + delta),
        },
        controller.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setAskError(err instanceof Error ? err.message : "Failed to query workspace");
      }
    } finally {
      setAskStreaming(false);
    }
  };

  const handleAskSubmit = (e: FormEvent) => {
    e.preventDefault();
    void runAsk(question);
  };

  return (
    <aside className="ai-drawer" aria-label="Workspace AI Assistant">
      <div className="thread-header">
        <div className="ai-drawer-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "ask"}
            className={`ai-tab-btn ${mode === "ask" ? "active" : ""}`}
            onClick={() => onModeChange("ask")}
          >
            ✨ Ask Workspace
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "catchup"}
            className={`ai-tab-btn ${mode === "catchup" ? "active" : ""}`}
            disabled={!activeChannelId}
            onClick={() => onModeChange("catchup")}
          >
            ⚡ Catch Me Up
          </button>
        </div>
        <button
          type="button"
          className="icon-button"
          onClick={() => {
            abortRef.current?.abort();
            onModeChange("closed");
          }}
          aria-label="Close AI drawer"
        >
          ✕
        </button>
      </div>

      {mode === "ask" ? (
        <div className="ai-drawer-body">
          <form className="ai-ask-form" onSubmit={handleAskSubmit}>
            <input
              className="field-input"
              placeholder="Ask anything across accessible channels..."
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              aria-label="Ask workspace question"
            />
            <button
              type="submit"
              className="btn-primary"
              disabled={!question.trim() || askStreaming}
            >
              {askStreaming ? "Thinking…" : "Ask"}
            </button>
          </form>

          {!askAnswer && !askStreaming && !askError && (
            <div className="ai-empty-state">
              <p>Answers are retrieved strictly from channels you have access to in {workspaceSlug}.</p>
              <div className="demo-pills">
                {[
                  "What were the latest engineering updates?",
                  "Summarize recent Q4 announcements",
                ].map((sample) => (
                  <button
                    key={sample}
                    type="button"
                    className="demo-pill"
                    onClick={() => {
                      setQuestion(sample);
                      void runAsk(sample);
                    }}
                  >
                    {sample}
                  </button>
                ))}
              </div>
            </div>
          )}

          {askError && (
            <div className="pane-error" role="alert">
              <span>{askError}</span>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void runAsk(question)}
              >
                Retry
              </button>
            </div>
          )}

          {(askAnswer || askStreaming) && (
            <div className="ai-stream-box">
              <MarkdownText text={askAnswer || "Searching workspace knowledge…"} />
              {askStreaming && <span className="ai-cursor" aria-hidden="true">▌</span>}
            </div>
          )}

          {citations.length > 0 && (
            <div className="ai-citations-section">
              <div className="ai-citations-heading">Sources</div>
              <div className="ai-citations-list">
                {citations.map((c) => (
                  <button
                    key={`${c.channel_id}-${c.seq_start}-${c.index}`}
                    type="button"
                    className="ai-citation-card"
                    onClick={() => onJumpToChannel(c.channel_id)}
                  >
                    <div className="ai-citation-head">
                      <span>
                        [{c.index}] #{c.channel_slug ?? "channel"} · seq {c.seq_start}
                        {c.seq_end !== c.seq_start ? `–${c.seq_end}` : ""}
                      </span>
                      <span className="ai-score-badge">{Math.round(c.score * 100)}%</span>
                    </div>
                    <div className="ai-citation-excerpt">{c.excerpt}</div>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="ai-drawer-body">
          <div className="ai-catchup-bar">
            <span>
              Unread summary for <strong>#{activeChannelName ?? "channel"}</strong>
            </span>
            {catchupCached && <span className="ai-cached-badge">Cached</span>}
            <button
              type="button"
              className="btn-secondary"
              disabled={catchupStreaming}
              onClick={() => void runCatchMeUp()}
            >
              ↻ Refresh
            </button>
          </div>

          {catchupError && (
            <div className="pane-error" role="alert">
              <span>{catchupError}</span>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void runCatchMeUp()}
              >
                Retry
              </button>
            </div>
          )}

          {(catchupText || catchupStreaming) && (
            <div className="ai-stream-box">
              <MarkdownText text={catchupText || "Summarizing unread messages…"} />
              {catchupStreaming && <span className="ai-cursor" aria-hidden="true">▌</span>}
            </div>
          )}
        </div>
      )}
    </aside>
  );
}
