import { create } from "zustand";
import type {
  HuddleIceServerDTO,
  HuddleParticipantDTO,
  PresenceStatus,
  UserDTO,
  WorkspaceMemberDTO,
} from "@connect/shared-types";

export type ThemeMode = "system" | "light" | "dark";
export type WSStatus = "connecting" | "connected" | "reconnecting" | "disconnected";
export type MobileTab = "channels" | "messages" | "thread";

const THEME_STORAGE_KEY = "connect.theme";
const SLUG_STORAGE_KEY = "connect.workspaceSlug";

function readInitialTheme(): ThemeMode {
  if (typeof window === "undefined") return "system";
  const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
  return saved === "light" || saved === "dark" || saved === "system" ? saved : "system";
}

function readInitialSlug(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(SLUG_STORAGE_KEY);
}

interface AppState {
  accessToken: string | null;
  workspaceSlug: string | null;
  activeWorkspaceId: string | null;
  activeChannelId: string | null;
  activeThreadRootId: string | null;
  currentUser: UserDTO | null;
  currentMembership: WorkspaceMemberDTO | null;

  isSidebarOpen: boolean;
  isMobileDrawerOpen: boolean;
  mobileTab: MobileTab;
  wsStatus: WSStatus;
  typingByChannel: Record<string, string[]>;
  presenceByUser: Record<string, PresenceStatus>;
  editingMessageId: string | null;
  liveAnnouncement: string;
  alertAnnouncement: string;
  theme: ThemeMode;

  huddleByChannel: Record<string, HuddleParticipantDTO[]>;
  activeHuddleChannelId: string | null;
  huddleMuted: boolean;
  huddleListenOnly: boolean;
  huddleSpeakingByUser: Record<string, boolean>;
  huddleIceServers: HuddleIceServerDTO[];
  huddleMaxParticipants: number;
  huddleError: string | null;

  setSession: (session: {
    accessToken: string;
    workspaceSlug: string;
    workspaceId: string;
    user: UserDTO;
    membership: WorkspaceMemberDTO;
  }) => void;
  clearSession: () => void;
  setWorkspaceSlug: (slug: string | null) => void;
  setActiveWorkspaceId: (id: string | null) => void;
  setActiveChannelId: (id: string | null) => void;
  setActiveThreadRootId: (id: string | null) => void;
  toggleSidebar: () => void;
  setMobileDrawerOpen: (open: boolean) => void;
  setMobileTab: (tab: MobileTab) => void;
  setWsStatus: (status: WSStatus) => void;
  setTypingUser: (channelId: string, userId: string, typing: boolean) => void;
  setPresence: (userId: string, status: PresenceStatus) => void;
  setPresenceBulk: (statuses: Record<string, PresenceStatus>) => void;
  setEditingMessageId: (id: string | null) => void;
  announce: (message: string) => void;
  announceAlert: (message: string) => void;
  setTheme: (theme: ThemeMode) => void;
  setHuddleState: (
    channelId: string,
    participants: HuddleParticipantDTO[],
    maxParticipants?: number,
    iceServers?: HuddleIceServerDTO[]
  ) => void;
  setActiveHuddleChannelId: (channelId: string | null) => void;
  setHuddleMuted: (muted: boolean) => void;
  setHuddleListenOnly: (listenOnly: boolean) => void;
  setHuddleSpeaking: (userId: string, speaking: boolean) => void;
  setHuddleError: (error: string | null) => void;
  resetHuddleState: () => void;
}

export const useAppStore = create<AppState>((set) => ({
  accessToken: null,
  workspaceSlug: readInitialSlug(),
  activeWorkspaceId: null,
  activeChannelId: null,
  activeThreadRootId: null,
  currentUser: null,
  currentMembership: null,

  isSidebarOpen: true,
  isMobileDrawerOpen: false,
  mobileTab: "messages",
  wsStatus: "disconnected",
  typingByChannel: {},
  presenceByUser: {},
  editingMessageId: null,
  liveAnnouncement: "",
  alertAnnouncement: "",
  theme: readInitialTheme(),

  huddleByChannel: {},
  activeHuddleChannelId: null,
  huddleMuted: false,
  huddleListenOnly: false,
  huddleSpeakingByUser: {},
  huddleIceServers: [],
  huddleMaxParticipants: 4,
  huddleError: null,

  setSession: ({ accessToken, workspaceSlug, workspaceId, user, membership }) => {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(SLUG_STORAGE_KEY, workspaceSlug);
    }
    set({
      accessToken,
      workspaceSlug,
      activeWorkspaceId: workspaceId,
      currentUser: user,
      currentMembership: membership,
      activeChannelId: null,
      activeThreadRootId: null,
      huddleByChannel: {},
      activeHuddleChannelId: null,
      huddleMuted: false,
      huddleListenOnly: false,
      huddleSpeakingByUser: {},
      huddleIceServers: [],
      huddleError: null,
    });
  },

  clearSession: () =>
    set({
      accessToken: null,
      currentUser: null,
      currentMembership: null,
      activeChannelId: null,
      activeThreadRootId: null,
      wsStatus: "disconnected",
      typingByChannel: {},
      presenceByUser: {},
      editingMessageId: null,
      huddleByChannel: {},
      activeHuddleChannelId: null,
      huddleMuted: false,
      huddleListenOnly: false,
      huddleSpeakingByUser: {},
      huddleIceServers: [],
      huddleError: null,
    }),

  setWorkspaceSlug: (workspaceSlug) => {
    if (typeof window !== "undefined") {
      if (workspaceSlug) {
        window.localStorage.setItem(SLUG_STORAGE_KEY, workspaceSlug);
      } else {
        window.localStorage.removeItem(SLUG_STORAGE_KEY);
      }
    }
    set({ workspaceSlug });
  },

  setActiveWorkspaceId: (activeWorkspaceId) =>
    set({ activeWorkspaceId, activeChannelId: null, activeThreadRootId: null }),

  setActiveChannelId: (activeChannelId) =>
    set({
      activeChannelId,
      activeThreadRootId: null,
      editingMessageId: null,
      isMobileDrawerOpen: false,
      mobileTab: "messages",
    }),

  setActiveThreadRootId: (activeThreadRootId) =>
    set((state) => ({
      activeThreadRootId,
      mobileTab: activeThreadRootId ? "thread" : state.mobileTab,
    })),

  toggleSidebar: () => set((state) => ({ isSidebarOpen: !state.isSidebarOpen })),
  setMobileDrawerOpen: (isMobileDrawerOpen) => set({ isMobileDrawerOpen }),
  setMobileTab: (mobileTab) => set({ mobileTab }),
  setWsStatus: (wsStatus) => set({ wsStatus }),

  setTypingUser: (channelId, userId, typing) =>
    set((state) => {
      const existing = state.typingByChannel[channelId] ?? [];
      const next = typing
        ? existing.includes(userId)
          ? existing
          : [...existing, userId]
        : existing.filter((id) => id !== userId);
      return {
        typingByChannel: {
          ...state.typingByChannel,
          [channelId]: next,
        },
      };
    }),

  setPresence: (userId, status) =>
    set((state) => ({
      presenceByUser: {
        ...state.presenceByUser,
        [userId]: status,
      },
    })),

  setPresenceBulk: (statuses) => set({ presenceByUser: statuses }),

  setEditingMessageId: (editingMessageId) => set({ editingMessageId }),

  announce: (liveAnnouncement) => set({ liveAnnouncement }),
  announceAlert: (alertAnnouncement) => set({ alertAnnouncement }),

  setTheme: (theme) => {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    }
    set({ theme });
  },

  setHuddleState: (channelId, participants, maxParticipants, iceServers) =>
    set((state) => ({
      huddleByChannel: {
        ...state.huddleByChannel,
        [channelId]: participants,
      },
      ...(maxParticipants !== undefined ? { huddleMaxParticipants: maxParticipants } : {}),
      ...(iceServers !== undefined ? { huddleIceServers: iceServers } : {}),
    })),

  setActiveHuddleChannelId: (activeHuddleChannelId) => set({ activeHuddleChannelId }),

  setHuddleMuted: (huddleMuted) => set({ huddleMuted }),

  setHuddleListenOnly: (huddleListenOnly) => set({ huddleListenOnly }),

  setHuddleSpeaking: (userId, speaking) =>
    set((state) => ({
      huddleSpeakingByUser: {
        ...state.huddleSpeakingByUser,
        [userId]: speaking,
      },
    })),

  setHuddleError: (huddleError) => set({ huddleError }),

  resetHuddleState: () =>
    set({
      activeHuddleChannelId: null,
      huddleMuted: false,
      huddleListenOnly: false,
      huddleSpeakingByUser: {},
      huddleError: null,
    }),
}));
