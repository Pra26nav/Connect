import { useEffect, useRef } from "react";
import type { ClientWSFrame, ServerWSFrame } from "@connect/shared-types";

const WS_BASE = import.meta.env.VITE_WS_URL ?? "ws://localhost:8000";

export function useWorkspaceSocket(
  workspaceId: string | null,
  onFrame: (frame: ServerWSFrame) => void
) {
  const socketRef = useRef<WebSocket | null>(null);
  const onFrameRef = useRef(onFrame);
  onFrameRef.current = onFrame;

  useEffect(() => {
    if (!workspaceId) return;

    const ws = new WebSocket(`${WS_BASE}/ws/${workspaceId}`);
    socketRef.current = ws;

    ws.onmessage = (event) => {
      try {
        const frame = JSON.parse(event.data) as ServerWSFrame;
        onFrameRef.current(frame);
      } catch {
        // Ignore malformed frames
      }
    };

    const pingInterval = window.setInterval(() => {
      if (ws.readyState === WebSocket.OPEN) {
        const ping: ClientWSFrame = {
          type: "ws.ping",
          timestamp: new Date().toISOString(),
        };
        ws.send(JSON.stringify(ping));
      }
    }, 30000);

    return () => {
      window.clearInterval(pingInterval);
      ws.close();
      socketRef.current = null;
    };
  }, [workspaceId]);

  return {
    sendFrame: (frame: ClientWSFrame) => {
      if (socketRef.current?.readyState === WebSocket.OPEN) {
        socketRef.current.send(JSON.stringify(frame));
      }
    },
  };
}
