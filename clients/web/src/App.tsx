import { useEffect, useRef, useState } from "react";
import { decryptText, encryptText } from "./e2ee";
import {
  clearPendingJobs,
  deleteJob,
  fetchEvents,
  fetchJobs,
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
  job_id?: string;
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
const LAST_EVENT_KEY = "pixel_last_event_id_v1";
const RESOLVED_APR_KEY = "pixel_resolved_aprs_v1";

function loadResolvedAprs(): Set<string> {
  try {
    const raw = localStorage.getItem(RESOLVED_APR_KEY);
    return raw ? new Set(JSON.parse(raw) as string[]) : new Set();
  } catch {
    return new Set();
  }
}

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
  const [pendingPhoto, setPendingPhoto] = useState<File | null>(null);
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
  const [e2eKey, setE2eKey] = useState(creds?.e2eKey || "");

  // Voice recording (P6-20)
  const [recording, setRecording] = useState(false);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const wsRef = useRef<WebSocket | null>(null);
  const lastEventIdRef = useRef<number>(Number(localStorage.getItem(LAST_EVENT_KEY) || "0"));
  const resolvedAprsRef = useRef<Set<string>>(loadResolvedAprs());
  const seenResultsRef = useRef<Set<string>>(new Set());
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

      fetchJobs({ ...creds, accessToken: token })
        .then((list) => {
          const map: Record<string, RelayJob> = {};
          for (const j of list) map[j.job_id] = j;
          setJobs((prev) => ({ ...map, ...prev }));
        })
        .catch(() => {});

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
          localStorage.setItem(LAST_EVENT_KEY, String(msg.event_id));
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
          if (payload.status === "done" && payload.result && !seenResultsRef.current.has(jid)) {
            seenResultsRef.current.add(jid);
            const rawRes = String(payload.result);
            const showRes = async () => {
              const plain = creds?.e2eKey ? await decryptText(rawRes, creds.e2eKey) : rawRes;
              pushMsg("assistant", plain);
              setCaption(plain);
              if (document.hidden && "Notification" in window && Notification.permission === "granted") {
                new Notification("Pixel finished your request", { body: plain.slice(0, 120) });
              }
            };
            showRes().catch(() => pushMsg("assistant", rawRes));
          } else if (payload.status === "failed" && payload.error && !seenResultsRef.current.has(jid)) {
            seenResultsRef.current.add(jid);
            pushMsg("meta", `Job ${jid} failed: ${payload.error}`);
          }
        } else if (etype === "job_event" && payload.type === "tool_call") {
          pushMsg("meta", `Running ${payload.name}...`);
        } else if (etype === "approval_request") {
          const rid = String(payload.request_id || "");
          if (rid && !resolvedAprsRef.current.has(rid)) {
            setApprovals((prev) => ({
              ...prev,
              [rid]: { ...payload, job_id: msg.job_id ? String(msg.job_id) : undefined },
            }));
          }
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
  }, [mode, creds?.relayUrl, creds?.deviceId]);

  // Fallback poll while any job is pending so replies appear without refreshing if WS blips.
  useEffect(() => {
    if (mode !== "phone" || !creds) return;
    const hasPending = Object.values(jobs).some(
      (j) => j.status === "queued" || j.status === "delivered" || j.status === "running",
    );
    if (!hasPending) return;
    const timer = window.setInterval(() => {
      fetchJobs(creds)
        .then((list) => {
          const map: Record<string, RelayJob> = {};
          for (const j of list) {
            map[j.job_id] = j;
            if (j.status === "done" && j.result && !seenResultsRef.current.has(j.job_id)) {
              seenResultsRef.current.add(j.job_id);
              const rawRes = j.result;
              (creds.e2eKey ? decryptText(rawRes, creds.e2eKey) : Promise.resolve(rawRes))
                .then((plain) => {
                  pushMsg("assistant", plain);
                  setCaption(plain);
                })
                .catch(() => pushMsg("assistant", rawRes));
            } else if (j.status === "failed" && j.error && !seenResultsRef.current.has(j.job_id)) {
              seenResultsRef.current.add(j.job_id);
              pushMsg("meta", `Job ${j.job_id} failed: ${j.error}`);
            }
          }
          setJobs(map);
        })
        .catch(() => {});
      fetchEvents(creds, lastEventIdRef.current)
        .then((events) => {
          for (const ev of events) {
            if (ev.event_id > lastEventIdRef.current) {
              lastEventIdRef.current = ev.event_id;
              localStorage.setItem(LAST_EVENT_KEY, String(ev.event_id));
            }
            if (ev.event_type === "approval_request") {
              const p = ev.payload as unknown as ApprovalItem;
              const rid = String(p.request_id || "");
              if (rid && !resolvedAprsRef.current.has(rid)) {
                setApprovals((prev) => ({
                  ...prev,
                  [rid]: { ...p, job_id: ev.job_id ? String(ev.job_id) : undefined },
                }));
              }
            }
          }
        })
        .catch(() => {});
    }, 2500);
    return () => clearInterval(timer);
  }, [mode, creds, jobs]);

  async function handlePair(e: React.FormEvent) {
    e.preventDefault();
    try {
      const paired = await pairPhone(relayUrl, pairCode, deviceName);
      const withE2e = { ...paired, e2eKey: e2eKey.trim() || undefined };
      setCreds(withE2e);
      localStorage.setItem(STORAGE_KEY, JSON.stringify(withE2e));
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
    const wireText = creds.e2eKey && text ? await encryptText(text, creds.e2eKey) : text;
    const created = await submitJob(creds, { job_id: jobId, text: wireText, ...extras });
    setJobs((prev) => ({ ...prev, [created.job_id]: created }));
    if (created.status === "queued" && hostOnline === false) {
      pushMsg("meta", "Laptop offline — queued and will run when laptop reconnects.");
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const text = input.trim();
    const photo = pendingPhoto;
    if (!text && !photo) return;
    setInput("");
    setPendingPhoto(null);
    try {
      if (photo && mode === "phone" && creds) {
        pushMsg("meta", `Uploading ${photo.name} (${Math.round(photo.size / 1024)} KB)...`);
        const blobId = await uploadBlob(creds, photo, photo.name);
        localStorage.setItem(STORAGE_KEY, JSON.stringify(creds));
        const prompt = text
          ? `${text} (photo_received: ${photo.name})`
          : `photo_received: please inspect ${photo.name}`;
        await sendTextJob(prompt, { photo_ref: blobId });
      } else {
        await sendTextJob(text);
      }
    } catch (err) {
      pushMsg("meta", String(err));
    }
  }

  function handleApproval(requestId: string, reply: string) {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
      pushMsg("meta", "Relay is reconnecting — tap Approve again in 1s.");
      return;
    }
    resolvedAprsRef.current.add(requestId);
    localStorage.setItem(RESOLVED_APR_KEY, JSON.stringify([...resolvedAprsRef.current].slice(-100)));
    setApprovals((prev) => ({
      ...prev,
      [requestId]: { ...prev[requestId], resolved: true },
    }));
    if (mode === "desktop") {
      wsRef.current.send(JSON.stringify({ type: "approval_response", request_id: requestId, reply }));
    } else {
      wsRef.current.send(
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

  // P6-21 Photo attach -> sent with next message
  function handlePhotoSelected(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setPendingPhoto(file);
    e.target.value = "";
    inputRef.current?.focus();
  }

  function handleNewChat() {
    setMessages([]);
    setApprovals({});
    setCaption("");
    sessionIdRef.current = makeId("web");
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
          <button type="button" className="tab-btn" onClick={handleNewChat}>
            New Chat
          </button>
          {mode === "phone" && creds && (
            <button
              type="button"
              className="tab-btn"
              onClick={() => {
                localStorage.removeItem(STORAGE_KEY);
                setCreds(null);
              }}
            >
              Unpair
            </button>
          )}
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
          <input value={e2eKey} onChange={(e) => setE2eKey(e.target.value)} placeholder="E2E Key (optional)" />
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
            .filter((a) => {
              if (a.resolved) return false;
              const jobStatus = a.job_id ? jobs[a.job_id]?.status : undefined;
              return !jobStatus || (jobStatus !== "done" && jobStatus !== "failed" && jobStatus !== "expired");
            })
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
          {mode === "phone" && creds && (
            <div className="approval-actions">
              <button
                type="button"
                className="btn-danger"
                onClick={async () => {
                  try {
                    const count = await clearPendingJobs(creds);
                    setJobs((prev) => {
                      const next: Record<string, RelayJob> = {};
                      for (const [k, v] of Object.entries(prev)) {
                        if (v.status !== "queued" && v.status !== "delivered" && v.status !== "running") {
                          next[k] = v;
                        }
                      }
                      return next;
                    });
                    pushMsg("meta", `Cleared ${count} pending job(s).`);
                  } catch (err) {
                    pushMsg("meta", String(err));
                  }
                }}
              >
                Clear Queued / Running
              </button>
            </div>
          )}
          {Object.values(jobs).reverse().map((j) => (
            <div key={j.job_id} className="job-card">
              <div className="job-head">
                <span>{j.job_id}</span>
                <span>
                  <strong>{j.status}</strong>{" "}
                  {mode === "phone" && creds && (
                    <button
                      type="button"
                      className="caption-close"
                      aria-label={`Delete ${j.job_id}`}
                      onClick={async () => {
                        try {
                          await deleteJob(creds, j.job_id);
                          setJobs((prev) => {
                            const next = { ...prev };
                            delete next[j.job_id];
                            return next;
                          });
                        } catch (err) {
                          pushMsg("meta", String(err));
                        }
                      }}
                    >
                      ×
                    </button>
                  )}
                </span>
              </div>
              <div>
                {j.text ||
                  (j.audio_ref
                    ? "[Voice attachment]"
                    : j.photo_ref
                      ? "[Photo attachment]"
                      : "[Job]")}
              </div>
              {j.result && <div className="meta">{j.result}</div>}
              {j.error && <div className="meta">{j.error}</div>}
            </div>
          ))}
        </main>
      )}

      {caption && (
        <div id="caption-hud" aria-live="polite">
          <span>{caption}</span>
          <button
            type="button"
            className="caption-close"
            onClick={() => setCaption("")}
            aria-label="Dismiss"
          >
            ×
          </button>
        </div>
      )}

      {pendingPhoto && (
        <div className="meta" style={{ padding: "4px 14px" }}>
          Attached: {pendingPhoto.name} ({Math.round(pendingPhoto.size / 1024)} KB){" "}
          <button type="button" className="caption-close" onClick={() => setPendingPhoto(null)}>
            ×
          </button>
        </div>
      )}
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
