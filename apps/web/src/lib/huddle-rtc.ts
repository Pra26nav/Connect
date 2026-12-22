import { useCallback, useEffect, useRef } from "react";
import type { HuddleIceCandidateDTO, HuddleParticipantDTO, HuddleSDPInitDTO } from "@connect/shared-types";
import { apiClient } from "./api";
import { useAppStore } from "../stores/appStore";
import type { HuddleSignalFrame, RealtimeSocketClient } from "./ws-client";

const SPEAKING_RMS_THRESHOLD = 0.024;
const SPEAKING_POLL_MS = 140;

interface PeerEntry {
  pc: RTCPeerConnection;
  pendingIce: HuddleIceCandidateDTO[];
  audioEl: HTMLAudioElement | null;
  stopMonitor: (() => void) | null;
}

function measureStreamLevel(
  audioCtx: AudioContext,
  stream: MediaStream,
  onSpeakingChange: (speaking: boolean) => void
): () => void {
  const source = audioCtx.createMediaStreamSource(stream);
  const analyser = audioCtx.createAnalyser();
  analyser.fftSize = 256;
  source.connect(analyser);

  const data = new Uint8Array(analyser.fftSize);
  let lastSpeaking = false;
  let active = true;

  const timer = window.setInterval(() => {
    if (!active) return;
    analyser.getByteTimeDomainData(data);
    let sumSq = 0;
    for (let i = 0; i < data.length; i += 1) {
      const normalized = (data[i] - 128) / 128;
      sumSq += normalized * normalized;
    }
    const rms = Math.sqrt(sumSq / data.length);
    const speaking = rms >= SPEAKING_RMS_THRESHOLD;
    if (speaking !== lastSpeaking) {
      lastSpeaking = speaking;
      onSpeakingChange(speaking);
    }
  }, SPEAKING_POLL_MS);

  return () => {
    active = false;
    window.clearInterval(timer);
    try {
      source.disconnect();
      analyser.disconnect();
    } catch {
      // ignore disconnect errors during teardown
    }
  };
}

export function useHuddleController(options: {
  socketClient: RealtimeSocketClient | null;
  workspaceSlug: string | null;
  accessToken: string | null;
  currentUserId: string | null;
}) {
  const { socketClient, workspaceSlug, accessToken, currentUserId } = options;

  const activeHuddleChannelId = useAppStore((s) => s.activeHuddleChannelId);
  const huddleByChannel = useAppStore((s) => s.huddleByChannel);
  const huddleMuted = useAppStore((s) => s.huddleMuted);
  const huddleIceServers = useAppStore((s) => s.huddleIceServers);
  const huddleListenOnly = useAppStore((s) => s.huddleListenOnly);

  const setActiveHuddleChannelId = useAppStore((s) => s.setActiveHuddleChannelId);
  const setHuddleMuted = useAppStore((s) => s.setHuddleMuted);
  const setHuddleListenOnly = useAppStore((s) => s.setHuddleListenOnly);
  const setHuddleSpeaking = useAppStore((s) => s.setHuddleSpeaking);
  const setHuddleError = useAppStore((s) => s.setHuddleError);
  const resetHuddleState = useAppStore((s) => s.resetHuddleState);
  const announce = useAppStore((s) => s.announce);
  const announceAlert = useAppStore((s) => s.announceAlert);

  const localStreamRef = useRef<MediaStream | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const localMonitorStopRef = useRef<(() => void) | null>(null);
  const peersRef = useRef<Map<string, PeerEntry>>(new Map());
  const audioHostRef = useRef<HTMLDivElement | null>(null);

  const getAudioHost = (): HTMLDivElement | null => {
    if (typeof document === "undefined") return null;
    if (!audioHostRef.current) {
      const host = document.createElement("div");
      host.className = "sr-only";
      host.setAttribute("data-huddle-audio-host", "true");
      document.body.appendChild(host);
      audioHostRef.current = host;
    }
    return audioHostRef.current;
  };

  const getAudioContext = (): AudioContext | null => {
    if (typeof window === "undefined") return null;
    const Ctor =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return null;
    if (!audioCtxRef.current || audioCtxRef.current.state === "closed") {
      audioCtxRef.current = new Ctor();
    }
    if (audioCtxRef.current.state === "suspended") {
      void audioCtxRef.current.resume().catch(() => {});
    }
    return audioCtxRef.current;
  };

  const cleanupPeer = useCallback(
    (peerUserId: string) => {
      const entry = peersRef.current.get(peerUserId);
      if (!entry) return;
      entry.stopMonitor?.();
      if (entry.audioEl) {
        entry.audioEl.srcObject = null;
        entry.audioEl.remove();
      }
      entry.pc.onicecandidate = null;
      entry.pc.ontrack = null;
      entry.pc.onconnectionstatechange = null;
      entry.pc.close();
      peersRef.current.delete(peerUserId);
      setHuddleSpeaking(peerUserId, false);
    },
    [setHuddleSpeaking]
  );

  const cleanupAllMedia = useCallback(() => {
    for (const peerId of Array.from(peersRef.current.keys())) {
      cleanupPeer(peerId);
    }
    localMonitorStopRef.current?.();
    localMonitorStopRef.current = null;
    if (localStreamRef.current) {
      for (const track of localStreamRef.current.getTracks()) {
        track.stop();
      }
      localStreamRef.current = null;
    }
    if (currentUserId) {
      setHuddleSpeaking(currentUserId, false);
    }
  }, [cleanupPeer, currentUserId, setHuddleSpeaking]);

  const startLocalMonitor = useCallback(
    (stream: MediaStream, targetChannelId: string) => {
      localMonitorStopRef.current?.();
      localMonitorStopRef.current = null;
      if (!currentUserId) return;
      const ctx = getAudioContext();
      if (!ctx) return;

      localMonitorStopRef.current = measureStreamLevel(ctx, stream, (rawSpeaking) => {
        const state = useAppStore.getState();
        const isMuted = state.huddleMuted;
        const speaking = isMuted ? false : rawSpeaking;
        setHuddleSpeaking(currentUserId, speaking);
        if (state.activeHuddleChannelId === targetChannelId) {
          socketClient?.sendFrame({
            type: "huddle.state",
            channel_id: targetChannelId,
            speaking,
          });
        }
      });
    },
    [currentUserId, setHuddleSpeaking, socketClient]
  );

  const acquireMicrophone = useCallback(async (): Promise<MediaStream | null> => {
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      return null;
    }
    try {
      return await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: false,
      });
    } catch {
      return null;
    }
  }, []);

  const leaveHuddle = useCallback(
    (channelOverride?: string | null) => {
      const targetChannel = channelOverride ?? useAppStore.getState().activeHuddleChannelId;
      if (targetChannel) {
        socketClient?.sendFrame({ type: "huddle.leave", channel_id: targetChannel });
      }
      cleanupAllMedia();
      resetHuddleState();
      if (targetChannel) {
        announce("Left audio huddle");
      }
    },
    [announce, cleanupAllMedia, resetHuddleState, socketClient]
  );

  const joinHuddle = useCallback(
    async (channelId: string) => {
      if (!socketClient || !workspaceSlug || !accessToken || !currentUserId) return;

      const prevChannel = useAppStore.getState().activeHuddleChannelId;
      if (prevChannel && prevChannel !== channelId) {
        leaveHuddle(prevChannel);
      }

      setHuddleError(null);

      // Ensure ICE servers are fetched if not yet cached
      if (useAppStore.getState().huddleIceServers.length === 0) {
        void apiClient
          .getHuddleConfig(workspaceSlug, accessToken)
          .then((cfg) => {
            useAppStore.setState({
              huddleIceServers: cfg.ice_servers,
              huddleMaxParticipants: cfg.max_participants,
            });
          })
          .catch(() => {});
      }

      const stream = await acquireMicrophone();
      localStreamRef.current = stream;

      const listenOnly = stream === null;
      setHuddleListenOnly(listenOnly);
      setHuddleMuted(listenOnly);
      setActiveHuddleChannelId(channelId);

      if (stream) {
        startLocalMonitor(stream, channelId);
      } else {
        announceAlert("Microphone unavailable; joined huddle muted (listen-only)");
      }

      const sent = socketClient.sendFrame({
        type: "huddle.join",
        channel_id: channelId,
        muted: listenOnly,
      });
      if (!sent) {
        setHuddleError("WebSocket is offline; unable to join huddle");
        cleanupAllMedia();
        setActiveHuddleChannelId(null);
      } else {
        announce("Joined audio huddle");
      }
    },
    [
      accessToken,
      acquireMicrophone,
      announce,
      announceAlert,
      cleanupAllMedia,
      currentUserId,
      leaveHuddle,
      setActiveHuddleChannelId,
      setHuddleError,
      setHuddleListenOnly,
      setHuddleMuted,
      socketClient,
      startLocalMonitor,
      workspaceSlug,
    ]
  );

  const toggleMute = useCallback(async () => {
    if (!activeHuddleChannelId || !socketClient) return;

    if (huddleMuted && !localStreamRef.current) {
      const stream = await acquireMicrophone();
      if (!stream) {
        setHuddleListenOnly(true);
        setHuddleMuted(true);
        announceAlert("Microphone permission required to unmute");
        return;
      }
      localStreamRef.current = stream;
      setHuddleListenOnly(false);
      startLocalMonitor(stream, activeHuddleChannelId);
      for (const entry of peersRef.current.values()) {
        for (const track of stream.getAudioTracks()) {
          entry.pc.addTrack(track, stream);
        }
      }
    }

    const nextMuted = !huddleMuted;
    if (localStreamRef.current) {
      for (const track of localStreamRef.current.getAudioTracks()) {
        track.enabled = !nextMuted;
      }
    }
    setHuddleMuted(nextMuted);
    if (nextMuted && currentUserId) {
      setHuddleSpeaking(currentUserId, false);
    }
    socketClient.sendFrame({
      type: "huddle.state",
      channel_id: activeHuddleChannelId,
      muted: nextMuted,
      ...(nextMuted ? { speaking: false } : {}),
    });
  }, [
    acquireMicrophone,
    activeHuddleChannelId,
    announceAlert,
    currentUserId,
    huddleMuted,
    setHuddleListenOnly,
    setHuddleMuted,
    setHuddleSpeaking,
    socketClient,
    startLocalMonitor,
  ]);

  const ensurePeerConnection = useCallback(
    (peerUserId: string, channelId: string): PeerEntry | null => {
      const existing = peersRef.current.get(peerUserId);
      if (existing) return existing;
      if (typeof RTCPeerConnection === "undefined") return null;

      const pc = new RTCPeerConnection({
        iceServers:
          huddleIceServers.length > 0
            ? (huddleIceServers as RTCIceServer[])
            : [{ urls: "stun:stun.l.google.com:19302" }],
      });
      const entry: PeerEntry = { pc, pendingIce: [], audioEl: null, stopMonitor: null };
      peersRef.current.set(peerUserId, entry);

      if (localStreamRef.current) {
        for (const track of localStreamRef.current.getAudioTracks()) {
          pc.addTrack(track, localStreamRef.current);
        }
      }

      pc.onicecandidate = (event) => {
        if (!event.candidate) return;
        const cand = event.candidate.toJSON();
        socketClient?.sendFrame({
          type: "huddle.ice",
          channel_id: channelId,
          target_user_id: peerUserId,
          candidate: {
            candidate: cand.candidate ?? event.candidate.candidate,
            sdpMid: cand.sdpMid ?? null,
            sdpMLineIndex: cand.sdpMLineIndex ?? null,
            usernameFragment: cand.usernameFragment ?? null,
          },
        });
      };

      pc.ontrack = (event) => {
        const remoteStream = event.streams[0] ?? new MediaStream([event.track]);
        const host = getAudioHost();
        if (host && !entry.audioEl) {
          const audio = document.createElement("audio");
          audio.autoplay = true;
          audio.setAttribute("playsinline", "true");
          audio.srcObject = remoteStream;
          host.appendChild(audio);
          entry.audioEl = audio;
          void audio.play().catch(() => {});
        }
        const ctx = getAudioContext();
        if (ctx) {
          entry.stopMonitor?.();
          entry.stopMonitor = measureStreamLevel(ctx, remoteStream, (speaking) => {
            setHuddleSpeaking(peerUserId, speaking);
          });
        }
      };

      return entry;
    },
    [huddleIceServers, setHuddleSpeaking, socketClient]
  );

  // Reconcile WebRTC mesh for participants in activeHuddleChannelId
  useEffect(() => {
    if (!activeHuddleChannelId || !currentUserId || !socketClient) {
      cleanupAllMedia();
      return;
    }

    const participants: HuddleParticipantDTO[] = huddleByChannel[activeHuddleChannelId] ?? [];
    const activePeerIds = new Set(
      participants.map((p) => p.user_id).filter((uid) => uid !== currentUserId)
    );

    // Close peers that left
    for (const peerId of Array.from(peersRef.current.keys())) {
      if (!activePeerIds.has(peerId)) {
        cleanupPeer(peerId);
      }
    }

    // Create connections for new peers (lexicographically smaller user_id initiates offer)
    for (const peerId of activePeerIds) {
      const existed = peersRef.current.has(peerId);
      const entry = ensurePeerConnection(peerId, activeHuddleChannelId);
      if (entry && !existed && currentUserId < peerId) {
        void entry.pc
          .createOffer({ offerToReceiveAudio: true })
          .then(async (offer) => {
            await entry.pc.setLocalDescription(offer);
            socketClient.sendFrame({
              type: "huddle.offer",
              channel_id: activeHuddleChannelId,
              target_user_id: peerId,
              sdp: {
                type: offer.type,
                sdp: offer.sdp,
              },
            });
          })
          .catch(() => {});
      }
    }
  }, [
    activeHuddleChannelId,
    cleanupAllMedia,
    cleanupPeer,
    currentUserId,
    ensurePeerConnection,
    huddleByChannel,
    socketClient,
  ]);

  // Listen for incoming WebRTC SDP / ICE frames
  useEffect(() => {
    if (!socketClient) return;
    return socketClient.onHuddleSignal((frame: HuddleSignalFrame) => {
      const activeCh = useAppStore.getState().activeHuddleChannelId;
      if (!activeCh || frame.channel_id !== activeCh) return;

      const entry = ensurePeerConnection(frame.from_user_id, frame.channel_id);
      if (!entry) return;

      if (frame.type === "huddle.offer") {
        void entry.pc
          .setRemoteDescription(frame.sdp as RTCSessionDescriptionInit)
          .then(async () => {
            for (const cand of entry.pendingIce.splice(0)) {
              await entry.pc.addIceCandidate(cand as RTCIceCandidateInit).catch(() => {});
            }
            const answer = await entry.pc.createAnswer();
            await entry.pc.setLocalDescription(answer);
            socketClient.sendFrame({
              type: "huddle.answer",
              channel_id: frame.channel_id,
              target_user_id: frame.from_user_id,
              sdp: {
                type: answer.type,
                sdp: answer.sdp,
              } satisfies HuddleSDPInitDTO,
            });
          })
          .catch(() => {});
      } else if (frame.type === "huddle.answer") {
        void entry.pc
          .setRemoteDescription(frame.sdp as RTCSessionDescriptionInit)
          .then(async () => {
            for (const cand of entry.pendingIce.splice(0)) {
              await entry.pc.addIceCandidate(cand as RTCIceCandidateInit).catch(() => {});
            }
          })
          .catch(() => {});
      } else if (frame.type === "huddle.ice") {
        if (!entry.pc.remoteDescription) {
          entry.pendingIce.push(frame.candidate);
        } else {
          void entry.pc.addIceCandidate(frame.candidate as RTCIceCandidateInit).catch(() => {});
        }
      }
    });
  }, [ensurePeerConnection, socketClient]);

  // Clean up on unmount
  useEffect(() => {
    return () => {
      cleanupAllMedia();
      if (audioHostRef.current) {
        audioHostRef.current.remove();
        audioHostRef.current = null;
      }
      if (audioCtxRef.current && audioCtxRef.current.state !== "closed") {
        void audioCtxRef.current.close().catch(() => {});
      }
    };
  }, [cleanupAllMedia]);

  return {
    activeHuddleChannelId,
    huddleMuted,
    huddleListenOnly,
    joinHuddle,
    leaveHuddle,
    toggleMute,
  };
}
