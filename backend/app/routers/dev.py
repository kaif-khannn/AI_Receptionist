"""Development-only pages. Every route here returns 404 outside ENVIRONMENT=local."""

import json
import re
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse

from app.core.config import Environment
from app.core.errors import NotFound
from app.deps import SettingsDep

router = APIRouter(prefix="/dev", tags=["dev"], include_in_schema=False)

# Pinned, >2 weeks old. jsDelivr's +esm bundles the SDK and its dependencies.
VAPI_WEB_SDK = "https://cdn.jsdelivr.net/npm/@vapi-ai/web@3.1.1/+esm"
_ASSISTANT_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")

_PAGE = """<!doctype html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Voice test</title>
<style>
  :root { color-scheme: light dark; --bg: #f7f7f8; --fg: #16161a; --muted: #6b6b76;
          --card: #fff; --line: #e3e3e8; --ok: #0a7d32; --bad: #b42318; --accent: #2b59c3; }
  @media (prefers-color-scheme: dark) {
    :root { --bg: #111114; --fg: #ececf1; --muted: #9a9aa6; --card: #1b1b20;
            --line: #2c2c34; --ok: #4ade80; --bad: #f87171; --accent: #7aa2ff; }
  }
  body { margin: 0; background: var(--bg); color: var(--fg);
         font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
  main { max-width: 760px; margin: 0 auto; padding: 24px 16px; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  p.sub { margin: 0 0 20px; color: var(--muted); }
  .bar { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; margin-bottom: 16px; }
  button { font: inherit; padding: 8px 18px; border-radius: 8px; border: 1px solid var(--line);
           background: var(--card); color: var(--fg); cursor: pointer; }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  button:disabled { opacity: .5; cursor: default; }
  #status { font-weight: 600; } #timer { color: var(--muted); font-variant-numeric: tabular-nums; }
  #log { background: var(--card); border: 1px solid var(--line); border-radius: 10px;
         padding: 12px; min-height: 260px; max-height: 60vh; overflow-y: auto;
         font: 13px/1.5 ui-monospace, Consolas, monospace; white-space: pre-wrap; }
  .ok { color: var(--ok); } .bad { color: var(--bad); } .muted { color: var(--muted); }
</style>
</head>
<body>
<main>
  <h1>Voice test</h1>
  <p class="sub">Talks to the saved Vapi assistant through Vapi's Web SDK, without the
     Vapi dashboard. Every call event is logged below.</p>
  <div class="bar">
    <button id="start" class="primary">Start call</button>
    <button id="stop" disabled>End call</button>
    <span id="status">Idle</span><span id="timer"></span>
  </div>
  <div id="log" aria-live="polite"></div>
</main>
<script type="module">
  const PUBLIC_KEY = __PUBLIC_KEY__;
  const ASSISTANT_ID = __ASSISTANT_ID__;
  const logBox = document.getElementById("log");
  const statusEl = document.getElementById("status");
  const timerEl = document.getElementById("timer");
  const startBtn = document.getElementById("start");
  const stopBtn = document.getElementById("stop");
  let started = 0, tick = null;

  function log(text, cls = "") {
    const t = started ? ((Date.now() - started) / 1000).toFixed(1).padStart(6) + "s " : "       ";
    const line = document.createElement("div");
    line.className = cls; line.textContent = t + text;
    logBox.appendChild(line); logBox.scrollTop = logBox.scrollHeight;
  }
  function setStatus(text, cls = "") { statusEl.textContent = text; statusEl.className = cls; }

  if (!PUBLIC_KEY) {
    setStatus("VAPI_PUBLIC_KEY is not set in backend/.env", "bad");
    startBtn.disabled = true;
  } else {
    let Vapi;
    try {
      // The SDK is CommonJS; jsDelivr's ESM wrapper nests its default export one level.
      const mod = await import(__SDK_URL__);
      Vapi = typeof mod.default === "function" ? mod.default : mod.default.default;
    } catch (e) {
      setStatus("Couldn't load the Vapi SDK", "bad"); log(String(e), "bad");
    }
    const vapi = Vapi ? new Vapi(PUBLIC_KEY) : null;
    if (vapi) {
      vapi.on("call-start", () => { setStatus("Connected", "ok"); log("call-start", "ok"); });
      vapi.on("call-end", () => {
        setStatus("Ended"); log("call-end"); clearInterval(tick);
        startBtn.disabled = false; stopBtn.disabled = true;
      });
      vapi.on("speech-start", () => log("assistant speaking", "muted"));
      vapi.on("error", (e) => {
        log("error: " + (typeof e === "string" ? e : JSON.stringify(e, null, 1)), "bad");
      });
      vapi.on("message", (m) => {
        if (m.type === "transcript" && m.transcriptType === "final") {
          log((m.role === "user" ? "You: " : "AI:  ") + m.transcript);
        } else if (m.type === "status-update") {
          log("status: " + m.status + (m.endedReason ? " (" + m.endedReason + ")" : ""), "muted");
        } else if (m.type === "hang") {
          log("hang (assistant didn't respond in time)", "bad");
        } else if (m.type !== "transcript" && m.type !== "conversation-update"
                   && m.type !== "speech-update") {
          log("message: " + m.type, "muted");
        }
      });
      startBtn.onclick = async () => {
        logBox.textContent = ""; started = Date.now(); setStatus("Connecting...");
        startBtn.disabled = true; stopBtn.disabled = false;
        tick = setInterval(() => {
          timerEl.textContent = ((Date.now() - started) / 1000).toFixed(0) + " s";
        }, 500);
        // Check the microphone first, so a blocked mic gets a clear explanation.
        try {
          const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
          stream.getTracks().forEach((t) => t.stop());
          log("microphone: allowed", "ok");
        } catch (e) {
          const help = {
            NotAllowedError: e.message && e.message.includes("system")
              ? "Windows blocked it: Settings > Privacy & security > Microphone > turn on "
                + "'Let desktop apps access your microphone', then restart the browser."
              : "The browser blocked it: click the icon left of the address bar > "
                + "Microphone > Allow, then reload.",
            NotFoundError: "No microphone found: plug one in or check Windows sound input.",
            NotReadableError: "Another app is using the microphone: close it and retry.",
          }[e.name] || "";
          log("microphone: " + e.name + " - " + e.message, "bad");
          if (help) log(help, "bad");
          setStatus("Microphone blocked", "bad");
          startBtn.disabled = false; stopBtn.disabled = true; clearInterval(tick);
          return;
        }
        try { await vapi.start(ASSISTANT_ID); }
        catch (e) {
          log("start failed: " + (e && e.message ? e.message : JSON.stringify(e)), "bad");
          setStatus("Failed", "bad");
        }
      };
      stopBtn.onclick = () => vapi.stop();
    }
  }
</script>
</body>
</html>
"""


@router.get("/voice-test", response_class=HTMLResponse)
async def voice_test(
    settings: SettingsDep, assistant: Annotated[str, Query(max_length=64)]
) -> HTMLResponse:
    if settings.environment != Environment.LOCAL:
        raise NotFound()
    if not _ASSISTANT_ID.match(assistant):
        raise NotFound("Assistant")
    key = settings.vapi_public_key or ""
    html = (
        _PAGE.replace("__PUBLIC_KEY__", json.dumps(key))
        .replace("__ASSISTANT_ID__", json.dumps(assistant))
        .replace("__SDK_URL__", json.dumps(VAPI_WEB_SDK))
    )
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})
