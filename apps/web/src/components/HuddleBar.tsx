import type { HuddleParticipantDTO, WorkspaceMemberDTO } from "@connect/shared-types";

interface HuddleBarProps {
  channelName: string;
  participants: HuddleParticipantDTO[];
  maxParticipants: number;
  isJoined: boolean;
  muted: boolean;
  listenOnly: boolean;
  currentUserId: string;
  membersByUserId: Map<string, WorkspaceMemberDTO>;
  speakingByUser: Record<string, boolean>;
  error: string | null;
  onJoin: () => void;
  onLeave: () => void;
  onToggleMute: () => void;
  onDismissError: () => void;
}

function getInitials(name: string): string {
  const parts = name.trim().split(/\s+/);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return name.slice(0, 2).toUpperCase();
}

export function HuddleBar({
  channelName,
  participants,
  maxParticipants,
  isJoined,
  muted,
  listenOnly,
  currentUserId,
  membersByUserId,
  speakingByUser,
  error,
  onJoin,
  onLeave,
  onToggleMute,
  onDismissError,
}: HuddleBarProps) {
  if (!isJoined && participants.length === 0 && !error) {
    return null;
  }

  return (
    <div className="huddle-stack">
      {error && (
        <div className="huddle-error-banner" role="alert">
          <span>{error}</span>
          <button
            type="button"
            className="link-button"
            onClick={onDismissError}
            aria-label="Dismiss huddle error"
          >
            ✕
          </button>
        </div>
      )}

      {!isJoined && participants.length > 0 && (
        <section
          className="huddle-banner"
          role="region"
          aria-label={`Active audio huddle in #${channelName}`}
        >
          <div className="huddle-banner-info">
            <span className="huddle-live-dot" aria-hidden="true" />
            <span className="huddle-title">
              Audio huddle in #{channelName}
            </span>
            <span
              className="huddle-capacity-badge"
              aria-label={`${participants.length} of ${maxParticipants} participants`}
            >
              {participants.length}/{maxParticipants}
            </span>
          </div>
          <button
            type="button"
            className="btn-primary"
            disabled={participants.length >= maxParticipants}
            onClick={onJoin}
            aria-label={
              participants.length >= maxParticipants
                ? `Audio huddle in #${channelName} is full`
                : `Join audio huddle in #${channelName}`
            }
          >
            {participants.length >= maxParticipants ? "Huddle full" : "Join huddle"}
          </button>
        </section>
      )}

      {isJoined && (
        <section
          className="huddle-bar"
          role="region"
          aria-label={`Audio huddle in #${channelName}`}
        >
          <div className="huddle-bar-header">
            <div className="huddle-bar-meta">
              <span className="huddle-live-dot" aria-hidden="true" />
              <span className="huddle-title">#{channelName} Huddle</span>
              <span
                className="huddle-capacity-badge"
                aria-label={`${participants.length} of ${maxParticipants} participants`}
              >
                {participants.length}/{maxParticipants}
              </span>
              {listenOnly && (
                <span className="huddle-mode-badge" aria-label="Listen-only mode">
                  Listen-only
                </span>
              )}
            </div>

            <div className="huddle-controls" role="group" aria-label="Huddle audio controls">
              <button
                type="button"
                className={`btn-secondary huddle-mute-btn ${muted ? "is-muted" : "is-unmuted"}`}
                aria-pressed={muted}
                aria-label={muted ? "Unmute microphone" : "Mute microphone"}
                onClick={onToggleMute}
              >
                {muted ? "🔇 Unmute" : "🎙️ Mute"}
              </button>
              <button
                type="button"
                className="btn-danger huddle-leave-btn"
                aria-label="Leave audio huddle"
                onClick={onLeave}
              >
                Leave
              </button>
            </div>
          </div>

          <ul className="huddle-tiles" role="list" aria-label="Huddle participants">
            {participants.map((p) => {
              const member = membersByUserId.get(p.user_id);
              const displayName =
                member?.user?.display_name ?? member?.user?.username ?? p.user_id;
              const isSelf = p.user_id === currentUserId;
              const effectiveMuted = isSelf ? muted : p.muted;
              const isSpeaking =
                !effectiveMuted && Boolean(speakingByUser[p.user_id] ?? p.speaking);
              const stateText = effectiveMuted
                ? "Muted"
                : isSpeaking
                  ? "Speaking"
                  : "Connected";

              return (
                <li
                  key={p.user_id}
                  className={`huddle-tile ${isSpeaking ? "is-speaking" : ""} ${
                    effectiveMuted ? "is-muted" : ""
                  }`}
                  data-speaking={isSpeaking ? "true" : "false"}
                  aria-label={`${displayName}${isSelf ? " (You)" : ""}, ${stateText}`}
                >
                  <div className="huddle-tile-avatar" aria-hidden="true">
                    {getInitials(displayName)}
                  </div>
                  <div className="huddle-tile-info">
                    <span className="huddle-tile-name">
                      {displayName}
                      {isSelf ? " (You)" : ""}
                    </span>
                    <span className="huddle-tile-status">
                      {isSpeaking && (
                        <span className="huddle-speaker-indicator" aria-hidden="true">
                          <span className="huddle-bar-eq" />
                          <span className="huddle-bar-eq" />
                          <span className="huddle-bar-eq" />
                        </span>
                      )}
                      <span>{stateText}</span>
                    </span>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      )}
    </div>
  );
}
