import { useEffect, useRef, useState } from "react";
import {
  fetchPresence,
  httpToWs,
  pairPhone,
  refreshToken,
  RelayCredentials,
  RelayJob,
  submitJob,
  uploadBlob,
} from "./relayClient";

interface ChatItem {
  id: string;
  kind: "user" | "assistant" | "meta";
  text: string;
}

interface ApprovalItem {
  request_id: string;
  tool_name: string;
  args: Record<string, unknown>;
  tier?: string;
  resolved?: boolean;
}

declare global {
  interface Window {
    pixelDesktop?: {
      platform: string;
      getGatewayUrl: () => Promise<string>;
      getLocalToken: () => Promise<string>;
      notifyApproval?: (req: ApprovalItem) => Promise<boolean>;
      onPttToggle?: (cb: () => void) => () => void;
      onApprovalDecision?: (cb: (d: { request_id: string; decision: string }) => void) => () => void;
    };
  }
}

const STORAGE_KEY = "pixel_relay_creds_v1";

function makeId(prefix: string): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Math.random().toString(36).slice(2, 10)}`;
}

export default function App() {
  const isDesktop = Boolean(window.pixelDesktop) || location.hostname === "127.0.0.1";
  const [mode, setMode] = useState<"desktop" | "phone">(isDesktop ? "desktop" : "phone");
  const [tab, setTab] = useState<"chat" | "jobs">("chat");
  const [status, setStatus] = useState("Connecting...");
  const [hostOnline, setHostOnline] = useState<boolean | null>(null);
  const [messages, setMessages] = useState<ChatItem[]>([]);
  const [jobs, setJobs] = useState<Record<string, RelayJob>>({});
  const [approvals, setApprovals] = useState<Record<string, ApprovalItem>>({});
  const [caption, setCaption] = useState("");
  const [input, setInput] = useState("");
  const [editDrafts, setEditDrafts] = useState<Record<string, string>>({});

  // Phone pairing state
  const [creds, setCreds] = useState<RelayCredentials | null>(() => {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      return raw ? (JSON.parse(raw) as RelayCredentials) : null;
    } catch {
      return null;
    }
  });
  const [relayUrl, setRelayUrl] = useState(creds?.relayUrl || "");
  const [pairCode, setPairCode] = useState("");
  const [deviceName, setDeviceName] = useState("My Phone");

  // Voice recording (P6-20)
  const [recording, setRecording] = useState(false);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const wsRef = useRef<WebSocket | null>(null);
  const lastEventIdRef = useRef(0);
  const sessionIdRef = useRef(makeId("web"));
  const inputRef = useRef<HTMLInputElement | null>(null);
  const photoInputRef = useRef<HTMLInputElement | null>(null);

  const pushMsg = (kind: ChatItem["kind"], text: string) => {
    setMessages((prev) => [...prev, { id: makeId("m"), kind, text }]);
  };

  // Desktop local WS connection
  useEffect(() => {
    if (mode !== "desktop") return;
    let closed = false;
    let retryTimer: number | undefined;

    async function connect() {
      let wsUrl: string;
      if (window.pixelDesktop) {
        const base = await window.pixelDesktop.getGatewayUrl();
        const tok = await window.pixelDesktop.getLocalToken();
        wsUrl = `${httpToWs(base)}/ws/session?token=${encodeURIComponent(tok)}`;
      } else {
        const proto = location.protocol === "https:" ? "wss:" : "ws:";
        wsUrl = `${proto}//${location.host}/ws/session`;
      }
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;
      ws.onopen = () => setStatus("Connected");
      ws.onclose = () => {
        setStatus("Reconnecting...");
        if (!closed) {
          retryTimer = window.setTimeout(connect, 1000);
        }
      };
      ws.onmessage = (ev) => {
        const frame = JSON.parse(ev.data);
        if (frame.type === "text") {
          pushMsg("assistant", frame.text);
          setCaption(frame.text);
        } else if (frame.type === "tool_call") {
          pushMsg("meta", `Running ${frame.name}...`);
        } else if (frame.type === "approval_request") {
          setApprovals((prev) => ({ ...prev, [frame.request_id]: frame }));
          window.pixelDesktop?.notifyApproval?.(frame);
        } else if (frame.type === "error") {
          pushMsg("meta", `Error: ${frame.error}`);
        }
      };
    }

    const offPtt = window.pixelDesktop?.onPttToggle?.(() => inputRef.current?.focus());
    const offApr = window.pixelDesktop?.onApprovalDecision?.(({ request_id, decision }) => {
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: "approval_response", request_id, reply: decision }));
        setApprovals((prev) => ({
          ...prev,
          [request_id]: { ...prev[request_id], resolved: true },
        }));
      }
    });

    connect();
    return () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      offPtt?.();
      offApr?.();
      wsRef.current?.close();
    };
  }, [mode]);

  // Phone Relay WS connection + resume-from-last (P6-18..P6-22)
  useEffect(() => {
    if (mode !== "phone" || !creds) {
      if (mode === "phone") setStatus("Unpaired");
      return;
    }
    let closed = false;
    let retryTimer: number | undefined;
    let hbTimer: number | undefined;

    async function connectRelay() {
      if (!creds || closed) return;
      let token = creds.accessToken;
      try {
        const pres = await fetchPresence({ ...creds, accessToken: token });
        setHostOnline(pres.host_online);
      } catch {
        try {
          token = await refreshToken(creds);
          const updated = { ...creds, accessToken: token };
          setCreds(updated);
          localStorage.setItem(STORAGE_KEY, JSON.stringify(updated));
        } catch {
          setStatus("Auth expired");
          return;
        }
      }

      const wsUrl = `${httpToWs(creds.relayUrl)}/ws/phone?token=${encodeURIComponent(token)}&last_event_id=${lastEventIdRef.current}`;
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;

      ws.onopen = () => {
        setStatus("Connected to Relay");
        hbTimer = window.setInterval(() => {
          if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "heartbeat" }));
        }, 5000);
      };

      ws.onclose = () => {
        if (hbTimer) clearInterval(hbTimer);
        setStatus("Reconnecting...");
        if (!closed) retryTimer = window.setTimeout(connectRelay, 2000);
      };

      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (typeof msg.event_id === "number" && msg.event_id > lastEventIdRef.current) {
          lastEventIdRef.current = msg.event_id;
        }
        if (msg.type === "heartbeat_ack") {
          setHostOnline(Boolean(msg.host_online));
          return;
        }
        const etype = msg.event_type;
        const payload = msg.payload || {};
        if (etype === "job_status") {
          const jid = String(payload.job_id || msg.job_id || "");
          setJobs((prev) => ({
            ...prev,
            [jid]: {
              ...(prev[jid] || { job_id: jid, text: "" }),
              status: payload.status,
              result: payload.result,
              error: payload.error,
            },
          }));
          if (payload.status === "done" && payload.result) {
            pushMsg("assistant", String(payload.result));
            setCaption(String(payload.result));
            if (document.hidden && "Notification" in window && Notification.permission === "granted") {
              new Notification("Pixel finished your request", { body: String(payload.result).slice(0, 120) });
            }
          } else if (payload.status === "failed" && payload.error) {
            pushMsg("meta", `Job ${jid} failed: ${payload.error}`);
          }
        } else if (etype === "job_event" && payload.type === "tool_call") {
          pushMsg("meta", `Running ${payload.name}...`);
        } else if (etype === "approval_request") {
          setApprovals((prev) => ({ ...prev, [payload.request_id]: payload }));
        }
      };
    }

    connectRelay();
    return () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      if (hbTimer) clearInterval(hbTimer);
      wsRef.current?.close();
    };
  }, [mode, creds]);

  async function handlePair(e: React.FormEvent) {
    e.preventDefault();
    try {
      const paired = await pairPhone(relayUrl, pairCode, deviceName);
      setCreds(paired);
      localStorage.setItem(STORAGE_KEY, JSON.stringify(paired));
      setPairCode("");
      if ("Notification" in window && Notification.permission === "default") {
        Notification.requestPermission().catch(() => {});
      }
      pushMsg("meta", `Paired as ${paired.deviceId}`);
    } catch (err) {
      pushMsg("meta", String(err));
    }
  }

  async function sendTextJob(text: string, extras?: { audio_ref?: string; photo_ref?: string }) {
    if (mode === "desktop") {
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
      pushMsg("user", text);
      wsRef.current.send(JSON.stringify({ type: "message", text, session_id: sessionIdRef.current }));
      return;
    }
    if (!creds) return;
    const jobId = makeId("job");
    pushMsg("user", text);
    const created = await submitJob(creds, { job_id: jobId, text, ...extras });
    setJobs((prev) => ({ ...prev, [created.job_id]: created }));
    if (created.status === "queued" && hostOnline === false) {
      pushMsg("meta", "Laptop offline — queued and will run when laptop reconnects.");
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const text = input.trim();
    if (!text) return;
    setInput("");
    await sendTextJob(text);
  }

  function handleApproval(requestId: string, reply: string) {
    setApprovals((prev) => ({
      ...prev,
      [requestId]: { ...prev[requestId], resolved: true },
    }));
    if (mode === "desktop") {
      wsRef.current?.send(JSON.stringify({ type: "approval_response", request_id: requestId, reply }));
    } else {
      wsRef.current?.send(
        JSON.stringify({
          type: "approval_response",
          payload: { request_id: requestId, decision: reply },
        }),
      );
    }
    pushMsg("meta", `Approval sent (${requestId}): ${reply}`);
  }

  // P6-20 Tap-to-talk
  async function toggleTapToTalk() {
    if (!creds && mode === "phone") return;
    if (recording && recorderRef.current) {
      recorderRef.current.stop();
      setRecording(false);
      return;
    }
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const rec = new MediaRecorder(stream);
    chunksRef.current = [];
    rec.ondataavailable = (ev) => {
      if (ev.data.size > 0) chunksRef.current.push(ev.data);
    };
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(chunksRef.current, { type: rec.mimeType || "audio/webm" });
      if (!creds) return;
      const blobId = await uploadBlob(creds, blob, "voice.webm");
      await sendTextJob("", { audio_ref: blobId });
      pushMsg("meta", `Uploaded voice note (${blobId})`);
    };
    recorderRef.current = rec;
    rec.start();
    setRecording(true);
  }

  // P6-21 Photo upload -> device_agent
  async function handlePhotoSelected(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file || !creds) return;
    const blobId = await uploadBlob(creds, file, file.name);
    await sendTextJob(`photo_received: please inspect ${file.name}`, { photo_ref: blobId });
    e.target.value = "";
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <h1>Pixel</h1>
        <div className="tabs">
          <button type="button" className={`tab-btn ${tab === "chat" ? "active" : ""}`} onClick={() => setTab("chat")}>
            Chat
          </button>
          <button type="button" className={`tab-btn ${tab === "jobs" ? "active" : ""}`} onClick={() => setTab("jobs")}>
            Jobs ({Object.keys(jobs).length})
          </button>
          {!window.pixelDesktop && (
            <button
              type="button"
              className="tab-btn"
              onClick={() => setMode(mode === "desktop" ? "phone" : "desktop")}
            >
              {mode === "desktop" ? "Phone Mode" : "Desktop Mode"}
            </button>
          )}
        </div>
        <span className={`badge ${hostOnline === true ? "online" : hostOnline === false ? "offline" : ""}`}>
          {mode === "phone" && hostOnline === false ? "Laptop Offline (queued)" : status}
        </span>
      </header>

      {mode === "phone" && !creds && (
        <form className="pair-panel" onSubmit={handlePair}>
          <input value={relayUrl} onChange={(e) => setRelayUrl(e.target.value)} placeholder="Relay URL (https://...)" required />
          <input value={pairCode} onChange={(e) => setPairCode(e.target.value)} placeholder="8-char pairing code" required />
          <input value={deviceName} onChange={(e) => setDeviceName(e.target.value)} placeholder="Device name" required />
          <button type="submit">Pair Phone</button>
        </form>
      )}

      {tab === "chat" ? (
        <main className="main-area">
          {messages.map((m) => (
            <div key={m.id} className={m.kind === "meta" ? "meta" : `msg ${m.kind}`}>
              {m.text}
            </div>
          ))}
          {Object.values(approvals)
            .filter((a) => !a.resolved)
            .map((a) => (
              <div key={a.request_id} className="approval">
                <div>
                  Approval ({a.tier || "T2"}): {a.tool_name} {JSON.stringify(a.args)}
                </div>
                <div className="approval-actions">
                  <button type="button" onClick={() => handleApproval(a.request_id, "approve")}>Approve</button>
                  <button type="button" className="btn-danger" onClick={() => handleApproval(a.request_id, "deny")}>Deny</button>
                  <input
                    value={editDrafts[a.request_id] || ""}
                    onChange={(e) => setEditDrafts((d) => ({ ...d, [a.request_id]: e.target.value }))}
                    placeholder="edit: key=value"
                  />
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={() => {
                      const raw = (editDrafts[a.request_id] || "").trim();
                      if (!raw) return;
                      handleApproval(a.request_id, raw.startsWith("edit:") ? raw : `edit: ${raw}`);
                    }}
                  >
                    Send edit:
                  </button>
                </div>
              </div>
            ))}
        </main>
      ) : (
        <main className="main-area">
          {Object.values(jobs).reverse().map((j) => (
            <div key={j.job_id} className="job-card">
              <div className="job-head">
                <span>{j.job_id}</span>
                <strong>{j.status}</strong>
              </div>
              <div>{j.text || (j.audio_ref ? "[Voice attachment]" : "[Photo attachment]")}</div>
              {j.result && <div className="meta">{j.result}</div>}
              {j.error && <div className="meta">{j.error}</div>}
            </div>
          ))}
        </main>
      )}

      {caption && <div id="caption-hud" aria-live="polite">{caption}</div>}

      <form className="composer" onSubmit={handleSubmit}>
        {mode === "phone" && creds && (
          <>
            <button
              type="button"
              className={recording ? "btn-recording" : "btn-secondary"}
              onClick={toggleTapToTalk}
              title="Tap to talk"
            >
              {recording ? "Stop" : "Mic"}
            </button>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => photoInputRef.current?.click()}
              title="Camera / gallery"
            >
              Photo
            </button>
            <input
              ref={photoInputRef}
              type="file"
              accept="image/*"
              capture="environment"
              style={{ display: "none" }}
              onChange={handlePhotoSelected}
            />
          </>
        )}
        <input
          ref={inputRef}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask Pixel..."
          autoComplete="off"
        />
        <button type="submit">Send</button>
      </form>
    </div>
  );
}
