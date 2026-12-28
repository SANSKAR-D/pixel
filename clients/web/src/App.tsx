import { Fragment, useEffect, useRef, useState } from "react";
import { decryptText, encryptText } from "./e2ee";
import { MarkdownText } from "./markdown";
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
  imageUrl?: string;
  imageName?: string;
}

interface ChatThread {
  id: string;
  title: string;
  updatedAt: number;
  messages: ChatItem[];
}

const THREADS_KEY = "pixel_threads_v1";

function loadThreads(): ChatThread[] {
  try {
    const raw = localStorage.getItem(THREADS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed) && parsed.length > 0) return parsed;
    }
    const legacy = loadChatHistory();
    if (legacy.length > 0) {
      const firstUser = legacy.find((m) => m.kind === "user");
      return [{ id: makeId("t"), title: firstUser?.text.slice(0, 36) || "Previous chat", updatedAt: Date.now(), messages: legacy }];
    }
  } catch {
    // Ignore corrupt storage.
  }
  return [{ id: makeId("t"), title: "New chat", updatedAt: Date.now(), messages: [] }];
}

interface ApprovalItem {
  request_id: string;
  job_id?: string;
  tool_name: string;
  args: Record<string, unknown>;
  tier?: string;
  resolved?: boolean;
}

function formatApprovalSummary(toolName: string, args: Record<string, unknown> = {}): { title: string; detail?: string } {
  const str = (k: string) => (typeof args[k] === "string" ? args[k].trim() : "");
  switch (toolName) {
    case "browser_click": {
      const target = str("element") || "page element";
      return { title: `Click "${target}"` };
    }
    case "browser_type": {
      const target = str("element") || "input field";
      const val = str("text");
      const masked = /pass|secret|token|pin/i.test(target) ? "••••••" : val;
      return { title: `Type into "${target}"`, detail: masked ? `Text: "${masked}"` : undefined };
    }
    case "browser_fill_form": {
      const fields = Array.isArray(args.fields) ? args.fields : [];
      const names = fields
        .map((f) => (f && typeof f === "object" && "name" in f ? String((f as { name?: unknown }).name || "") : ""))
        .filter(Boolean);
      return {
        title: `Fill ${fields.length || ""} form field${fields.length === 1 ? "" : "s"}`.trim(),
        detail: names.length ? names.join(", ") : undefined,
      };
    }
    case "browser_press_key":
      return { title: `Press key "${str("key") || "key"}"` };
    case "browser_select_option": {
      const vals = Array.isArray(args.values) ? args.values.join(", ") : str("values");
      return { title: `Select "${vals}" in "${str("element") || "dropdown"}"` };
    }
    case "shell_exec":
      return { title: "Run shell command", detail: str("command") || undefined };
    case "fs_delete":
      return { title: "Delete file", detail: str("path") || undefined };
    case "git_push":
      return { title: "Push git changes" };
    case "code_task_apply":
      return { title: "Apply code changes" };
    default: {
      const entries = Object.entries(args)
        .filter(([k]) => k !== "ref")
        .map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`);
      return { title: toolName, detail: entries.length ? entries.join(" · ") : undefined };
    }
  }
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
const CHAT_HISTORY_KEY = "pixel_chat_history_v1";
const SEEN_RESULTS_KEY = "pixel_seen_results_v1";

function loadIdSet(key: string): Set<string> {
  try {
    const raw = localStorage.getItem(key);
    return raw ? new Set(JSON.parse(raw) as string[]) : new Set();
  } catch {
    return new Set();
  }
}

function loadChatHistory(): ChatItem[] {
  try {
    const raw = localStorage.getItem(CHAT_HISTORY_KEY);
    return raw ? (JSON.parse(raw) as ChatItem[]) : [];
  } catch {
    return [];
  }
}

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
  const [tab, setTab] = useState<"chat" | "jobs" | "voice-history" | "phone-history">("chat");
  const [voiceHistory, setVoiceHistory] = useState<Array<{ role: string; text: string; ts?: number }>>([]);
  const [phoneHistory, setPhoneHistory] = useState<RelayJob[]>([]);
  const [selectedPhoneSession, setSelectedPhoneSession] = useState<string | null>(null);
  const [status, setStatus] = useState("Connecting...");
  const [hostOnline, setHostOnline] = useState<boolean | null>(null);
  const [threads, setThreads] = useState<ChatThread[]>(() => loadThreads());
  const [activeThreadId, setActiveThreadId] = useState<string>(() => threads[0].id);
  const activeThreadIdRef = useRef(activeThreadId);
  activeThreadIdRef.current = activeThreadId;
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(() =>
    typeof window !== "undefined" ? window.innerWidth >= 768 : true,
  );
  const activeThread = threads.find((t) => t.id === activeThreadId) || threads[0];
  const messages = activeThread?.messages || [];

  function setMessages(updater: ChatItem[] | ((prev: ChatItem[]) => ChatItem[])) {
    const targetId = activeThreadIdRef.current;
    setThreads((prevThreads) => {
      const nextThreads = prevThreads.map((t) => {
        if (t.id !== targetId) return t;
        const nextMsgs = (typeof updater === "function" ? updater(t.messages) : updater).slice(-100);
        const firstUser = nextMsgs.find((m) => m.kind === "user");
        return {
          ...t,
          title: firstUser ? [...firstUser.text].slice(0, 36).join("") : t.title,
          updatedAt: Date.now(),
          messages: nextMsgs,
        };
      });
      try {
        localStorage.setItem(THREADS_KEY, JSON.stringify(nextThreads.slice(0, 30)));
      } catch {
        try {
          const trimmed = nextThreads.slice(0, 15).map((t) => ({ ...t, messages: t.messages.slice(-40) }));
          localStorage.setItem(THREADS_KEY, JSON.stringify(trimmed));
        } catch {
          // Ignore if storage is completely full.
        }
      }
      return nextThreads;
    });
  }
  const [jobs, setJobs] = useState<Record<string, RelayJob>>({});
  const [desktopBusy, setDesktopBusy] = useState(false);
  const [approvals, setApprovals] = useState<Record<string, ApprovalItem>>({});
  const [caption, setCaption] = useState("");
  const [input, setInput] = useState("");
  const [pendingPhoto, setPendingPhoto] = useState<{ file: File; previewUrl: string } | null>(null);
  const pendingPhotoRef = useRef(pendingPhoto);
  pendingPhotoRef.current = pendingPhoto;
  const [editDrafts, setEditDrafts] = useState<Record<string, string>>({});
  const [copiedId, setCopiedId] = useState<string | null>(null);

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
  const [recordSecs, setRecordSecs] = useState(0);
  const [voiceBars, setVoiceBars] = useState<number[]>(() => Array(16).fill(0.18));
  const cancelRecordingRef = useRef(false);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const audioCleanupRef = useRef<(() => void) | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const wsRef = useRef<WebSocket | null>(null);
  const lastEventIdRef = useRef<number>(Number(localStorage.getItem(LAST_EVENT_KEY) || "0"));
  const resolvedAprsRef = useRef<Set<string>>(loadIdSet(RESOLVED_APR_KEY));
  const seenResultsRef = useRef<Set<string>>(loadIdSet(SEEN_RESULTS_KEY));
  const sessionIdRef = useRef(makeId("web"));
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const photoInputRef = useRef<HTMLInputElement | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  const pushMsg = (
    kind: ChatItem["kind"],
    text: string,
    extra?: { imageUrl?: string; imageName?: string },
  ) => {
    setMessages((prev) => [...prev, { id: makeId("m"), kind, text, ...extra }]);
  };

  const markResultSeen = (jobId: string) => {
    seenResultsRef.current.add(jobId);
    try {
      localStorage.setItem(SEEN_RESULTS_KEY, JSON.stringify([...seenResultsRef.current].slice(-200)));
    } catch {
      // Ignore quota errors.
    }
  };

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, tab]);

  useEffect(() => {
    if (!recording) {
      setRecordSecs(0);
      return;
    }
    const id = window.setInterval(() => setRecordSecs((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [recording]);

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
        setDesktopBusy(false);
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
        } else if (frame.type === "done") {
          setDesktopBusy(false);
        } else if (frame.type === "cancelled") {
          setDesktopBusy(false);
          pushMsg("meta", "Cancelled.");
        } else if (frame.type === "error") {
          setDesktopBusy(false);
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
          for (const j of list) {
            map[j.job_id] = j;
            if (j.status === "done" || j.status === "failed" || j.status === "expired") {
              markResultSeen(j.job_id);
            }
          }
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
          if (
            payload.status === "delivered" ||
            payload.status === "running" ||
            payload.status === "done"
          ) {
            setHostOnline(true);
          }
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
            markResultSeen(jid);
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
            markResultSeen(jid);
            pushMsg("meta", `Job ${jid} failed: ${payload.error}`);
          }
        } else if (etype === "job_event" && payload.type === "tool_call") {
          setHostOnline(true);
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
              markResultSeen(j.job_id);
              const rawRes = j.result;
              (creds.e2eKey ? decryptText(rawRes, creds.e2eKey) : Promise.resolve(rawRes))
                .then((plain) => {
                  pushMsg("assistant", plain);
                  setCaption(plain);
                })
                .catch(() => pushMsg("assistant", rawRes));
            } else if (j.status === "failed" && j.error && !seenResultsRef.current.has(j.job_id)) {
              markResultSeen(j.job_id);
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

  async function sendTextJob(
    text: string,
    extras?: { audio_ref?: string; photo_ref?: string },
    display?: { text?: string; imageUrl?: string; imageName?: string },
  ) {
    const shownText = display?.text !== undefined ? display.text : text;
    if (mode === "desktop") {
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
      setDesktopBusy(true);
      pushMsg("user", shownText, { imageUrl: display?.imageUrl, imageName: display?.imageName });
      wsRef.current.send(JSON.stringify({ type: "message", text, session_id: sessionIdRef.current }));
      return;
    }
    if (!creds) return;
    const jobId = makeId("job");
    pushMsg("user", shownText, { imageUrl: display?.imageUrl, imageName: display?.imageName });
    const wireText = creds.e2eKey && text ? await encryptText(text, creds.e2eKey) : text;
    const created = await submitJob(creds, { job_id: jobId, text: wireText, ...extras });
    setJobs((prev) => ({ ...prev, [created.job_id]: created }));
    if (created.status === "queued" && hostOnline === false) {
      pushMsg("meta", "Laptop offline — queued and will run when laptop reconnects.");
    }
  }

  async function refreshPhoneHistory() {
    try {
      const base = window.pixelDesktop ? await window.pixelDesktop.getGatewayUrl() : location.origin;
      const token = window.pixelDesktop ? await window.pixelDesktop.getLocalToken() : "";
      const resp = await fetch(`${base.replace(/\/$/, "")}/local/phone-history`, {
        headers: token ? { "x-pixel-token": token } : {},
      });
      if (!resp.ok) return;
      const data = (await resp.json()) as { jobs?: RelayJob[] };
      if (Array.isArray(data.jobs)) setPhoneHistory(data.jobs);
    } catch {
      // Ignore if local gateway is offline.
    }
  }

  async function refreshVoiceHistory() {
    try {
      const base = window.pixelDesktop ? await window.pixelDesktop.getGatewayUrl() : location.origin;
      const token = window.pixelDesktop ? await window.pixelDesktop.getLocalToken() : "";
      const resp = await fetch(`${base.replace(/\/$/, "")}/local/voice-history`, {
        headers: token ? { "x-pixel-token": token } : {},
      });
      if (!resp.ok) return;
      const data = (await resp.json()) as { history?: Array<{ role: string; text: string; ts?: number }> };
      if (Array.isArray(data.history)) setVoiceHistory(data.history);
    } catch {
      // Ignore if local gateway is offline.
    }
  }

  async function uploadLocal(blob: Blob, kind: "photo" | "audio", filename: string) {
    const base = window.pixelDesktop ? await window.pixelDesktop.getGatewayUrl() : location.origin;
    const token = window.pixelDesktop ? await window.pixelDesktop.getLocalToken() : "";
    const url = `${base.replace(/\/$/, "")}/local/upload?kind=${kind}&filename=${encodeURIComponent(filename)}`;
    const resp = await fetch(url, {
      method: "POST",
      headers: token ? { "x-pixel-token": token } : {},
      body: blob,
    });
    if (!resp.ok) throw new Error(`Upload failed (${resp.status})`);
    return (await resp.json()) as { saved_name?: string; transcript?: string };
  }

  async function handleCancelTask() {
    if (mode === "desktop") {
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: "cancel" }));
      }
      setDesktopBusy(false);
      return;
    }
    if (creds) {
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
        pushMsg("meta", `Cancelled ${count} pending job(s).`);
      } catch (err) {
        pushMsg("meta", String(err));
      }
    }
  }

  async function handleSubmit(e?: React.FormEvent) {
    e?.preventDefault();
    const text = input.trim();
    const photo = pendingPhoto;
    if (!text && !photo) return;
    setInput("");
    if (inputRef.current) inputRef.current.style.height = "auto";
    if (photo) {
      setPendingPhoto(null);
    }
    try {
      if (photo && mode === "phone" && creds) {
        pushMsg("meta", `Uploading ${photo.file.name} (${Math.round(photo.file.size / 1024)} KB)...`);
        const blobId = await uploadBlob(creds, photo.file, photo.file.name);
        localStorage.setItem(STORAGE_KEY, JSON.stringify(creds));
        const prompt = text
          ? `${text} (photo_received: ${photo.file.name})`
          : `photo_received: please inspect ${photo.file.name}`;
        await sendTextJob(prompt, { photo_ref: blobId }, {
          text,
          imageUrl: photo.previewUrl,
          imageName: photo.file.name,
        });
      } else if (photo && mode === "desktop") {
        pushMsg("meta", `Uploading ${photo.file.name} (${Math.round(photo.file.size / 1024)} KB)...`);
        const res = await uploadLocal(photo.file, "photo", photo.file.name);
        const prompt = `${text}\n[photo_received: saved as ${res.saved_name || photo.file.name} in inbox]`.trim();
        await sendTextJob(prompt, undefined, {
          text,
          imageUrl: photo.previewUrl,
          imageName: photo.file.name,
        });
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
    pushMsg("meta", `Approval: ${reply}`);
  }

  // P6-20 Tap-to-talk
  async function toggleTapToTalk(cancel = false) {
    if (!creds && mode === "phone") return;
    if (recording && recorderRef.current) {
      cancelRecordingRef.current = cancel;
      recorderRef.current.stop();
      setRecording(false);
      return;
    }
    cancelRecordingRef.current = false;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    try {
      const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new AudioCtx();
      const src = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 64;
      src.connect(analyser);
      const data = new Uint8Array(analyser.frequencyBinCount);
      let raf = 0;
      const tick = () => {
        analyser.getByteFrequencyData(data);
        const bars = Array.from({ length: 16 }, (_, i) => {
          const val = data[i % data.length] || 0;
          return Math.max(0.16, Math.min(1, val / 170));
        });
        setVoiceBars(bars);
        raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
      audioCleanupRef.current = () => {
        cancelAnimationFrame(raf);
        ctx.close().catch(() => {});
        setVoiceBars(Array(16).fill(0.18));
      };
    } catch {
      // Fallback if WebAudio is unavailable.
    }
    const rec = new MediaRecorder(stream);
    chunksRef.current = [];
    rec.ondataavailable = (ev) => {
      if (ev.data.size > 0) chunksRef.current.push(ev.data);
    };
    rec.onstop = async () => {
      audioCleanupRef.current?.();
      audioCleanupRef.current = null;
      stream.getTracks().forEach((t) => t.stop());
      if (cancelRecordingRef.current) return;
      const blob = new Blob(chunksRef.current, { type: rec.mimeType || "audio/webm" });
      const photo = pendingPhotoRef.current;
      if (photo) {
        setPendingPhoto(null);
      }
      try {
        if (mode === "desktop") {
          const res = await uploadLocal(blob, "audio", "voice.webm");
          const transcript = res.transcript || "";
          if (photo) {
            const pRes = await uploadLocal(photo.file, "photo", photo.file.name);
            const prompt = `${transcript}\n[photo_received: saved as ${pRes.saved_name || photo.file.name} in inbox]`.trim();
            await sendTextJob(prompt, undefined, {
              text: transcript,
              imageUrl: photo.previewUrl,
              imageName: photo.file.name,
            });
          } else if (transcript) {
            await sendTextJob(transcript);
          } else {
            pushMsg("meta", "Could not transcribe voice note.");
          }
          return;
        }
        if (!creds) return;
        const blobId = await uploadBlob(creds, blob, "voice.webm");
        const extras: { audio_ref: string; photo_ref?: string } = { audio_ref: blobId };
        if (photo) {
          extras.photo_ref = await uploadBlob(creds, photo.file, photo.file.name);
        }
        await sendTextJob(
          "",
          extras,
          photo ? { text: "", imageUrl: photo.previewUrl, imageName: photo.file.name } : undefined,
        );
        pushMsg("meta", photo ? `Uploaded voice note + ${photo.file.name}` : `Uploaded voice note (${blobId})`);
      } catch (err) {
        pushMsg("meta", String(err));
      }
    };
    recorderRef.current = rec;
    rec.start();
    setRecording(true);
  }

  // P6-21 Photo attach -> sent with next message
  function handlePhotoSelected(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    if (file.size > 10 * 1024 * 1024) {
      pushMsg("meta", `Large image (${Math.round(file.size / (1024 * 1024))} MB) — upload may be slow.`);
    }
    if (pendingPhoto) URL.revokeObjectURL(pendingPhoto.previewUrl);
    setPendingPhoto({ file, previewUrl: URL.createObjectURL(file) });
    e.target.value = "";
    inputRef.current?.focus();
  }

  function handleNewChat() {
    const fresh: ChatThread = { id: makeId("t"), title: "New chat", updatedAt: Date.now(), messages: [] };
    setThreads((prev) => {
      const next = [fresh, ...prev].slice(0, 30);
      localStorage.setItem(THREADS_KEY, JSON.stringify(next));
      return next;
    });
    setActiveThreadId(fresh.id);
    setTab("chat");
    setApprovals({});
    setCaption("");
    sessionIdRef.current = makeId("web");
    if (window.innerWidth < 768) setSidebarOpen(false);
  }

  return (
    <div className="workspace">
      {sidebarOpen && <div className="sidebar-backdrop" onClick={() => setSidebarOpen(false)} />}
      <aside className={`sidebar ${sidebarOpen ? "open" : "closed"}`} aria-label="Menu">
        <div className="sidebar-top">
          <svg
            className="pixel-logo"
            viewBox="0 0 19 5"
            shapeRendering="crispEdges"
            role="img"
            aria-label="Pixel"
          >
            <path d="M0 0h2v1H0zM0 1h1v4H0zM2 1h1v1H2zM1 2h1v1H1z" />
            <path d="M4 0h1v5H4z" />
            <path d="M6 0h1v1H6zM10 0h1v1H10zM7 1h1v1H7zM9 1h1v1H9zM8 2h1v1H8zM7 3h1v1H7zM9 3h1v1H9zM6 4h1v1H6zM10 4h1v1H10z" />
            <path d="M12 0h3v1h-3zM12 1h1v3h-1zM13 2h1v1h-1zM12 4h3v1h-3z" />
            <path d="M16 0h1v4h-1zM16 4h3v1h-3z" />
          </svg>
          <button
            type="button"
            className="sidebar-icon-btn"
            onClick={() => setSidebarOpen(false)}
            aria-label="Close menu"
          >
            ×
          </button>
        </div>

        <button type="button" className="new-chat-btn" onClick={handleNewChat}>
          <span>+</span>
          <span>New chat</span>
        </button>

        <div className="sidebar-section-label">History</div>
        <div className="history-list">
          {threads.map((t) => (
            <div
              key={t.id}
              className={`history-item ${t.id === activeThreadId && tab === "chat" ? "active" : ""}`}
            >
              <button
                type="button"
                className="history-link"
                title={t.title || "New chat"}
                onClick={() => {
                  setActiveThreadId(t.id);
                  setTab("chat");
                  if (window.innerWidth < 768) setSidebarOpen(false);
                }}
              >
                {t.title || "New chat"}
              </button>
              {threads.length > 1 && (
                <button
                  type="button"
                  className="history-del"
                  aria-label={`Delete ${t.title}`}
                  onClick={() => {
                    setThreads((prev) => {
                      const next = prev.filter((x) => x.id !== t.id);
                      localStorage.setItem(THREADS_KEY, JSON.stringify(next));
                      if (activeThreadId === t.id && next[0]) setActiveThreadId(next[0].id);
                      return next;
                    });
                  }}
                >
                  ×
                </button>
              )}
            </div>
          ))}
        </div>

        <div className="sidebar-footer">
          <button
            type="button"
            className={`tray-btn ${tab === "jobs" ? "active" : ""}`}
            onClick={() => {
              setTab(tab === "jobs" ? "chat" : "jobs");
              if (window.innerWidth < 768) setSidebarOpen(false);
            }}
          >
            <span>Jobs ({new Intl.NumberFormat().format(Object.keys(jobs).length)})</span>
          </button>
          {mode === "desktop" && (
            <>
              <button
                type="button"
                className={`tray-btn ${tab === "voice-history" ? "active" : ""}`}
                onClick={() => {
                  const next = tab === "voice-history" ? "chat" : "voice-history";
                  setTab(next);
                  if (next === "voice-history") refreshVoiceHistory();
                  if (window.innerWidth < 768) setSidebarOpen(false);
                }}
              >
                <span>Voice Overlay History</span>
              </button>
              <button
                type="button"
                className={`tray-btn ${tab === "phone-history" ? "active" : ""}`}
                onClick={() => {
                  const next = tab === "phone-history" ? "chat" : "phone-history";
                  setTab(next);
                  setSelectedPhoneSession(null);
                  if (next === "phone-history") refreshPhoneHistory();
                  if (window.innerWidth < 768) setSidebarOpen(false);
                }}
              >
                <span>Phone Sessions</span>
              </button>
            </>
          )}
          {mode === "phone" && creds && (
            <button
              type="button"
              className="tray-btn"
              onClick={() => {
                localStorage.removeItem(STORAGE_KEY);
                setCreds(null);
              }}
            >
              Unpair device
            </button>
          )}
          {!window.pixelDesktop && (
            <button
              type="button"
              className="tray-btn"
              onClick={() => setMode(mode === "desktop" ? "phone" : "desktop")}
            >
              {mode === "desktop" ? "Switch to Phone" : "Switch to Desktop"}
            </button>
          )}
        </div>
      </aside>

      <div className="app-shell">
        <header className="topbar">
          <div className="topbar-row">
            <div className="topbar-left">
              <button
                type="button"
                className="menu-toggle"
                onClick={() => setSidebarOpen((v) => !v)}
                aria-label="Toggle menu"
                aria-expanded={sidebarOpen}
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                  <line x1="3" y1="6" x2="21" y2="6" />
                  <line x1="3" y1="12" x2="21" y2="12" />
                  <line x1="3" y1="18" x2="21" y2="18" />
                </svg>
              </button>
              <h1
                className="topbar-title"
                title={
                  tab === "jobs"
                    ? "Jobs"
                    : tab === "voice-history"
                      ? "Voice Overlay History"
                      : tab === "phone-history"
                        ? "Phone Sessions"
                        : activeThread?.title || "Pixel"
                }
              >
                {tab === "jobs"
                  ? "Jobs"
                  : tab === "voice-history"
                    ? "Voice Overlay History"
                    : tab === "phone-history"
                      ? "Phone Sessions"
                      : activeThread?.title || "Pixel"}
              </h1>
            </div>
            <div className="topbar-right">
              <span
                className={`badge ${
                  (mode === "desktop" ? status === "Connected" : hostOnline === true)
                    ? "online"
                    : (mode === "desktop" ? status !== "Connected" : hostOnline === false)
                      ? "offline"
                      : ""
                }`}
              >
                {mode === "phone"
                  ? hostOnline === false
                    ? "Laptop Offline"
                    : hostOnline === true && status === "Connected to Relay"
                      ? "Connected"
                      : status
                  : status}
              </span>
              <button
                type="button"
                className="menu-toggle"
                onClick={handleNewChat}
                aria-label="New chat"
                title="New chat"
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                  <line x1="12" y1="5" x2="12" y2="19" />
                  <line x1="5" y1="12" x2="19" y2="12" />
                </svg>
              </button>
            </div>
          </div>
        </header>

      {mode === "phone" && !creds && (
        <form className="pair-panel" onSubmit={handlePair}>
          <input type="url" aria-label="Relay URL" value={relayUrl} onChange={(e) => setRelayUrl(e.target.value)} placeholder="Relay URL (https://...)" required />
          <input maxLength={8} aria-label="8-character pairing code" value={pairCode} onChange={(e) => setPairCode(e.target.value)} placeholder="8-char pairing code" required />
          <input aria-label="Device name" value={deviceName} onChange={(e) => setDeviceName(e.target.value)} placeholder="Device name" required />
          <input aria-label="End-to-end encryption key (optional)" value={e2eKey} onChange={(e) => setE2eKey(e.target.value)} placeholder="E2E Key (optional)" />
          <button type="submit">Pair Phone</button>
        </form>
      )}

      {tab === "chat" ? (
        <main className="main-area">
          {messages.length === 0 && (
            <div className="empty-state">
              <p className="empty-title">How can Pixel help?</p>
              <p className="empty-sub">Ask anything, attach a photo, or tap a suggestion below.</p>
              <div className="chips">
                {["What can you do?", "Check my inbox", "Run tests", "Summarize notes"].map((s) => (
                  <button
                    key={s}
                    type="button"
                    className="chip"
                    onClick={() => {
                      sendTextJob(s).catch((err) => pushMsg("meta", String(err)));
                    }}
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((m) => (
            <div key={m.id} className={m.kind === "meta" ? "meta" : `msg ${m.kind}`}>
              {m.kind === "assistant" ? (
                <div className="assistant-row">
                  <span className="assistant-mark" aria-hidden="true">
                    <svg viewBox="0 0 3 5" width="9" height="15" shapeRendering="crispEdges" fill="currentColor">
                      <path d="M0 0h2v1H0zM0 1h1v4H0zM2 1h1v1H2zM1 2h1v1H1z" />
                    </svg>
                  </span>
                  <div className="assistant-body">
                    <MarkdownText text={m.text} />
                    <div className="msg-actions">
                      <button
                        type="button"
                        className="msg-action-btn"
                        onClick={() => {
                          navigator.clipboard?.writeText(m.text);
                          setCopiedId(m.id);
                          setTimeout(() => setCopiedId((cur) => (cur === m.id ? null : cur)), 1400);
                        }}
                      >
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <rect x="9" y="9" width="13" height="13" rx="2" />
                          <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                        </svg>
                        <span>{copiedId === m.id ? "Copied" : "Copy"}</span>
                      </button>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="user-msg-body">
                  {m.imageUrl && (
                    <img
                      className="msg-photo"
                      src={m.imageUrl}
                      alt={m.imageName || "Uploaded photo"}
                      onError={(e) => {
                        e.currentTarget.style.display = "none";
                      }}
                    />
                  )}
                  {!m.imageUrl && m.imageName && (
                    <div className="msg-photo-fallback">{m.imageName}</div>
                  )}
                  {m.text && <span>{m.text}</span>}
                </div>
              )}
            </div>
          ))}
          {(desktopBusy ||
            Object.values(jobs).some(
              (j) => j.status === "queued" || j.status === "delivered" || j.status === "running",
            )) && (
            <div className="typing-bubble" aria-label="Pixel is thinking">
              <span className="typing-dot" />
              <span className="typing-dot" />
              <span className="typing-dot" />
            </div>
          )}
          <div ref={chatEndRef} />
          {Object.values(approvals)
            .filter((a) => {
              if (a.resolved) return false;
              const jobStatus = a.job_id ? jobs[a.job_id]?.status : undefined;
              return !jobStatus || (jobStatus !== "done" && jobStatus !== "failed" && jobStatus !== "expired");
            })
            .map((a) => {
              const summary = formatApprovalSummary(a.tool_name, a.args || {});
              return (
              <div key={a.request_id} className="approval">
                <div>
                  <strong>{summary.title}</strong>
                  {summary.detail && <div className="approval-detail">{summary.detail}</div>}
                  <details className="approval-tech">
                    <summary>Technical details ({a.tool_name})</summary>
                    <pre className="approval-args">{JSON.stringify(a.args, null, 2)}</pre>
                  </details>
                </div>
                <div className="approval-actions">
                  <button type="button" onClick={() => handleApproval(a.request_id, "approve")}>Approve</button>
                  <button type="button" className="btn-danger" onClick={() => handleApproval(a.request_id, "deny")}>Deny</button>
                  <input
                    aria-label="Edit approval arguments"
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
              );
            })}
        </main>
      ) : tab === "voice-history" ? (
        <main className="main-area">
          {voiceHistory.length === 0 ? (
            <div className="empty-state">
              <p className="empty-title">No voice overlay history yet</p>
              <p className="empty-sub">Start the separate overlay (npm run overlay) and say "Hey Pixel".</p>
            </div>
          ) : (
            voiceHistory.map((item, idx) => (
              <div key={idx} className={`msg ${item.role === "user" ? "user" : "assistant"}`}>
                {item.role === "assistant" ? <MarkdownText text={item.text} /> : item.text}
              </div>
            ))
          )}
        </main>
      ) : tab === "phone-history" ? (
        <main className="main-area">
          {phoneHistory.length === 0 ? (
            <div className="empty-state">
              <p className="empty-title">No phone session history yet</p>
              <p className="empty-sub">Messages sent from paired phones appear here.</p>
            </div>
          ) : selectedPhoneSession === null ? (
            (() => {
              const grouped: Record<string, RelayJob[]> = {};
              for (const j of phoneHistory) {
                const sid = j.device_id || "phone";
                (grouped[sid] ||= []).push(j);
              }
              return Object.entries(grouped).map(([sid, list]) => {
                const latest = list[0];
                const preview =
                  latest?.text ||
                  (latest?.audio_ref ? "[Voice]" : latest?.photo_ref ? "[Photo]" : "Session");
                return (
                  <button
                    key={sid}
                    type="button"
                    className="job-card"
                    style={{ textAlign: "left", color: "var(--text)" }}
                    onClick={() => setSelectedPhoneSession(sid)}
                  >
                    <div className="job-head">
                      <strong className="job-id">{sid}</strong>
                      <span className="job-meta-actions">
                        {list.length} {list.length === 1 ? "message" : "messages"} →
                      </span>
                    </div>
                    <div style={{ fontSize: 13, color: "var(--muted-text)" }}>
                      {[...preview].slice(0, 80).join("")}
                    </div>
                  </button>
                );
              });
            })()
          ) : (
            <>
              <div>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => setSelectedPhoneSession(null)}
                >
                  ← All Phone Sessions ({selectedPhoneSession})
                </button>
              </div>
              {phoneHistory
                .filter((j) => (j.device_id || "phone") === selectedPhoneSession)
                .slice()
                .reverse()
                .slice(-100)
                .map((j) => (
                  <Fragment key={j.job_id}>
                    <div className="msg user">
                      {j.text || (j.audio_ref ? "[Voice]" : j.photo_ref ? "[Photo]" : "[Job]")}
                    </div>
                    {j.result && (
                      <div className="msg assistant">
                        <div className="assistant-row">
                          <span className="assistant-mark" aria-hidden="true">
                            <svg viewBox="0 0 3 5" width="9" height="15" shapeRendering="crispEdges" fill="currentColor">
                              <path d="M0 0h2v1H0zM0 1h1v4H0zM2 1h1v1H2zM1 2h1v1H1z" />
                            </svg>
                          </span>
                          <div className="assistant-body">
                            <MarkdownText text={j.result} />
                          </div>
                        </div>
                      </div>
                    )}
                    {j.error && <div className="meta">Error: {j.error}</div>}
                  </Fragment>
                ))}
            </>
          )}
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
                    pushMsg("meta", `Cleared ${count} pending ${count === 1 ? "job" : "jobs"}.`);
                  } catch (err) {
                    pushMsg("meta", String(err));
                  }
                }}
              >
                Clear Queued / Running
              </button>
            </div>
          )}
          {Object.values(jobs).reverse().slice(0, 100).map((j) => (
            <div key={j.job_id} className="job-card">
              <div className="job-head">
                <span className="job-id">{j.job_id}</span>
                <span className="job-meta-actions">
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
                {j.text
                  ? j.text.startsWith("e2ee:v1:")
                    ? "[Encrypted prompt]"
                    : j.text
                  : j.audio_ref
                    ? "[Voice attachment]"
                    : j.photo_ref
                      ? "[Photo attachment]"
                      : "[Job]"}
              </div>
              {j.result && (
                <div className="meta job-result">
                  {j.result.startsWith("e2ee:v1:") ? "[Encrypted reply]" : j.result}
                </div>
              )}
              {j.error && <div className="meta job-result">{j.error}</div>}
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

      {recording && (
        <div className="voice-overlay" role="dialog" aria-label="Voice input">
          <div className="voice-header">
            <span className="voice-dot" />
            <span>Listening</span>
            <span className="voice-timer">
              {Math.floor(recordSecs / 60)}:{String(recordSecs % 60).padStart(2, "0")}
            </span>
          </div>
          <div className="voice-wave" aria-hidden="true">
            {voiceBars.map((level, idx) => (
              <span
                key={idx}
                className="voice-bar"
                style={{ transform: `scaleY(${level})` }}
              />
            ))}
          </div>
          <div className="voice-caption">
            {pendingPhoto && <div style={{ color: "#F5B742", fontSize: 13, marginBottom: 6 }}>+ Photo attached: {pendingPhoto.file.name}</div>}
            {caption || "Speak clearly, then tap Stop & Send or × to cancel."}
          </div>
          <div className="voice-controls">
            <button
              type="button"
              className="voice-cancel-btn"
              onClick={() => toggleTapToTalk(true)}
              aria-label="Cancel recording"
              title="Cancel"
            >
              ×
            </button>
            <button
              type="button"
              className="voice-send-btn"
              onClick={() => toggleTapToTalk(false)}
              aria-label="Stop and send"
            >
              Stop &amp; Send
            </button>
          </div>
        </div>
      )}
      <div className="composer-wrap">
        <form className="composer" onSubmit={handleSubmit}>
          {pendingPhoto && (
            <div className="composer-attachments">
              <div className="attachment-thumb-box">
                <img
                  className="attachment-thumb"
                  src={pendingPhoto.previewUrl}
                  alt={pendingPhoto.file.name}
                  onError={() => {
                    URL.revokeObjectURL(pendingPhoto.previewUrl);
                    setPendingPhoto(null);
                    pushMsg("meta", "Could not preview selected image.");
                  }}
                />
                <button
                  type="button"
                  className="attachment-remove"
                  aria-label="Remove attachment"
                  onClick={() => {
                    URL.revokeObjectURL(pendingPhoto.previewUrl);
                    setPendingPhoto(null);
                  }}
                >
                  ×
                </button>
              </div>
            </div>
          )}
          <div className="composer-row">
            <textarea
            ref={inputRef}
            className="composer-input"
            rows={1}
            value={input}
            onChange={(e) => {
              setInput(e.target.value);
              e.target.style.height = "auto";
              e.target.style.height = `${Math.min(e.target.scrollHeight, 120)}px`;
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSubmit();
              }
            }}
            placeholder="Send message..."
            autoComplete="off"
          />
          {(mode === "desktop" || (mode === "phone" && creds)) && (
            <>
              <button
                type="button"
                className={`btn-icon ${recording ? "btn-recording" : "btn-secondary"}`}
                onClick={() => toggleTapToTalk(false)}
                title="Tap to talk"
                aria-label="Voice message"
              >
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <rect x="9" y="2" width="6" height="11" rx="3" />
                  <path d="M5 10a7 7 0 0 0 14 0" />
                  <line x1="12" y1="17" x2="12" y2="22" />
                </svg>
              </button>
              <button
                type="button"
                className="btn-icon btn-secondary"
                onClick={() => photoInputRef.current?.click()}
                title="Camera / gallery"
                aria-label="Attach photo"
              >
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                  <line x1="12" y1="5" x2="12" y2="19" />
                  <line x1="5" y1="12" x2="19" y2="12" />
                </svg>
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
          {(desktopBusy ||
            Object.values(jobs).some(
              (j) => j.status === "queued" || j.status === "delivered" || j.status === "running",
            )) ? (
            <button
              type="button"
              className="btn-icon btn-danger"
              onClick={handleCancelTask}
              aria-label="Stop"
              title="Stop ongoing task"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor">
                <rect x="5" y="5" width="14" height="14" rx="2" />
              </svg>
            </button>
          ) : (
            <button type="submit" className="btn-icon" aria-label="Send" title="Send">
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round">
                <line x1="12" y1="19" x2="12" y2="5" />
                <polyline points="5 12 12 5 19 12" />
              </svg>
            </button>
          )}
          </div>
        </form>
      </div>
      </div>
    </div>
  );
}
