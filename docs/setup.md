# Pixel Setup Guide

Run Pixel locally on your laptop (core + Electron desktop app) with optional phone access via the relay server.

## 1. Prerequisites

- **Python 3.13+** with [`uv`](https://docs.astral.sh/uv/)
- **Node.js 20+** and `npm`
- **Gemini API key** (BYO key from Google AI Studio)
- Optional:
  - [`opencode`](https://opencode.ai) for isolated git-worktree coding tasks (`coder_agent`)
  - Playwright MCP (`@playwright/mcp`) for browser automation in `research_agent`
  - Ollama (`nomic-embed-text`) for local memory embeddings
  - Tavily API key for web search MCP

## 2. Install & configure core

```powershell
# Clone and install Python dependencies
uv sync

# Copy environment template and add your own keys (never commit .env)
Copy-Item .env.example .env
```

Edit `.env` with your keys:

- `GEMINI_API_KEY` — required
- `TAVILY_API_KEY` — optional (web search)
- `RELAY_URL`, `RELAY_DEVICE_ID`, `RELAY_DEVICE_KEY`, `RELAY_E2E_KEY` — optional (phone relay)

To customize runtime settings without editing defaults, copy [config/example.yaml](../config/example.yaml) to your local config path and adjust `agent.model`, `paths.allowed_roots`, `voice.*`, `relay.*`, or `mcp.*`.

## 3. Build the web UI & launch Desktop

```powershell
npm --prefix clients/web install
npm --prefix clients/web run build

npm --prefix desktop install
npm --prefix desktop start
```

The Electron shell starts the Python sidecar on `http://127.0.0.1:8000` (loopback only) and loads the built React UI from `clients/web/dist/app.html`.

## 4. Phone client (optional, via Relay)

1. Deploy `relay/` (see `relay/Dockerfile` or `relay/render.yaml`) — never run agents on the relay.
2. Pair the laptop host and set `RELAY_URL`, `RELAY_DEVICE_ID`, `RELAY_DEVICE_KEY` in `.env` (plus `relay.enabled: true` in config).
3. On your phone browser, open the built web app (`npm --prefix clients/web run dev` on your LAN for dev, or host `clients/web/dist/` over HTTPS), switch to **Phone**, and enter the relay URL + 8-character pairing code.
4. **E2EE note:** Browser Web Crypto (`crypto.subtle`) requires HTTPS or `localhost`. Leave `RELAY_E2E_KEY` unset when testing over plain LAN `http://`.

## 5. Voice Overlay (optional)

```powershell
npm --prefix desktop run overlay
```

Runs the standalone top-center floating notch overlay using local wake word, VAD, STT, and TTS. Enroll your owner voiceprint first if speaker verification is enabled:

```powershell
.venv\Scripts\python.exe -m pixel.voice.speaker --duration 25
```

## 6. Browser automation via Playwright MCP (optional)

```powershell
npm install -g @playwright/mcp
npx playwright install chromium
```

`config/default.yaml` configures Playwright MCP with `--browser=msedge` and a persistent profile at `~/.pixel/playwright-profile`. Interactive browser actions (`click`, `type`, `fill_form`, `press_key`, `select_option`) are gated at **T2** and require human approval.

## 7. Verify installation

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\ruff.exe check .
.venv\Scripts\ruff.exe format --check .
npm --prefix clients/web run build
npm --prefix desktop test
```
