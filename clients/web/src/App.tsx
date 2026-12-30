import { Fragment, useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  Brain,
  Briefcase,
  Code2,
  Copy,
  Gamepad2,
  Globe,
  Menu,
  MessageSquare,
  Mic,
  MonitorSmartphone,
  Paperclip,
  Plus,
  Smartphone,
  Square,
  Trash2,
  Volume2,
} from "lucide-react";
import { decryptText, encryptText } from "./e2ee";
import { MarkdownText } from "./markdown";
import { ArcheryGame } from "./ArcheryGame";
import AILoadingState, { type AgentStep } from "@/components/kokonutui/ai-loading";
import AITextLoading from "@/components/kokonutui/ai-text-loading";
import AIToolApproval, { type ToolCall } from "@/components/kokonutui/ai-tool-approval";
import AIDiffReview, { type DiffLine, type FileChange } from "@/components/kokonutui/ai-diff-review";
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

function parseUnifiedDiffToFileChanges(diffText: string, fallbackPath = "changes.diff"): FileChange[] {
  const files: FileChange[] = [];
  let cur: FileChange | null = null;
  let curHunk: { start: number; lines: DiffLine[] } | null = null;

  for (const line of diffText.split(/\r?\n/)) {
    if (
      line.startsWith("diff --git ") ||
      line.startsWith("index ") ||
      line.startsWith("new file mode ") ||
      line.startsWith("deleted file mode ") ||
      line.startsWith("similarity index ") ||
      line.startsWith("rename from ") ||
      line.startsWith("rename to ") ||
      line.startsWith("--- ") ||
      line.startsWith("===")
    ) {
      continue;
    }
    if (line.startsWith("+++ ")) {
      const rawPath = line.slice(4).replace(/^b\//, "").trim();
      cur = { path: rawPath || fallbackPath, hunks: [] };
      files.push(cur);
      curHunk = null;
      continue;
    }
    const hunkMatch = line.match(/^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
    if (hunkMatch) {
      if (!cur) {
        cur = { path: fallbackPath, hunks: [] };
        files.push(cur);
      }
      curHunk = { start: Number(hunkMatch[1]) || 1, lines: [] };
      cur.hunks.push(curHunk);
      continue;
    }
    if (!curHunk) {
      if (!line.startsWith("+") && !line.startsWith("-")) continue;
      if (!cur) {
        cur = { path: fallbackPath, hunks: [] };
        files.push(cur);
      }
      curHunk = { start: 1, lines: [] };
      cur.hunks.push(curHunk);
    }
    if (line.startsWith("+")) {
      curHunk.lines.push({ type: "add", text: line.slice(1) });
    } else if (line.startsWith("-")) {
      curHunk.lines.push({ type: "remove", text: line.slice(1) });
    } else {
      curHunk.lines.push({ type: "context", text: line.startsWith(" ") ? line.slice(1) : line });
    }
  }
  return files.filter((f) =>
    f.hunks.some((h) => h.lines.some((l) => l.type === "add" || l.type === "remove")),
  );
}

function toToolInput(args: Record<string, unknown> = {}): string | Record<string, string | number | boolean> {
  if (typeof args.command === "string") return args.command;
  const out: Record<string, string | number | boolean> = {};
  if (typeof args.summary === "string" && args.summary.trim()) {
    out.task = args.summary.trim();
  }
  if (Array.isArray(args.files_changed) && args.files_changed.length > 0) {
    out.files = args.files_changed.map(String).join(", ");
  }
  if (typeof args.insertions === "number" || typeof args.deletions === "number") {
    out.changes = `+${Number(args.insertions || 0)} -${Number(args.deletions || 0)}`;
  }
  for (const [k, v] of Object.entries(args)) {
    if (["task_id", "request_id", "job_id", "diff", "old_text", "new_text", "summary", "files_changed", "insertions", "deletions"].includes(k)) {
      continue;
    }
    if (typeof v === "string" || typeof v === "number" || typeof v === "boolean") {
      out[k] = v;
    } else if (v !== undefined) {
      out[k] = JSON.stringify(v);
    }
  }
  return Object.keys(out).length > 0 ? out : "Review proposed changes below.";
}

function approvalToFileChanges(a: ApprovalItem): FileChange[] {
  const diffText = typeof a.args?.diff === "string" ? a.args.diff : "";
  if (diffText) {
    return parseUnifiedDiffToFileChanges(
      diffText,
      typeof a.args?.path === "string" ? a.args.path : "changes.diff",
    );
  }
  if (
    a.tool_name === "fs_patch" &&
    typeof a.args?.old_text === "string" &&
    typeof a.args?.new_text === "string"
  ) {
    const filePath = typeof a.args?.path === "string" ? a.args.path : "file";
    const lines: DiffLine[] = [
      ...a.args.old_text.split(/\r?\n/).map((text) => ({ type: "remove" as const, text })),
      ...a.args.new_text.split(/\r?\n/).map((text) => ({ type: "add" as const, text })),
    ];
    return lines.length > 0 ? [{ path: filePath, hunks: [{ start: 1, lines }] }] : [];
  }
  return [];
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
    case "fs_patch":
      return {
        title: `Edit ${str("path") || "file"}`,
        detail: str("diff") || undefined,
      };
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
function RpsIcon({ move, size = 34 }: { move: "rock" | "paper" | "scissors"; size?: number }) {
  if (move === "rock") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <polygon points="8 4 16 4 21 10 19 19 6 20 3 12" />
        <polyline points="8 4 10 11 16 4" />
        <polyline points="3 12 10 11 19 19" />
        <line x1="10" y1="11" x2="21" y2="10" />
      </svg>
    );
  }
  if (move === "paper") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M7 11V4.5a1.5 1.5 0 0 1 3 0V11" />
        <path d="M10 11V3.5a1.5 1.5 0 0 1 3 0V11" />
        <path d="M13 11V4.5a1.5 1.5 0 0 1 3 0V12" />
        <path d="M16 12V7.5a1.5 1.5 0 0 1 3 0V15a6 6 0 0 1-6 6h-2a6 6 0 0 1-5.4-3.4L4.2 14a1.5 1.5 0 0 1 2.6-1.5L7 13" />
      </svg>
    );
  }
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="6.5" cy="17.5" r="2.5" />
      <circle cx="17.5" cy="17.5" r="2.5" />
      <path d="M8.5 15.5 18 4" />
      <path d="M15.5 15.5 6 4" />
    </svg>
  );
}

function GameCardPreview({ id }: { id: "tictactoe" | "connect4" | "rps" | "archery" }) {
  if (id === "archery") {
    return (
      <div className="preview-archery" aria-hidden="true">
        <svg width="64" height="64" viewBox="0 0 64 64">
          <circle cx="32" cy="32" r="24" fill="#141414" />
          <circle cx="32" cy="32" r="17" fill="#F5B742" />
          <circle cx="32" cy="32" r="10" fill="#9ef09a" />
          <circle cx="32" cy="32" r="4" fill="#D93B1F" />
          <line x1="8" y1="52" x2="31" y2="33" stroke="#FFFFFF" strokeWidth="2.5" strokeLinecap="round" />
          <polygon points="33,31 26,33 29,37" fill="#FFFFFF" />
        </svg>
      </div>
    );
  }
  if (id === "tictactoe") {
    const marks = ["X", " ", "O", " ", "X", " ", "O", " ", "X"];
    return (
      <div className="preview-ttt" aria-hidden="true">
        {marks.map((m, i) => (
          <span key={i} className={m === "X" ? "x" : m === "O" ? "o" : ""}>
            {m === " " ? "" : m}
          </span>
        ))}
      </div>
    );
  }
  if (id === "connect4") {
    const slots = [
      " ", " ", " ", " ", " ",
      " ", " ", "O", " ", " ",
      " ", "X", "O", "X", " ",
      "X", "O", "X", "O", " ",
    ];
    return (
      <div className="preview-c4" aria-hidden="true">
        {slots.map((s, i) => (
          <span key={i} className={s === "X" ? "x" : s === "O" ? "o" : ""} />
        ))}
      </div>
    );
  }
  return (
    <div className="preview-rps" aria-hidden="true">
      <span className="rps-chip"><RpsIcon move="rock" size={22} /></span>
      <span className="rps-chip accent"><RpsIcon move="paper" size={22} /></span>
      <span className="rps-chip"><RpsIcon move="scissors" size={22} /></span>
    </div>
  );
}

  const [tab, setTab] = useState<"chat" | "jobs" | "voice-history" | "phone-history" | "games">("chat");
  const [hoverCol, setHoverCol] = useState<number | null>(null);
  const [activeGame, setActiveGame] = useState<"tictactoe" | "connect4" | "rps" | "archery" | null>(null);
  const [gameBoard, setGameBoard] = useState<string[]>(Array(9).fill(" "));
  const [gameWinner, setGameWinner] = useState<string | null>(null);
  const [rpsInfo, setRpsInfo] = useState<{ user?: string; pixel?: string; round?: number }>({});
  const [newC4Cells, setNewC4Cells] = useState<number[]>([]);
  const [winCells, setWinCells] = useState<number[]>([]);
  const [gameBusy, setGameBusy] = useState(false);
  const [gameScore, setGameScore] = useState<{ x: number; o: number; d: number }>({ x: 0, o: 0, d: 0 });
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
  const [agentSteps, setAgentSteps] = useState<AgentStep[]>([]);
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
  const mainAreaRef = useRef<HTMLElement | null>(null);
  const pendingApprovalMsgsRef = useRef<string[]>([]);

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
    const el = mainAreaRef.current;
    if (!el) return;
    requestAnimationFrame(() => {
      window.scrollTo(0, 0);
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    });
  }, [messages.length, Object.keys(approvals).length, agentSteps.length, tab]);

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
        } else if (frame.type === "tool_call") {
          setAgentSteps((prev) => [
            ...prev.map((s) => (s.status === "running" ? { ...s, status: "done" as const } : s)),
            { id: makeId("step"), label: `Running ${frame.name}`, status: "running" },
          ]);
        } else if (frame.type === "approval_request") {
          setApprovals((prev) => ({ ...prev, [frame.request_id]: frame }));
          window.pixelDesktop?.notifyApproval?.(frame);
        } else if (frame.type === "done") {
          setDesktopBusy(false);
          setAgentSteps((prev) => prev.map((s) => (s.status === "running" ? { ...s, status: "done" as const } : s)));
        } else if (frame.type === "cancelled") {
          setDesktopBusy(false);
          setAgentSteps((prev) => prev.map((s) => (s.status === "running" ? { ...s, status: "error" as const } : s)));
          pushMsg("meta", "Cancelled.");
        } else if (frame.type === "error") {
          setDesktopBusy(false);
          setAgentSteps((prev) => prev.map((s) => (s.status === "running" ? { ...s, status: "error" as const } : s)));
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
        while (pendingApprovalMsgsRef.current.length > 0) {
          const queued = pendingApprovalMsgsRef.current.shift();
          if (queued) ws.send(queued);
        }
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
          setAgentSteps((prev) => [
            ...prev.map((s) => (s.status === "running" ? { ...s, status: "done" as const } : s)),
            { id: makeId("step"), label: `Running ${payload.name}`, status: "running" },
          ]);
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
      setAgentSteps([]);
      pushMsg("user", shownText, { imageUrl: display?.imageUrl, imageName: display?.imageName });
      wsRef.current.send(JSON.stringify({ type: "message", text, session_id: sessionIdRef.current }));
      return;
    }
    if (!creds) return;
    const jobId = `${activeThreadId}__${makeId("job")}`;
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

  async function getLocalGateway(): Promise<{ base: string; token: string }> {
    const base = window.pixelDesktop ? await window.pixelDesktop.getGatewayUrl() : location.origin;
    const token = window.pixelDesktop ? await window.pixelDesktop.getLocalToken() : "";
    return { base: base.replace(/\/$/, ""), token };
  }

  async function refreshGames(game: "tictactoe" | "connect4" | "rps" | "archery" | null = activeGame) {
    if (mode !== "desktop" || !game || game === "archery") return;
    try {
      const { base, token } = await getLocalGateway();
      const resp = await fetch(`${base}/local/games/${game}`, {
        headers: token ? { "x-pixel-token": token } : {},
      });
      if (!resp.ok) return;
      const data = await resp.json();
      setGameBoard(Array.isArray(data.board) ? data.board : []);
      setNewC4Cells([]);
      setWinCells(Array.isArray(data.winning_cells) ? data.winning_cells : []);
      setGameWinner(data.winner ?? null);
      setRpsInfo({ user: data.last_user ?? undefined, pixel: data.last_pixel ?? undefined });
    } catch {}
  }

  async function playGameMove(move: string) {
    if (!activeGame || gameBusy || (activeGame !== "rps" && gameWinner)) return;
    setGameBusy(true);
    try {
      const { base, token } = await getLocalGateway();
      const resp = await fetch(`${base}/local/games/${activeGame}/move`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { "x-pixel-token": token } : {}),
        },
        body: JSON.stringify({ move }),
      });
      if (!resp.ok) return;
      const data = await resp.json();
      const finalBoard: string[] = Array.isArray(data.board) ? data.board : [];
      const w = data.winner ?? null;
      const wCells: number[] = Array.isArray(data.winning_cells) ? data.winning_cells : [];

      if (activeGame === "rps") {
        setRpsInfo((prev) => ({
          user: data.last_user,
          pixel: data.last_pixel,
          round: (prev.round || 0) + 1,
        }));
        setGameWinner(w);
        if (w === "X") setGameScore((s) => ({ ...s, x: s.x + 1 }));
        else if (w === "O") setGameScore((s) => ({ ...s, o: s.o + 1 }));
        else if (w === "draw") setGameScore((s) => ({ ...s, d: s.d + 1 }));
        return;
      }

      const userMoves: number[] = [];
      const pixelMoves: number[] = [];
      for (let i = 0; i < finalBoard.length; i++) {
        if ((gameBoard[i] ?? " ") === " " && finalBoard[i] !== " ") {
          if (finalBoard[i] === "X") userMoves.push(i);
          else pixelMoves.push(i);
        }
      }

      if (userMoves.length > 0 && pixelMoves.length > 0) {
        const midBoard = [...finalBoard];
        for (const pi of pixelMoves) midBoard[pi] = " ";
        setNewC4Cells(userMoves);
        setGameBoard(midBoard);
        await new Promise((r) => setTimeout(r, activeGame === "connect4" ? 360 : 220));
      }

      setNewC4Cells(pixelMoves.length > 0 ? pixelMoves : userMoves);
      setGameBoard(finalBoard);
      if (wCells.length > 0 && activeGame === "connect4") {
        await new Promise((r) => setTimeout(r, 340));
        setNewC4Cells([]);
      }
      setWinCells(wCells);
      setGameWinner(w);
      if (w === "X") setGameScore((s) => ({ ...s, x: s.x + 1 }));
      else if (w === "O") setGameScore((s) => ({ ...s, o: s.o + 1 }));
      else if (w === "draw") setGameScore((s) => ({ ...s, d: s.d + 1 }));
    } finally {
      setGameBusy(false);
    }
  }

  async function resetGame(game: "tictactoe" | "connect4" | "rps" | "archery" | null = activeGame) {
    if (!game || game === "archery") return;
    setGameBusy(true);
    try {
      const { base, token } = await getLocalGateway();
      const resp = await fetch(`${base}/local/games/${game}/reset`, {
        method: "POST",
        headers: token ? { "x-pixel-token": token } : {},
      });
      if (!resp.ok) return;
      const data = await resp.json();
      setGameBoard(Array.isArray(data.board) ? data.board : []);
      setNewC4Cells([]);
      setWinCells([]);
      setGameWinner(data.winner ?? null);
      setRpsInfo({});
    } finally {
      setGameBusy(false);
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
    resolvedAprsRef.current.add(requestId);
    localStorage.setItem(RESOLVED_APR_KEY, JSON.stringify([...resolvedAprsRef.current].slice(-100)));
    setApprovals((prev) => ({
      ...prev,
      [requestId]: { ...prev[requestId], resolved: true },
    }));
    const payload =
      mode === "desktop"
        ? JSON.stringify({ type: "approval_response", request_id: requestId, reply })
        : JSON.stringify({
            type: "approval_response",
            payload: { request_id: requestId, decision: reply },
          });
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(payload);
    } else if (mode === "phone") {
      pendingApprovalMsgsRef.current.push(payload);
    } else {
      pushMsg("meta", "Desktop socket is reconnecting — please retry.");
    }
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
    <div className={`workspace ${window.pixelDesktop ? "is-desktop" : ""}`}>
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
            aria-label="Collapse sidebar"
          >
            <Menu size={17} strokeWidth={2} />
          </button>
        </div>

        <button type="button" className="new-chat-btn" onClick={handleNewChat}>
          <Plus size={15} strokeWidth={2.4} />
          <span>New Chat</span>
        </button>

        <div className="sidebar-nav">
          {mode === "phone" && (
            <button
              type="button"
              className={`tray-btn ${tab === "jobs" ? "active" : ""}`}
              onClick={() => {
                setTab(tab === "jobs" ? "chat" : "jobs");
                if (window.innerWidth < 768) setSidebarOpen(false);
              }}
            >
              <Briefcase size={15} strokeWidth={1.9} />
              <span>Jobs</span>
              <span className="tray-count">{new Intl.NumberFormat().format(Object.keys(jobs).length)}</span>
            </button>
          )}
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
                <Volume2 size={15} strokeWidth={1.9} />
                <span>Voice History</span>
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
                <Smartphone size={15} strokeWidth={1.9} />
                <span>Phone Sessions</span>
              </button>
              <button
                type="button"
                className={`tray-btn ${tab === "games" ? "active" : ""}`}
                onClick={() => {
                  const next = tab === "games" ? "chat" : "games";
                  setTab(next);
                  setActiveGame(null);
                  if (window.innerWidth < 768) setSidebarOpen(false);
                }}
              >
                <Gamepad2 size={15} strokeWidth={1.9} />
                <span>Games</span>
              </button>
            </>
          )}
        </div>

        <div className="sidebar-section-label">Chats</div>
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
              <button
                type="button"
                className="history-del"
                aria-label={`Delete ${t.title}`}
                onClick={() => {
                  setThreads((prev) => {
                    const remaining = prev.filter((x) => x.id !== t.id);
                    const next =
                      remaining.length > 0
                        ? remaining
                        : [{ id: makeId("t"), title: "New chat", updatedAt: Date.now(), messages: [] }];
                    localStorage.setItem(THREADS_KEY, JSON.stringify(next));
                    if (activeThreadId === t.id && next[0]) setActiveThreadId(next[0].id);
                    return next;
                  });
                }}
              >
                <Trash2 size={13} strokeWidth={1.9} />
              </button>
            </div>
          ))}
        </div>

        <div className="sidebar-footer">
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
                className="menu-toggle menu-toggle-sidebar"
                onClick={() => setSidebarOpen((v) => !v)}
                aria-label="Toggle menu"
                aria-expanded={sidebarOpen}
              >
                <Menu size={17} strokeWidth={2} />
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
                        : tab === "games"
                          ? "Games"
                          : activeThread?.title || "Pixel"
                }
              >
                {tab === "jobs"
                  ? "Jobs"
                  : tab === "voice-history"
                    ? "Voice Overlay History"
                    : tab === "phone-history"
                      ? "Phone Sessions"
                      : tab === "games"
                        ? "Games"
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
                <Plus size={17} strokeWidth={2} />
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
        <main className="main-area" ref={mainAreaRef}>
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
                        <Copy size={12} strokeWidth={2} />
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
            <div
              className="flex w-full max-w-xl items-start justify-between gap-3 self-start rounded-xl border border-white/10 bg-[#1f1f23] px-3.5 py-2.5"
              aria-label="Pixel is thinking"
            >
              <div className="min-w-0 flex-1">
                {agentSteps.length > 0 ? (
                  <AILoadingState
                    steps={agentSteps}
                    collapseWhenDone={false}
                    className="!mx-0 !w-full !max-w-none [&_button]:!px-0 [&_button]:!py-0.5"
                  />
                ) : (
                  <span className="text-xs font-medium text-[#ececef]">Working on your request</span>
                )}
              </div>
              <AITextLoading
                texts={["Thinking...", "Working on it...", "Almost there..."]}
                showElapsed
                className="ml-auto shrink-0 pt-1 !justify-end !gap-1.5 !text-xs !font-medium !text-[#8e8e93] [&>span:last-child]:!text-xs [&>span:last-child]:!text-[#8e8e93]"
              />
            </div>
          )}
          {(() => {
            const pendingApprovals = Object.values(approvals).filter((a) => {
              if (a.resolved) return false;
              const jobStatus = a.job_id ? jobs[a.job_id]?.status : undefined;
              return !jobStatus || (jobStatus !== "done" && jobStatus !== "failed" && jobStatus !== "expired");
            });
            if (pendingApprovals.length === 0) return null;
            const diffApprovals: Array<{ approval: ApprovalItem; files: FileChange[] }> = [];
            const toolApprovals: ApprovalItem[] = [];
            for (const a of pendingApprovals) {
              const files = approvalToFileChanges(a);
              if (files.length > 0) {
                diffApprovals.push({ approval: a, files });
              } else {
                toolApprovals.push(a);
              }
            }
            const calls: ToolCall[] = toolApprovals.map((a) => {
              const summary = formatApprovalSummary(a.tool_name, a.args || {});
              return {
                id: a.request_id,
                tool: a.tool_name,
                title: summary.title,
                input: toToolInput(a.args || {}),
                reason: summary.detail,
                destructive: a.tool_name === "fs_delete",
                state: "approval-requested",
              };
            });
            return (
              <div className="flex flex-col gap-3">
                {diffApprovals.map(({ approval: a, files }) => (
                  <AIDiffReview
                    key={`diff-${a.request_id}`}
                    files={files}
                    onDecision={(_path, decision) => {
                      if (decision === "accepted") handleApproval(a.request_id, "approve");
                      else if (decision === "rejected") handleApproval(a.request_id, "deny");
                    }}
                  />
                ))}
                {calls.length > 0 && (
                  <AIToolApproval
                    calls={calls}
                    onRespond={(id, approved) => handleApproval(id, approved ? "approve" : "deny")}
                  />
                )}
              </div>
            );
          })()}
        </main>
      ) : tab === "games" ? (
        <main className="main-area">
          {activeGame === null ? (
            <div className="games-lobby">
              <div className="games-lobby-head">
                <h2 className="games-lobby-title">Choose a game</h2>
                <p className="games-lobby-sub">Play turn-based games against Pixel</p>
              </div>
              <div className="games-grid">
                {(
                  [
                    {
                      id: "tictactoe" as const,
                      name: "Tic Tac Toe",
                      desc: "Classic 3×3 grid against optimal minimax",
                      badge: "3×3",
                    },
                    {
                      id: "connect4" as const,
                      name: "Connect Four",
                      desc: "Drop discs and align four in a row",
                      badge: "6×7",
                    },
                    {
                      id: "rps" as const,
                      name: "Rock Paper Scissors",
                      desc: "Quick head-to-head rounds with Pixel",
                      badge: "1v1",
                    },
                    {
                      id: "archery" as const,
                      name: "Archery 2D",
                      desc: "2D bow physics with wind vs Medium / Hard bot",
                      badge: "2D",
                    },
                  ]
                ).map((g) => (
                  <button
                    key={g.id}
                    type="button"
                    className="game-choice-card"
                    onClick={() => {
                      setActiveGame(g.id);
                      setGameScore({ x: 0, o: 0, d: 0 });
                      setRpsInfo({});
                      setWinCells([]);
                      setNewC4Cells([]);
                      setGameWinner(null);
                      setGameBoard(
                        g.id === "tictactoe"
                          ? Array(9).fill(" ")
                          : g.id === "connect4"
                            ? Array(42).fill(" ")
                            : [],
                      );
                      resetGame(g.id);
                    }}
                  >
                    <div className="game-choice-preview">
                      <GameCardPreview id={g.id} />
                    </div>
                    <div className="game-choice-top">
                      <strong className="game-choice-name">{g.name}</strong>
                      <span className="game-choice-play">Play →</span>
                    </div>
                    <span className="game-choice-desc">{g.desc}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : activeGame === "archery" ? (
            <ArcheryGame onBack={() => setActiveGame(null)} />
          ) : (
            <div className="game-panel">
              <div className="game-nav">
                <button
                  type="button"
                  className="btn-secondary game-back"
                  onClick={() => setActiveGame(null)}
                >
                  ← All Games
                </button>
                <button
                  type="button"
                  className={gameWinner && activeGame !== "rps" ? "btn-play-again" : ""}
                  onClick={() => resetGame(activeGame)}
                  disabled={gameBusy}
                >
                  {gameWinner && activeGame !== "rps" ? "Play Again" : "New Game"}
                </button>
              </div>
              <div className="game-head">
                <h2 className="game-title">
                  {activeGame === "tictactoe"
                    ? "Tic Tac Toe"
                    : activeGame === "connect4"
                      ? "Connect Four"
                      : "Rock Paper Scissors"}
                </h2>
                <span
                  className={`game-status-pill ${
                    gameWinner === "X" ? "win" : gameWinner === "O" ? "lose" : ""
                  }`}
                >
                  {gameWinner === "X"
                    ? "You win"
                    : gameWinner === "O"
                      ? "Pixel wins"
                      : gameWinner === "draw"
                        ? "Draw"
                        : activeGame === "rps"
                          ? "Pick a move"
                          : "Your turn (X)"}
                </span>
              </div>
              <div className="ttt-score">
                <span className="score-pill you">You · {gameScore.x}</span>
                <span className="score-pill">Draws · {gameScore.d}</span>
                <span className="score-pill pixel">Pixel · {gameScore.o}</span>
              </div>
              <div className="game-stage">
                {activeGame === "tictactoe" && (
                  <div className="ttt-grid" role="grid" aria-label="Tic Tac Toe board">
                    {gameBoard.map((cell, idx) => (
                      <button
                        key={idx}
                        type="button"
                        className={`ttt-cell ${cell === "X" ? "x" : cell === "O" ? "o" : "empty"} ${
                          winCells.includes(idx) ? "win-cell" : ""
                        }`}
                        disabled={gameBusy || Boolean(gameWinner) || cell !== " "}
                        aria-label={`Square ${idx}, ${cell === " " ? "empty" : cell}`}
                        onClick={() => playGameMove(String(idx))}
                      >
                        <span className="ttt-mark">{cell === " " ? "" : cell}</span>
                        {cell === " " && !gameWinner && <span className="ttt-ghost" aria-hidden="true">X</span>}
                      </button>
                    ))}
                  </div>
                )}
                {activeGame === "connect4" && (
                  <div className="c4-stage" onMouseLeave={() => setHoverCol(null)}>
                    <div className="c4-drop-bar" aria-hidden="true">
                      {Array.from({ length: 7 }, (_, col) => (
                        <span
                          key={col}
                          className={`c4-drop-disc ${
                            hoverCol === col && !gameWinner && gameBoard[col] === " " ? "show" : ""
                          }`}
                        />
                      ))}
                    </div>
                    <div className="c4-grid" role="grid" aria-label="Connect Four board">
                      {gameBoard.map((cell, idx) => {
                        const col = idx % 7;
                        const row = Math.floor(idx / 7);
                        const isNew = newC4Cells.includes(idx);
                        return (
                          <button
                            key={isNew ? `${idx}-${gameBoard.filter((c) => c !== " ").length}` : idx}
                            type="button"
                            style={isNew ? ({ "--drop-rows": row + 1 } as React.CSSProperties) : undefined}
                            className={`c4-cell ${cell === "X" ? "x" : cell === "O" ? "o" : ""} ${
                              isNew ? "dropping" : ""
                            } ${winCells.includes(idx) ? "win-cell" : ""} ${
                              hoverCol === col && !gameWinner && gameBoard[col] === " " ? "col-hover" : ""
                            }`}
                            disabled={gameBusy || Boolean(gameWinner) || gameBoard[col] !== " "}
                            aria-label={`Column ${col + 1}, ${cell === " " ? "empty" : cell}`}
                            onMouseEnter={() => setHoverCol(col)}
                            onClick={() => playGameMove(String(col))}
                          />
                        );
                      })}
                    </div>
                  </div>
                )}
                {gameWinner && activeGame !== "rps" && (
                  <div className="game-over-overlay" role="dialog" aria-label="Game result">
                    <div className="game-over-card">
                      <h3 className="game-over-title">
                        {gameWinner === "X" ? "You win" : gameWinner === "O" ? "Pixel wins" : "Draw"}
                      </h3>
                      <p className="game-over-sub">
                        You {gameScore.x} · Draws {gameScore.d} · Pixel {gameScore.o}
                      </p>
                      <div className="game-over-actions">
                        <button type="button" className="btn-secondary" onClick={() => setActiveGame(null)}>
                          Back
                        </button>
                        <button type="button" className="btn-play-again" onClick={() => resetGame(activeGame)}>
                          Play Again
                        </button>
                      </div>
                    </div>
                  </div>
                )}
              </div>
              {activeGame === "rps" && (
                <div className="rps-wrap">
                  <div className="rps-arena">
                    <div className={`rps-fighter ${gameWinner === "X" ? "winner" : ""}`}>
                      <span className="rps-who">You</span>
                      <div className="rps-avatar">
                        {rpsInfo.user ? (
                          <div key={`u-${rpsInfo.round || 0}`} className="rps-reel">
                            {(["rock", "paper", "scissors", "rock", "paper", "scissors", rpsInfo.user] as const).map(
                              (mv, i) => (
                                <span key={i} className="rps-reel-item">
                                  <RpsIcon move={mv as "rock" | "paper" | "scissors"} size={36} />
                                </span>
                              ),
                            )}
                          </div>
                        ) : (
                          <span className="rps-q">?</span>
                        )}
                      </div>
                      <span className="rps-pick-label">{rpsInfo.user || "Ready"}</span>
                    </div>
                    <span className="rps-vs-badge">VS</span>
                    <div className={`rps-fighter ${gameWinner === "O" ? "winner" : ""}`}>
                      <span className="rps-who">Pixel</span>
                      <div className="rps-avatar pixel">
                        {rpsInfo.pixel ? (
                          <div key={`p-${rpsInfo.round || 0}`} className="rps-reel rps-reel-slow">
                            {(["scissors", "rock", "paper", "scissors", "rock", "paper", rpsInfo.pixel] as const).map(
                              (mv, i) => (
                                <span key={i} className="rps-reel-item">
                                  <RpsIcon move={mv as "rock" | "paper" | "scissors"} size={36} />
                                </span>
                              ),
                            )}
                          </div>
                        ) : (
                          <span className="rps-q">?</span>
                        )}
                      </div>
                      <span className="rps-pick-label">{rpsInfo.pixel || "Waiting"}</span>
                    </div>
                  </div>
                  <div className="rps-btns">
                    {(["rock", "paper", "scissors"] as const).map((mv) => (
                      <button
                        key={mv}
                        type="button"
                        className={`rps-btn ${rpsInfo.user === mv ? "picked" : ""}`}
                        disabled={gameBusy}
                        onClick={() => playGameMove(mv)}
                      >
                        <RpsIcon move={mv} size={28} />
                        <span>{mv[0].toUpperCase() + mv.slice(1)}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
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
      {tab === "chat" && (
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
              placeholder="Ask anything..."
              autoComplete="off"
            />
          </div>
          <div className="composer-footer">
            <div className="composer-chips">
              <button
                type="button"
                className="composer-chip"
                title="Web search"
                aria-label="Web search"
                onClick={() => {
                  setInput("Search the web for ");
                  inputRef.current?.focus();
                }}
              >
                <Globe size={14} strokeWidth={1.9} />
                <span>Web search</span>
              </button>
              <button
                type="button"
                className="composer-chip"
                title="Code"
                aria-label="Code"
                onClick={() => {
                  setInput("Help me code ");
                  inputRef.current?.focus();
                }}
              >
                <Code2 size={14} strokeWidth={1.9} />
                <span>Code</span>
              </button>
              <button
                type="button"
                className="composer-chip"
                title="Memory"
                aria-label="Memory"
                onClick={() => {
                  setInput("Remember that ");
                  inputRef.current?.focus();
                }}
              >
                <Brain size={14} strokeWidth={1.9} />
                <span>Memory</span>
              </button>
              {mode === "desktop" && (
                <button
                  type="button"
                  className="composer-chip"
                  onClick={() => {
                    setTab("games");
                    setActiveGame(null);
                  }}
                >
                  <Gamepad2 size={13} strokeWidth={1.9} />
                  <span>Games</span>
                </button>
              )}
            </div>
            <div className="composer-actions">
              {(mode === "desktop" || (mode === "phone" && creds)) && (
                <>
                  <button
                    type="button"
                    className="btn-icon btn-secondary"
                    onClick={() => photoInputRef.current?.click()}
                    title="Attach photo"
                    aria-label="Attach photo"
                  >
                    <Paperclip size={16} strokeWidth={1.9} />
                  </button>
                  <button
                    type="button"
                    className={`btn-icon ${recording ? "btn-recording" : "btn-secondary"}`}
                    onClick={() => toggleTapToTalk(false)}
                    title="Tap to talk"
                    aria-label="Voice message"
                  >
                    <Mic size={16} strokeWidth={1.9} />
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
                  <Square size={13} fill="currentColor" strokeWidth={0} />
                </button>
              ) : (
                <button type="submit" className="btn-icon" aria-label="Send" title="Send">
                  <ArrowUp size={17} strokeWidth={2.3} />
                </button>
              )}
            </div>
          </div>
        </form>
      </div>
      )}
      </div>

      <nav className="right-rail" aria-label="Quick navigation">
        <div className="rail-group">
          <button
            type="button"
            className={`rail-btn ${tab === "chat" ? "active" : ""}`}
            onClick={() => setTab("chat")}
            title="Chat"
            aria-label="Chat"
          >
            <MessageSquare size={17} strokeWidth={1.9} />
          </button>
          {mode === "phone" && (
            <button
              type="button"
              className={`rail-btn ${tab === "jobs" ? "active" : ""}`}
              onClick={() => setTab(tab === "jobs" ? "chat" : "jobs")}
              title="Jobs"
              aria-label="Jobs"
            >
              <Briefcase size={17} strokeWidth={1.9} />
            </button>
          )}
          {mode === "desktop" && (
            <>
              <button
                type="button"
                className={`rail-btn ${tab === "voice-history" ? "active" : ""}`}
                onClick={() => {
                  const next = tab === "voice-history" ? "chat" : "voice-history";
                  setTab(next);
                  if (next === "voice-history") refreshVoiceHistory();
                }}
                title="Voice Overlay History"
                aria-label="Voice Overlay History"
              >
                <Volume2 size={17} strokeWidth={1.9} />
              </button>
              <button
                type="button"
                className={`rail-btn ${tab === "phone-history" ? "active" : ""}`}
                onClick={() => {
                  const next = tab === "phone-history" ? "chat" : "phone-history";
                  setTab(next);
                  setSelectedPhoneSession(null);
                  if (next === "phone-history") refreshPhoneHistory();
                }}
                title="Phone Sessions"
                aria-label="Phone Sessions"
              >
                <Smartphone size={17} strokeWidth={1.9} />
              </button>
              <button
                type="button"
                className={`rail-btn ${tab === "games" ? "active" : ""}`}
                onClick={() => {
                  const next = tab === "games" ? "chat" : "games";
                  setTab(next);
                  setActiveGame(null);
                }}
                title="Games"
                aria-label="Games"
              >
                <Gamepad2 size={17} strokeWidth={1.9} />
              </button>
            </>
          )}
        </div>
        <div className="rail-group">
          <button
            type="button"
            className="rail-btn"
            onClick={handleNewChat}
            title="New Chat"
            aria-label="New Chat"
          >
            <Plus size={17} strokeWidth={2} />
          </button>
          {!window.pixelDesktop && (
            <button
              type="button"
              className="rail-btn"
              onClick={() => setMode(mode === "desktop" ? "phone" : "desktop")}
              title={mode === "desktop" ? "Switch to Phone" : "Switch to Desktop"}
              aria-label={mode === "desktop" ? "Switch to Phone" : "Switch to Desktop"}
            >
              <MonitorSmartphone size={17} strokeWidth={1.9} />
            </button>
          )}
        </div>
      </nav>
    </div>
  );
}
