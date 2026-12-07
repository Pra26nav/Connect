import { create } from "zustand";

export type ThemeMode = "system" | "light" | "dark";

interface AppState {
  activeWorkspaceId: string | null;
  activeChannelId: string | null;
  activeUserId: string | null;
  theme: ThemeMode;
  setActiveWorkspaceId: (id: string | null) => void;
  setActiveChannelId: (id: string | null) => void;
  setActiveUserId: (id: string | null) => void;
  setTheme: (theme: ThemeMode) => void;
}

export const useAppStore = create<AppState>((set) => ({
  activeWorkspaceId: null,
  activeChannelId: null,
  activeUserId: null,
  theme: "system",
  setActiveWorkspaceId: (activeWorkspaceId) =>
    set({ activeWorkspaceId, activeChannelId: null }),
  setActiveChannelId: (activeChannelId) => set({ activeChannelId }),
  setActiveUserId: (activeUserId) => set({ activeUserId }),
  setTheme: (theme) => set({ theme }),
}));
