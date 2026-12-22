import { FormEvent, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { ChannelDTO, WorkspaceDTO, WorkspaceThemeDTO } from "@connect/shared-types";
import { apiClient } from "../lib/api";
import { applyWorkspaceThemeToRoot } from "../lib/themeInjector";
import { Modal } from "./Modal";

interface AdminAnalyticsModalProps {
  open: boolean;
  workspaceSlug: string;
  accessToken: string;
  channels: ChannelDTO[];
  initialTheme?: WorkspaceThemeDTO;
  onClose: () => void;
}

const DEFAULT_THEME_PREVIEW: Record<
  "accent_color" | "accent_hover_color" | "sidebar_color" | "sidebar_active_color",
  string
> = {
  accent_color: "#1264a3",
  accent_hover_color: "#0b4c8c",
  sidebar_color: "#3f0e40",
  sidebar_active_color: "#1164a3",
};

export function AdminAnalyticsModal({
  open,
  workspaceSlug,
  accessToken,
  channels,
  initialTheme,
  onClose,
}: AdminAnalyticsModalProps) {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<"analytics" | "theme" | "integrations">("analytics");
  const [daysWindow, setDaysWindow] = useState<number>(14);
  const [hoverCell, setHoverCell] = useState<string | null>(null);
  const [webhookName, setWebhookName] = useState("");
  const [webhookChannelId, setWebhookChannelId] = useState("");
  const [createdSecretBanner, setCreatedSecretBanner] = useState<string | null>(null);
  const [apiKeyName, setApiKeyName] = useState("");
  const [apiKeyCapacity, setApiKeyCapacity] = useState(30);
  const [createdApiKeyBanner, setCreatedApiKeyBanner] = useState<string | null>(null);
  const [integrationErr, setIntegrationErr] = useState<string | null>(null);

  const [themeDraft, setThemeDraft] = useState<WorkspaceThemeDTO>({
    accent_color: initialTheme?.accent_color ?? null,
    accent_hover_color: initialTheme?.accent_hover_color ?? null,
    sidebar_color: initialTheme?.sidebar_color ?? null,
    sidebar_active_color: initialTheme?.sidebar_active_color ?? null,
    logo_url: initialTheme?.logo_url ?? null,
  });
  const [savingTheme, setSavingTheme] = useState(false);
  const [themeMsg, setThemeMsg] = useState<string | null>(null);
  const [themeError, setThemeError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setThemeDraft({
      accent_color: initialTheme?.accent_color ?? null,
      accent_hover_color: initialTheme?.accent_hover_color ?? null,
      sidebar_color: initialTheme?.sidebar_color ?? null,
      sidebar_active_color: initialTheme?.sidebar_active_color ?? null,
      logo_url: initialTheme?.logo_url ?? null,
    });
    setThemeMsg(null);
    setThemeError(null);
    setIntegrationErr(null);
    // Reset only when modal opens or workspace changes, not when save mutates initialTheme
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, workspaceSlug]);

  useEffect(() => {
    if (open && !webhookChannelId && channels.length > 0) {
      setWebhookChannelId(channels[0].id);
    }
  }, [open, channels, webhookChannelId]);

  const analyticsQuery = useQuery({
    queryKey: ["admin-analytics", workspaceSlug, daysWindow],
    queryFn: () => apiClient.getAdminAnalytics(workspaceSlug, accessToken, daysWindow),
    enabled: open && tab === "analytics",
  });

  const webhooksQuery = useQuery({
    queryKey: ["webhooks", workspaceSlug],
    queryFn: () => apiClient.listWebhooks(workspaceSlug, accessToken),
    enabled: open && tab === "integrations",
  });

  const apiKeysQuery = useQuery({
    queryKey: ["api-keys", workspaceSlug],
    queryFn: () => apiClient.listApiKeys(workspaceSlug, accessToken),
    enabled: open && tab === "integrations",
  });

  const data = analyticsQuery.data;

  const maxHeatmapValue = useMemo(() => {
    if (!data) return 1;
    let max = 1;
    for (const day of data.days) {
      for (const count of Object.values(day.hourly_counts)) {
        if (count > max) max = count;
      }
    }
    return max;
  }, [data]);

  const maxDailyMessages = useMemo(
    () => Math.max(1, ...(data?.days.map((d) => d.message_count) ?? [1])),
    [data]
  );

  const maxDau = useMemo(
    () => Math.max(1, ...(data?.days.map((d) => d.dau) ?? [1])),
    [data]
  );

  const maxChannelCount = useMemo(
    () => Math.max(1, ...(data?.busiest_channels.map((c) => c.message_count) ?? [1])),
    [data]
  );

  const handleSaveTheme = async (e: FormEvent) => {
    e.preventDefault();
    setSavingTheme(true);
    setThemeMsg(null);
    setThemeError(null);
    try {
      const saved = await apiClient.updateWorkspaceTheme(
        workspaceSlug,
        accessToken,
        themeDraft
      );
      applyWorkspaceThemeToRoot(saved);
      queryClient.setQueryData<WorkspaceDTO[]>(["workspaces"], (prev) =>
        prev?.map((ws) => (ws.slug === workspaceSlug ? { ...ws, theme: saved } : ws))
      );
      setThemeMsg("Workspace theme saved & applied live.");
    } catch (err) {
      setThemeError(err instanceof Error ? err.message : "Failed to save theme");
    } finally {
      setSavingTheme(false);
    }
  };

  const handleResetTheme = async () => {
    const empty: WorkspaceThemeDTO = {
      accent_color: null,
      accent_hover_color: null,
      sidebar_color: null,
      sidebar_active_color: null,
      logo_url: null,
    };
    setThemeDraft(empty);
    applyWorkspaceThemeToRoot(empty);
    setSavingTheme(true);
    setThemeMsg(null);
    setThemeError(null);
    try {
      const saved = await apiClient.updateWorkspaceTheme(workspaceSlug, accessToken, empty);
      queryClient.setQueryData<WorkspaceDTO[]>(["workspaces"], (prev) =>
        prev?.map((ws) => (ws.slug === workspaceSlug ? { ...ws, theme: saved } : ws))
      );
      setThemeMsg("Reset to default Connect theme.");
    } catch (err) {
      setThemeError(err instanceof Error ? err.message : "Failed to reset theme");
    } finally {
      setSavingTheme(false);
    }
  };

  // SVG dimensions for DAU + Message Volume chart
  const trendW = 620;
  const trendH = 180;
  const padX = 36;
  const padY = 20;
  const plotW = trendW - padX * 2;
  const plotH = trendH - padY * 2;

  const dauPoints = useMemo(() => {
    if (!data || data.days.length === 0) return "";
    const count = data.days.length;
    return data.days
      .map((d, idx) => {
        const x = padX + (count === 1 ? plotW / 2 : (idx / (count - 1)) * plotW);
        const y = padY + plotH - (d.dau / maxDau) * plotH;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
  }, [data, maxDau, plotH, plotW]);

  return (
    <Modal open={open} size="wide" title={`Workspace Admin · ${workspaceSlug}`} onClose={onClose}>
      <div className="admin-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "analytics"}
          className={`ai-tab-btn ${tab === "analytics" ? "active" : ""}`}
          onClick={() => setTab("analytics")}
        >
          📊 Analytics
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "theme"}
          className={`ai-tab-btn ${tab === "theme" ? "active" : ""}`}
          onClick={() => setTab("theme")}
        >
          🎨 Workspace Theme
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "integrations"}
          className={`ai-tab-btn ${tab === "integrations" ? "active" : ""}`}
          onClick={() => setTab("integrations")}
        >
          🔌 Bots &amp; Webhooks
        </button>
      </div>

      {tab === "analytics" && (
        <div className="admin-analytics-body">
          <div className="admin-toolbar">
            <span className="admin-section-sub">Activity window</span>
            <select
              className="theme-select"
              value={daysWindow}
              onChange={(e) => setDaysWindow(Number(e.target.value))}
              aria-label="Analytics window"
            >
              <option value={7}>Last 7 days</option>
              <option value={14}>Last 14 days</option>
              <option value={30}>Last 30 days</option>
            </select>
          </div>

          {analyticsQuery.isLoading ? (
            <div className="skeleton-stack" aria-label="Loading analytics">
              <div className="skeleton-line skeleton-text" />
              <div className="skeleton-line skeleton-text" />
              <div className="skeleton-line skeleton-text short" />
            </div>
          ) : analyticsQuery.error ? (
            <div className="pane-error" role="alert">
              <span>
                {analyticsQuery.error instanceof Error
                  ? analyticsQuery.error.message
                  : "Failed to load analytics"}
              </span>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void analyticsQuery.refetch()}
              >
                Retry
              </button>
            </div>
          ) : (
            data && (
              <>
                <div className="kpi-grid">
                  <div className="kpi-card">
                    <span className="kpi-label">Messages</span>
                    <strong className="kpi-value">{data.totals.total_messages}</strong>
                  </div>
                  <div className="kpi-card">
                    <span className="kpi-label">Peak DAU</span>
                    <strong className="kpi-value">{data.totals.peak_dau}</strong>
                  </div>
                  <div className="kpi-card">
                    <span className="kpi-label">Avg DAU</span>
                    <strong className="kpi-value">{data.totals.avg_dau}</strong>
                  </div>
                  <div className="kpi-card">
                    <span className="kpi-label">Reactions</span>
                    <strong className="kpi-value">{data.totals.total_reactions}</strong>
                  </div>
                  <div className="kpi-card">
                    <span className="kpi-label">Uploads</span>
                    <strong className="kpi-value">{data.totals.total_uploads}</strong>
                  </div>
                </div>

                {/* Chart 1: DAU Line + Message Volume Bars (Hand-coded SVG) */}
                <section className="chart-card">
                  <div className="chart-header">
                    <h3>Daily Active Users & Message Volume</h3>
                    <span className="chart-legend">
                      <span className="legend-dot bar" /> Messages ·{" "}
                      <span className="legend-dot line" /> DAU
                    </span>
                  </div>
                  <svg
                    viewBox={`0 0 ${trendW} ${trendH}`}
                    className="analytics-svg"
                    role="img"
                    aria-label="Daily active users and message volume chart"
                  >
                    {[0, 0.5, 1].map((pct) => {
                      const y = padY + plotH - pct * plotH;
                      return (
                        <line
                          key={pct}
                          x1={padX}
                          y1={y}
                          x2={trendW - padX}
                          y2={y}
                          className="svg-grid-line"
                        />
                      );
                    })}

                    {data.days.map((day, idx) => {
                      const barW = Math.max(4, plotW / data.days.length - 6);
                      const cx =
                        padX +
                        (data.days.length === 1
                          ? plotW / 2
                          : (idx / (data.days.length - 1)) * plotW);
                      const barH = (day.message_count / maxDailyMessages) * plotH;
                      return (
                        <g key={day.date}>
                          <rect
                            x={cx - barW / 2}
                            y={padY + plotH - barH}
                            width={barW}
                            height={Math.max(2, barH)}
                            rx={2}
                            className="svg-msg-bar"
                          >
                            <title>
                              {day.date}: {day.message_count} messages, {day.dau} DAU
                            </title>
                          </rect>
                          {(idx === 0 ||
                            idx === data.days.length - 1 ||
                            idx % Math.ceil(data.days.length / 5) === 0) && (
                            <text
                              x={cx}
                              y={trendH - 4}
                              textAnchor="middle"
                              className="svg-axis-label"
                            >
                              {day.date.slice(5)}
                            </text>
                          )}
                        </g>
                      );
                    })}

                    {dauPoints && (
                      <polyline
                        fill="none"
                        points={dauPoints}
                        className="svg-dau-line"
                      />
                    )}

                    {data.days.map((day, idx) => {
                      const cx =
                        padX +
                        (data.days.length === 1
                          ? plotW / 2
                          : (idx / (data.days.length - 1)) * plotW);
                      const cy = padY + plotH - (day.dau / maxDau) * plotH;
                      return (
                        <circle key={`pt-${day.date}`} cx={cx} cy={cy} r={3.5} className="svg-dau-dot">
                          <title>
                            {day.date}: {day.dau} active users
                          </title>
                        </circle>
                      );
                    })}
                  </svg>
                </section>

                {/* Chart 2: Message Volume Heatmap (Hand-coded SVG) */}
                <section className="chart-card">
                  <div className="chart-header">
                    <h3>Hourly Message Heatmap (UTC)</h3>
                    <span className="chart-legend">{hoverCell ?? "Hover cell for details"}</span>
                  </div>
                  <svg
                    viewBox={`0 0 620 ${Math.max(90, data.days.length * 16 + 24)}`}
                    className="analytics-svg"
                    role="img"
                    aria-label="Hourly message volume heatmap"
                  >
                    {Array.from({ length: 24 }).map((_, hour) =>
                      hour % 3 === 0 ? (
                        <text
                          key={`h-${hour}`}
                          x={70 + hour * 22 + 9}
                          y={12}
                          textAnchor="middle"
                          className="svg-axis-label"
                        >
                          {String(hour).padStart(2, "0")}
                        </text>
                      ) : null
                    )}

                    {data.days.map((day, rowIdx) => {
                      const y = 18 + rowIdx * 16;
                      return (
                        <g key={`hm-${day.date}`}>
                          <text x={4} y={y + 10} className="svg-axis-label">
                            {day.date.slice(5)}
                          </text>
                          {Array.from({ length: 24 }).map((_, hour) => {
                            const hKey = String(hour).padStart(2, "0");
                            const count = day.hourly_counts[hKey] ?? 0;
                            const ratio = count / maxHeatmapValue;
                            const level =
                              count === 0
                                ? 0
                                : ratio < 0.25
                                  ? 1
                                  : ratio < 0.55
                                    ? 2
                                    : ratio < 0.85
                                      ? 3
                                      : 4;
                            const label = `${day.date} ${hKey}:00 UTC — ${count} msg`;
                            return (
                              <rect
                                key={`${day.date}-${hKey}`}
                                x={70 + hour * 22}
                                y={y}
                                width={18}
                                height={12}
                                rx={2}
                                className={`heatmap-cell level-${level}`}
                                onMouseEnter={() => setHoverCell(label)}
                              >
                                <title>{label}</title>
                              </rect>
                            );
                          })}
                        </g>
                      );
                    })}
                  </svg>
                </section>

                {/* Chart 3: Busiest Channels (Hand-coded SVG Horizontal Bars) */}
                <section className="chart-card">
                  <div className="chart-header">
                    <h3>Busiest Channels</h3>
                  </div>
                  {data.busiest_channels.length === 0 ? (
                    <div className="palette-empty">No channel activity recorded yet.</div>
                  ) : (
                    <svg
                      viewBox={`0 0 620 ${data.busiest_channels.length * 28 + 8}`}
                      className="analytics-svg"
                      role="img"
                      aria-label="Busiest channels bar chart"
                    >
                      {data.busiest_channels.map((ch, idx) => {
                        const y = 6 + idx * 28;
                        const w = Math.max(8, (ch.message_count / maxChannelCount) * 380);
                        return (
                          <g key={ch.channel_id}>
                            <text x={4} y={y + 14} className="svg-channel-label">
                              #{ch.channel_slug}
                            </text>
                            <rect
                              x={160}
                              y={y + 2}
                              width={w}
                              height={16}
                              rx={4}
                              className="svg-channel-bar"
                            />
                            <text x={168 + w} y={y + 14} className="svg-axis-label">
                              {ch.message_count}
                            </text>
                          </g>
                        );
                      })}
                    </svg>
                  )}
                </section>
              </>
            )
          )}
        </div>
      )}

      {tab === "theme" && (
        <form className="modal-form" onSubmit={handleSaveTheme}>
          <p className="auth-subtitle">
            Preview changes live on <code>:root</code> without React re-renders, then save for all
            workspace members.
          </p>

          <div className="theme-color-grid">
            <label className="field-label">
              Accent color
              <div className="color-input-row">
                <input
                  type="color"
                  value={themeDraft.accent_color ?? DEFAULT_THEME_PREVIEW.accent_color}
                  onChange={(e) => {
                    const next = { ...themeDraft, accent_color: e.target.value };
                    setThemeDraft(next);
                    applyWorkspaceThemeToRoot(next);
                  }}
                />
                <input
                  className="field-input"
                  value={themeDraft.accent_color ?? ""}
                  placeholder="#1264a3"
                  aria-label="Accent color hex"
                  onChange={(e) => {
                    const next = { ...themeDraft, accent_color: e.target.value || null };
                    setThemeDraft(next);
                    applyWorkspaceThemeToRoot(next);
                  }}
                />
              </div>
            </label>

            <label className="field-label">
              Accent hover
              <div className="color-input-row">
                <input
                  type="color"
                  value={themeDraft.accent_hover_color ?? DEFAULT_THEME_PREVIEW.accent_hover_color}
                  onChange={(e) => {
                    const next = { ...themeDraft, accent_hover_color: e.target.value };
                    setThemeDraft(next);
                    applyWorkspaceThemeToRoot(next);
                  }}
                />
                <input
                  className="field-input"
                  value={themeDraft.accent_hover_color ?? ""}
                  placeholder="#0b4c8c"
                  aria-label="Accent hover hex"
                  onChange={(e) => {
                    const next = { ...themeDraft, accent_hover_color: e.target.value || null };
                    setThemeDraft(next);
                    applyWorkspaceThemeToRoot(next);
                  }}
                />
              </div>
            </label>

            <label className="field-label">
              Sidebar color
              <div className="color-input-row">
                <input
                  type="color"
                  value={themeDraft.sidebar_color ?? DEFAULT_THEME_PREVIEW.sidebar_color}
                  onChange={(e) => {
                    const next = { ...themeDraft, sidebar_color: e.target.value };
                    setThemeDraft(next);
                    applyWorkspaceThemeToRoot(next);
                  }}
                />
                <input
                  className="field-input"
                  value={themeDraft.sidebar_color ?? ""}
                  placeholder="#3f0e40"
                  aria-label="Sidebar color hex"
                  onChange={(e) => {
                    const next = { ...themeDraft, sidebar_color: e.target.value || null };
                    setThemeDraft(next);
                    applyWorkspaceThemeToRoot(next);
                  }}
                />
              </div>
            </label>

            <label className="field-label">
              Sidebar active
              <div className="color-input-row">
                <input
                  type="color"
                  value={
                    themeDraft.sidebar_active_color ?? DEFAULT_THEME_PREVIEW.sidebar_active_color
                  }
                  onChange={(e) => {
                    const next = { ...themeDraft, sidebar_active_color: e.target.value };
                    setThemeDraft(next);
                    applyWorkspaceThemeToRoot(next);
                  }}
                />
                <input
                  className="field-input"
                  value={themeDraft.sidebar_active_color ?? ""}
                  placeholder="#1164a3"
                  aria-label="Sidebar active hex"
                  onChange={(e) => {
                    const next = { ...themeDraft, sidebar_active_color: e.target.value || null };
                    setThemeDraft(next);
                    applyWorkspaceThemeToRoot(next);
                  }}
                />
              </div>
            </label>
          </div>

          <label className="field-label">
            Workspace logo URL (optional)
            <input
              className="field-input"
              value={themeDraft.logo_url ?? ""}
              placeholder="https://example.com/logo.png"
              onChange={(e) =>
                setThemeDraft({ ...themeDraft, logo_url: e.target.value || null })
              }
            />
          </label>

          {themeMsg && <div className="theme-success-banner">{themeMsg}</div>}
          {themeError && (
            <div className="pane-error" role="alert">
              {themeError}
            </div>
          )}

          <div className="modal-actions">
            <button
              type="button"
              className="btn-secondary"
              disabled={savingTheme}
              onClick={() => void handleResetTheme()}
            >
              Reset Default
            </button>
            <button type="submit" className="btn-primary" disabled={savingTheme}>
              {savingTheme ? "Saving..." : "Save Theme"}
            </button>
          </div>
        </form>
      )}

      {tab === "integrations" && (
        <div className="integrations-admin-body">
          {integrationErr && (
            <div className="pane-error" role="alert">
              {integrationErr}
            </div>
          )}

          <section className="chart-card">
            <div className="chart-header">
              <h3>Incoming HMAC Webhooks</h3>
              <span className="chart-legend">Verify requests with X-Connect-Signature: sha256=...</span>
            </div>
            <form
              className="integrations-inline-form"
              onSubmit={(e) => {
                e.preventDefault();
                if (!webhookName.trim() || !webhookChannelId) return;
                setIntegrationErr(null);
                void apiClient
                  .createWebhook(workspaceSlug, accessToken, {
                    name: webhookName.trim(),
                    channel_id: webhookChannelId,
                  })
                  .then((created) => {
                    setWebhookName("");
                    setCreatedSecretBanner(
                      `Secret for "${created.name}": ${created.signing_secret ?? ""} (POST ${created.ingest_path})`
                    );
                    void webhooksQuery.refetch();
                  })
                  .catch((err) =>
                    setIntegrationErr(err instanceof Error ? err.message : "Failed to create webhook")
                  );
              }}
            >
              <input
                className="field-input"
                placeholder="Webhook name (e.g. GitHub CI)"
                value={webhookName}
                onChange={(e) => setWebhookName(e.target.value)}
              />
              <select
                className="field-input"
                value={webhookChannelId}
                onChange={(e) => setWebhookChannelId(e.target.value)}
                aria-label="Target channel"
              >
                {channels.map((ch) => (
                  <option key={ch.id} value={ch.id}>
                    #{ch.slug}
                  </option>
                ))}
              </select>
              <button type="submit" className="btn-primary" disabled={!webhookName.trim()}>
                Create Webhook
              </button>
            </form>

            {createdSecretBanner && (
              <div className="theme-success-banner secret-banner">{createdSecretBanner}</div>
            )}

            <div className="integrations-list">
              {(webhooksQuery.data ?? []).map((wh) => (
                <div key={wh.id} className="integration-row">
                  <div>
                    <strong>{wh.name}</strong>{" "}
                    <span className="integration-meta">
                      · #{channels.find((c) => c.id === wh.channel_id)?.slug ?? wh.channel_id} ·{" "}
                      <code>{wh.secret_preview}</code> · <code>{wh.ingest_path}</code>
                    </span>
                  </div>
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={() =>
                      void apiClient
                        .deleteWebhook(workspaceSlug, accessToken, wh.id)
                        .then(() => webhooksQuery.refetch())
                    }
                  >
                    Delete
                  </button>
                </div>
              ))}
              {!webhooksQuery.isLoading && (webhooksQuery.data ?? []).length === 0 && (
                <div className="palette-empty">No incoming webhooks configured yet.</div>
              )}
            </div>
          </section>

          <section className="chart-card">
            <div className="chart-header">
              <h3>Workspace Scoped API Keys</h3>
              <span className="chart-legend">SHA-256 hashed · Redis token-bucket rate limit</span>
            </div>
            <form
              className="integrations-inline-form"
              onSubmit={(e) => {
                e.preventDefault();
                if (!apiKeyName.trim()) return;
                setIntegrationErr(null);
                void apiClient
                  .createApiKey(workspaceSlug, accessToken, {
                    name: apiKeyName.trim(),
                    rate_limit_capacity: apiKeyCapacity,
                  })
                  .then((created) => {
                    setApiKeyName("");
                    setCreatedApiKeyBanner(
                      `Copy API Key now (shown once): ${created.raw_key ?? ""}`
                    );
                    void apiKeysQuery.refetch();
                  })
                  .catch((err) =>
                    setIntegrationErr(err instanceof Error ? err.message : "Failed to create API key")
                  );
              }}
            >
              <input
                className="field-input"
                placeholder="Bot / API key name"
                value={apiKeyName}
                onChange={(e) => setApiKeyName(e.target.value)}
              />
              <input
                type="number"
                min={1}
                max={500}
                className="field-input"
                value={apiKeyCapacity}
                onChange={(e) => setApiKeyCapacity(Number(e.target.value) || 30)}
                aria-label="Rate limit burst capacity"
                title="Token bucket burst capacity"
              />
              <button type="submit" className="btn-primary" disabled={!apiKeyName.trim()}>
                Create Key
              </button>
            </form>

            {createdApiKeyBanner && (
              <div className="theme-success-banner secret-banner">{createdApiKeyBanner}</div>
            )}

            <div className="integrations-list">
              {(apiKeysQuery.data ?? []).map((key) => (
                <div key={key.id} className="integration-row">
                  <div>
                    <strong>{key.name}</strong>{" "}
                    <span className="integration-meta">
                      · <code>{key.key_prefix}…</code> · burst {key.rate_limit_capacity} req ·{" "}
                      {key.revoked ? "REVOKED" : "Active"}
                    </span>
                  </div>
                  {!key.revoked && (
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() =>
                        void apiClient
                          .revokeApiKey(workspaceSlug, accessToken, key.id)
                          .then(() => apiKeysQuery.refetch())
                      }
                    >
                      Revoke
                    </button>
                  )}
                </div>
              ))}
              {!apiKeysQuery.isLoading && (apiKeysQuery.data ?? []).length === 0 && (
                <div className="palette-empty">No API keys created yet.</div>
              )}
            </div>
          </section>
        </div>
      )}
    </Modal>
  );
}
