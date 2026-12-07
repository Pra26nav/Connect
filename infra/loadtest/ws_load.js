import http from "k6/http";
import ws from "k6/ws";
import { check, sleep } from "k6";
import { Counter, Rate, Trend } from "k6/metrics";

/**
 * k6 WebSocket Load Test — 5,000+ Concurrent Connections & p95 Fanout Latency
 *
 * Usage:
 *   k6 run infra/loadtest/ws_load.js
 *   k6 run -e API_URL=http://localhost:8000 -e WS_URL=ws://localhost:8000 -e TARGET_VUS=5000 infra/loadtest/ws_load.js
 */

const API_URL = __ENV.API_URL || "http://localhost:8000";
const WS_URL = __ENV.WS_URL || "ws://localhost:8000";
const WORKSPACE_SLUG = __ENV.WORKSPACE_SLUG || "acme";
const EMAIL = __ENV.EMAIL || "alice@connect.local";
const PASSWORD = __ENV.PASSWORD || "password123!";
const TARGET_VUS = Number(__ENV.TARGET_VUS || 5000);
const HOLD_SECONDS = Number(__ENV.HOLD_SECONDS || 30);

export const wsConnectSuccess = new Rate("ws_connect_success");
export const wsMessagesReceived = new Counter("ws_messages_received");
export const wsMessagesAcked = new Counter("ws_messages_acked");
export const wsFanoutLatencyMs = new Trend("ws_fanout_latency_ms", true);

export const options = {
  scenarios: {
    ws_fanout_5k: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: "20s", target: Math.round(TARGET_VUS * 0.25) },
        { duration: "25s", target: Math.round(TARGET_VUS * 0.6) },
        { duration: "30s", target: TARGET_VUS },
        { duration: `${HOLD_SECONDS}s`, target: TARGET_VUS },
        { duration: "15s", target: 0 },
      ],
      gracefulRampDown: "10s",
    },
  },
  thresholds: {
    ws_connect_success: ["rate>0.98"],
    ws_fanout_latency_ms: ["p(95)<250"],
  },
};

export function setup() {
  const loginRes = http.post(
    `${API_URL}/api/v1/auth/login`,
    JSON.stringify({ email: EMAIL, password: PASSWORD }),
    {
      headers: {
        "Content-Type": "application/json",
        "X-Workspace-Slug": WORKSPACE_SLUG,
      },
    }
  );

  check(loginRes, {
    "setup login succeeded": (r) => r.status === 200,
  });

  const token = loginRes.json("access_token");
  if (!token) {
    throw new Error(`Failed to authenticate loadtest user: ${loginRes.status} ${loginRes.body}`);
  }

  const chRes = http.get(`${API_URL}/api/v1/channels`, {
    headers: {
      "X-Workspace-Slug": WORKSPACE_SLUG,
      Authorization: `Bearer ${token}`,
    },
  });

  check(chRes, {
    "setup channels fetched": (r) => r.status === 200,
  });

  const channels = chRes.json();
  const targetChannel =
    channels.find((c) => c.slug === "general") || channels[0];
  if (!targetChannel) {
    throw new Error("No channels available in target workspace for load test");
  }

  return {
    token,
    channelId: targetChannel.id,
  };
}

export default function (data) {
  const socketUrl = `${WS_URL}/ws?token=${encodeURIComponent(data.token)}`;
  const isPublisher = __VU % 100 === 1;

  const res = ws.connect(socketUrl, {}, (socket) => {
    let subscribed = false;

    socket.on("open", () => {
      socket.send(
        JSON.stringify({
          type: "channel.subscribe",
          channel_id: data.channelId,
        })
      );
      subscribed = true;

      if (isPublisher) {
        socket.setInterval(() => {
          const sentAt = Date.now();
          socket.send(
            JSON.stringify({
              type: "message.send",
              channel_id: data.channelId,
              client_msg_id: `k6-${__VU}-${sentAt}`,
              text: `k6-bench|${__VU}|${sentAt}`,
            })
          );
        }, 2000);
      }

      socket.setInterval(() => {
        socket.send(
          JSON.stringify({
            type: "presence.heartbeat",
            status: "online",
          })
        );
      }, 20000);
    });

    socket.on("message", (raw) => {
      try {
        const frame = JSON.parse(raw);
        if (frame.type === "message.ack") {
          wsMessagesAcked.add(1);
          return;
        }
        if (frame.type === "message.created" && frame.message) {
          wsMessagesReceived.add(1);
          const text = String(frame.message.text || "");
          if (text.startsWith("k6-bench|")) {
            const parts = text.split("|");
            const sentAt = Number(parts[2]);
            if (Number.isFinite(sentAt) && sentAt > 0) {
              const latency = Math.max(0, Date.now() - sentAt);
              wsFanoutLatencyMs.add(latency);
            }
          }
        }
      } catch {
        // Ignore non-JSON frames
      }
    });

    socket.on("error", () => {
      wsConnectSuccess.add(false);
    });

    socket.setTimeout(() => {
      if (subscribed) {
        socket.send(
          JSON.stringify({
            type: "channel.unsubscribe",
            channel_id: data.channelId,
          })
        );
      }
      socket.close();
    }, (HOLD_SECONDS + 10) * 1000);
  });

  const ok = check(res, {
    "WebSocket handshake 101": (r) => r && r.status === 101,
  });
  wsConnectSuccess.add(ok);
  sleep(1);
}
