import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import { VitePWA } from "vite-plugin-pwa";

export default defineConfig(({ mode }) => {
  const rootEnv = loadEnv(mode, "../../", "");
  const localEnv = loadEnv(mode, ".", "");
  const apiPort =
    process.env.VITE_API_PORT || localEnv.VITE_API_PORT || rootEnv.VITE_API_PORT || "8001";
  const httpTarget =
    process.env.VITE_PROXY_TARGET ||
    localEnv.VITE_PROXY_TARGET ||
    rootEnv.VITE_PROXY_TARGET ||
    `http://127.0.0.1:${apiPort}`;
  const wsTarget =
    process.env.VITE_PROXY_WS_TARGET ||
    localEnv.VITE_PROXY_WS_TARGET ||
    rootEnv.VITE_PROXY_WS_TARGET ||
    `ws://127.0.0.1:${apiPort}`;

  return {
  plugins: [
    react(),
    VitePWA({
      registerType: "autoUpdate",
      injectRegister: null,
      manifest: {
        name: "Connect — Multi-Tenant Workspace",
        short_name: "Connect",
        description: "Real-time multi-tenant workspace chat with offline-first outbox sync",
        theme_color: "#4f46e5",
        background_color: "#ffffff",
        display: "standalone",
        start_url: "/",
        icons: [
          {
            src: "/icon.svg",
            sizes: "any",
            type: "image/svg+xml",
            purpose: "any maskable",
          },
        ],
      },
      workbox: {
        globPatterns: ["**/*.{js,css,html,svg,png,ico,woff2}"],
        navigateFallback: "/index.html",
        runtimeCaching: [
          {
            urlPattern: ({ url, request }) =>
              request.method === "GET" &&
              (url.pathname.startsWith("/api/workspaces") ||
                url.pathname.startsWith("/api/channels") ||
                url.pathname.startsWith("/api/members") ||
                url.pathname.startsWith("/api/v1/workspaces") ||
                url.pathname.startsWith("/api/v1/channels") ||
                url.pathname.startsWith("/api/v1/members") ||
                url.pathname.startsWith("/api/workspace/theme")),
            handler: "NetworkFirst",
            options: {
              cacheName: "connect-api-reads",
              networkTimeoutSeconds: 4,
              expiration: {
                maxEntries: 150,
                maxAgeSeconds: 24 * 60 * 60,
              },
              cacheableResponse: {
                statuses: [0, 200],
              },
            },
          },
        ],
      },
    }),
  ],
  server: {
    host: "0.0.0.0",
    port: 5173,
    watch: {
      usePolling: true,
    },
    proxy: {
      "/api": {
        target: httpTarget,
        changeOrigin: false,
      },
      "/ws": {
        target: wsTarget,
        ws: true,
        changeOrigin: false,
      },
      "/health": {
        target: httpTarget,
        changeOrigin: false,
      },
    },
  },
  };
});
