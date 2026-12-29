/**
 * AnkiSeal Cloudflare Worker (KV-backed encrypted .ankiseal link sharing)
 *
 * Stores ONLY already-scrambled .ankiseal blobs — never plaintext images or secret notes.
 * Optional public metadata (sender, public hint, goal label) is saved in KV metadata so the
 * landing page and iMessage/Discord link previews feel like a personal sealed letter.
 *
 * Routes:
 *   POST /upload                -> stores .ankiseal blob + public metadata, returns { id, url, rawUrl }
 *   GET  /raw/:id               -> downloads raw .ankiseal bytes
 *   GET  /c/:id                 -> personal sealed-letter landing page (with OG preview + AnkiWeb link)
 *   GET  /assets/logo-dark.webp  -> serves AnkiSeal logo (Ice White + Blue Wax)
 *   GET  /assets/logo-light.webp -> serves AnkiSeal logo (Charcoal + Recessed Star)
 *   GET  /health                -> status check
 */

const MAGIC = new Uint8Array([0x41, 0x4e, 0x4b, 0x49, 0x53, 0x45, 0x41, 0x4c, 0x01]);
const PNG_MAGIC = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const MAX_BYTES = 2 * 1024 * 1024;
const DEFAULT_TTL_SECONDS = 60 * 60 * 24 * 90;
const DRAW_TTL_SECONDS = 60 * 15;

// Update this single line with your AnkiWeb add-on URL once published!
const ANKIWEB_URL = "https://ankiweb.net/shared/info/1772811968";

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, X-AnkiSeal-Key, X-AnkiSeal-Sender, X-AnkiSeal-Hint, X-AnkiSeal-Goal",
};

function hasPngMagic(bytes) {
  if (bytes.length < PNG_MAGIC.length + 12) return false;
  for (let i = 0; i < PNG_MAGIC.length; i++) {
    if (bytes[i] !== PNG_MAGIC[i]) return false;
  }
  return true;
}

function safeHexColor(val, fallback = "#f8f4ec") {
  const s = String(val || "").trim();
  return /^#[0-9a-fA-F]{6}$/.test(s) ? s : fallback;
}

function safeDim(val, fallback = 800) {
  const n = parseInt(val, 10);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(400, Math.min(1200, n));
}

function hasValidMagic(bytes) {
  if (bytes.length < MAGIC.length + 52) return false;
  for (let i = 0; i < MAGIC.length; i++) {
    if (bytes[i] !== MAGIC[i]) return false;
  }
  return true;
}

function makeId(len = 8) {
  const alphabet = "abcdefghjkmnpqrstuvwxyz23456789";
  const buf = new Uint8Array(len);
  crypto.getRandomValues(buf);
  let out = "";
  for (let i = 0; i < len; i++) {
    out += alphabet[buf[i] % alphabet.length];
  }
  return out;
}

function safeDecode(val, maxLen = 220) {
  if (!val) return "";
  try {
    return decodeURIComponent(val).trim().slice(0, maxLen);
  } catch {
    return String(val).trim().slice(0, maxLen);
  }
}

function escHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function jsonResp(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "Content-Type": "application/json", ...CORS_HEADERS },
  });
}

function landingHtml(origin, id, meta) {
  const shareUrl = `${origin}/c/${id}`;
  const deepLink = `ankiseal://import/${id}`;
  const logoUrl = `${origin}/assets/logo-dark.webp`;
  const sender = (meta && meta.sender ? String(meta.sender).trim() : "") || "A Friend";
  const hint = meta && meta.hint ? String(meta.hint).trim() : "";
  const goal = meta && meta.goal ? String(meta.goal).trim() : "";

  const ogTitle = `${sender} sent you an AnkiSeal`;
  const ogDesc = hint
    ? `"${hint}"${goal ? ` · ${goal}` : ""} — Unlock inside Anki as you review cards.`
    : `A sealed mystery artwork waiting to unlock inside Anki${goal ? ` (${goal})` : ""}.`;

  const inviteLines = [
    `AnkiSeal — ${sender} sent you a sealed Anki challenge${goal ? ` (${goal})` : ""}`,
  ];
  if (hint) inviteLines.push(`"${hint}"`);
  inviteLines.push(shareUrl);
  const inviteText = inviteLines.join("\n");

  const goalPill = goal
    ? `<div class="goal-pill">${escHtml(goal)}</div>`
    : "";

  const letterQuote = hint
    ? `<div class="letter-note">
         <div class="note-label">Note on the envelope</div>
         <div class="note-text">&ldquo;${escHtml(hint)}&rdquo;</div>
         ${goalPill}
       </div>`
    : goal
      ? `<div class="letter-note">
           <div class="note-label">Challenge goal</div>
           ${goalPill}
         </div>`
      : "";

  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>${escHtml(ogTitle)} — AnkiSeal</title>
<meta name="description" content="${escHtml(ogDesc)}" />
<meta property="og:site_name" content="AnkiSeal" />
<meta property="og:type" content="website" />
<meta property="og:title" content="${escHtml(ogTitle)}" />
<meta property="og:description" content="${escHtml(ogDesc)}" />
<meta property="og:url" content="${escHtml(shareUrl)}" />
<meta property="og:image" content="${escHtml(logoUrl)}" />
<meta name="twitter:card" content="summary" />
<meta name="twitter:title" content="${escHtml(ogTitle)}" />
<meta name="twitter:description" content="${escHtml(ogDesc)}" />
<meta name="twitter:image" content="${escHtml(logoUrl)}" />
<style>
  :root {
    --bg: #0b1120;
    --card: #131c2e;
    --card-border: rgba(148, 163, 184, 0.16);
    --note-bg: rgba(15, 23, 42, 0.62);
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --accent-hover: #7dd3fc;
    --ink: #082f49;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    min-height: 100vh;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 28px 18px;
    background:
      radial-gradient(circle at 50% 18%, rgba(56, 189, 248, 0.10) 0%, transparent 46%),
      radial-gradient(circle at 50% 0%, #17233a 0%, #0b1120 70%);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    -webkit-font-smoothing: antialiased;
  }
  .wrap {
    width: 100%;
    max-width: 448px;
  }
  .brand-top {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    margin-bottom: 18px;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.04em;
    color: #cbd5e1;
    opacity: 0.9;
  }
  .brand-top .dot {
    width: 4px;
    height: 4px;
    border-radius: 50%;
    background: #38bdf8;
  }
  .envelope-card {
    position: relative;
    background: var(--card);
    border: 1px solid var(--card-border);
    border-radius: 22px;
    padding: 32px 26px 26px;
    box-shadow:
      0 30px 70px rgba(2, 6, 23, 0.58),
      inset 0 1px 0 rgba(255, 255, 255, 0.06);
    text-align: center;
  }
  .envelope-card::before {
    content: "";
    position: absolute;
    top: 0;
    left: 28px;
    right: 28px;
    height: 1px;
    background: linear-gradient(90deg, transparent, rgba(56, 189, 248, 0.45), transparent);
  }
  .seal-img {
    display: block;
    width: 128px;
    height: 128px;
    margin: -6px auto 12px;
    object-fit: contain;
    filter: drop-shadow(0 14px 26px rgba(2, 6, 23, 0.55));
  }
  .eyebrow {
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: #7dd3fc;
    margin-bottom: 8px;
  }
  h1 {
    margin: 0 0 8px;
    font-size: 22px;
    font-weight: 700;
    letter-spacing: -0.02em;
    line-height: 1.24;
    color: #f8fafc;
  }
  .sub {
    margin: 0 0 20px;
    font-size: 13.5px;
    line-height: 1.5;
    color: var(--muted);
  }
  .letter-note {
    margin: 0 0 20px;
    padding: 16px 18px;
    border-radius: 14px;
    background: var(--note-bg);
    border: 1px solid rgba(148, 163, 184, 0.14);
    text-align: center;
  }
  .note-label {
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.10em;
    text-transform: uppercase;
    color: #64748b;
    margin-bottom: 7px;
  }
  .note-text {
    font-size: 15.5px;
    font-weight: 500;
    line-height: 1.42;
    color: #e2e8f0;
    text-wrap: balance;
  }
  .goal-pill {
    display: inline-block;
    margin-top: 11px;
    padding: 3px 10px;
    border-radius: 999px;
    font-size: 11.5px;
    font-weight: 600;
    background: rgba(56, 189, 248, 0.13);
    border: 1px solid rgba(56, 189, 248, 0.25);
    color: #7dd3fc;
  }
  .btn-primary {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    width: 100%;
    border: none;
    border-radius: 12px;
    padding: 13px 18px;
    font: inherit;
    font-size: 14.5px;
    font-weight: 700;
    background: var(--accent);
    color: var(--ink);
    cursor: pointer;
    box-shadow: 0 8px 22px rgba(56, 189, 248, 0.22);
    transition: background 0.15s, transform 0.1s;
  }
  .btn-primary:hover {
    background: var(--accent-hover);
    transform: translateY(-1px);
  }
  .btn-row {
    display: flex;
    gap: 8px;
    margin-top: 10px;
  }
  .btn-sec {
    flex: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border: 1px solid rgba(148, 163, 184, 0.22);
    border-radius: 10px;
    padding: 9px 12px;
    font: inherit;
    font-size: 12.5px;
    font-weight: 600;
    background: rgba(15, 23, 42, 0.45);
    color: #e2e8f0;
    text-decoration: none;
    cursor: pointer;
    transition: background 0.15s, border-color 0.15s;
  }
  .btn-sec:hover {
    background: rgba(148, 163, 184, 0.14);
    border-color: rgba(148, 163, 184, 0.42);
  }
  .status {
    min-height: 18px;
    margin-top: 10px;
    font-size: 12px;
    color: #7dd3fc;
  }
  .trust {
    margin-top: 12px;
    padding-top: 14px;
    border-top: 1px solid rgba(148, 163, 184, 0.12);
    font-size: 11.5px;
    line-height: 1.5;
    color: #64748b;
  }
  .ankiweb-card {
    margin-top: 14px;
    padding: 16px 20px;
    border-radius: 16px;
    background: rgba(19, 28, 46, 0.72);
    border: 1px solid rgba(148, 163, 184, 0.14);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    text-align: left;
    font-size: 12.5px;
    line-height: 1.45;
  }
  .ankiweb-card strong {
    display: block;
    color: #e2e8f0;
    font-size: 13px;
    font-weight: 600;
    margin-bottom: 3px;
  }
  .ankiweb-card span {
    display: block;
    color: #94a3b8;
    font-size: 12px;
  }
  .ankiweb-link {
    flex-shrink: 0;
    padding: 8px 14px;
    border-radius: 9px;
    background: rgba(255, 255, 255, 0.07);
    border: 1px solid rgba(148, 163, 184, 0.24);
    color: #f1f5f9;
    text-decoration: none;
    font-size: 12px;
    font-weight: 600;
    white-space: nowrap;
    transition: background 0.15s, border-color 0.15s;
  }
  @media (max-width: 420px) {
    .ankiweb-card {
      flex-direction: column;
      align-items: flex-start;
      gap: 12px;
    }
    .ankiweb-link {
      width: 100%;
      text-align: center;
    }
  }
  .ankiweb-link:hover {
    background: rgba(56, 189, 248, 0.16);
    border-color: rgba(56, 189, 248, 0.45);
    color: #bae6fd;
  }
  .foot {
    margin-top: 16px;
    text-align: center;
    font-size: 11px;
    color: #475569;
  }
</style>
</head>
<body>
  <div class="wrap">
    <div class="brand-top">
      <span>AnkiSeal</span>
      <span class="dot"></span>
      <span>Sealed Letter #${escHtml(id)}</span>
    </div>

    <div class="envelope-card">
      <img class="seal-img" src="${escHtml(logoUrl)}" alt="AnkiSeal sealed envelope" />
      <div class="eyebrow">A sealed artwork for you</div>
      <h1>${escHtml(sender)} sent you an AnkiSeal</h1>
      <p class="sub">The image inside stays encrypted and hidden until you complete your card goal inside Anki.</p>

      ${letterQuote}

      <button type="button" class="btn-primary" id="openBtn">Open in Anki</button>
      <div class="btn-row">
        <button type="button" class="btn-sec" id="copyBtn">Copy Invite</button>
        <a class="btn-sec" href="/raw/${escHtml(id)}" download="ankiseal-${escHtml(id)}.ankiseal">Download File</a>
      </div>
      <div class="status" id="status"></div>

      <div class="trust">
        Stored encrypted as <strong>.ankiseal</strong> &middot; No spoilers or trackers on this page.<br />
        Switching back to Anki after copying automatically prompts to import.
      </div>
    </div>

    <div class="ankiweb-card">
      <div>
        <strong>New to AnkiSeal?</strong>
        <span>Free add-on for Anki Desktop.</span>
      </div>
      <a class="ankiweb-link" href="${escHtml(ANKIWEB_URL)}" target="_blank" rel="noopener">Get on AnkiWeb &rarr;</a>
    </div>

    <div class="foot">Made for quiet, spoiler-free motivation while studying in Anki.</div>
  </div>

  <script>
    const INVITE_TEXT = ${JSON.stringify(inviteText)};
    const DEEP_LINK = ${JSON.stringify(deepLink)};
    const statusEl = document.getElementById("status");
    async function copyInvite() {
      try {
        await navigator.clipboard.writeText(INVITE_TEXT);
        return true;
      } catch (e) {
        return false;
      }
    }
    document.getElementById("openBtn").addEventListener("click", async function () {
      const ok = await copyInvite();
      statusEl.textContent = ok
        ? "Invite copied — open Anki and click Yes when prompted."
        : "Copy this link: ${escHtml(shareUrl)}";
      setTimeout(() => { window.location.href = DEEP_LINK; }, 120);
    });
    document.getElementById("copyBtn").addEventListener("click", async function () {
      const ok = await copyInvite();
      this.textContent = ok ? "Copied!" : "Copy failed";
      statusEl.textContent = ok
        ? "Switch to Anki — AnkiSeal will detect the link automatically."
        : INVITE_TEXT;
      setTimeout(() => { this.textContent = "Copy Invite"; }, 2200);
    });
  </script>
</body>
</html>`;
}

function drawPhoneHtml(origin, code, meta) {
  const bg = safeHexColor(meta && meta.bg, "#f8f4ec");
  const cw = safeDim(meta && meta.w, 800);
  const ch = safeDim(meta && meta.h, 800);
  const logoUrl = `${origin}/assets/logo-dark.webp`;

  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<title>Draw on Phone — AnkiSeal</title>
<style>
  :root {
    --bg: #0b1120;
    --panel: #131c2e;
    --border: rgba(148, 163, 184, 0.20);
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --amber: #f59e0b;
    --ok: #22c55e;
  }
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  html, body {
    margin: 0;
    padding: 0;
    width: 100%;
    height: 100%;
    overflow: hidden;
    overscroll-behavior: none;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    user-select: none;
    -webkit-user-select: none;
  }
  .app {
    display: flex;
    flex-direction: column;
    height: 100dvh;
    padding: max(8px, env(safe-area-inset-top)) 10px max(10px, env(safe-area-inset-bottom));
    gap: 8px;
  }
  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 7px 10px;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 14px;
    flex-shrink: 0;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 13.5px;
    font-weight: 700;
    white-space: nowrap;
  }
  .brand img { width: 24px; height: 24px; object-fit: contain; }
  .top-actions { display: flex; align-items: center; gap: 6px; }
  button {
    font: inherit;
    font-size: 12.5px;
    font-weight: 600;
    color: var(--text);
    background: rgba(148, 163, 184, 0.14);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 8px 11px;
    cursor: pointer;
    white-space: nowrap;
  }
  button:active { transform: scale(0.97); }
  .btn-send {
    background: var(--amber);
    border-color: #fbbf24;
    color: #111827;
    font-weight: 700;
    padding: 8px 14px;
  }
  .btn-send.sent { background: var(--ok); border-color: #4ade80; color: #052e16; }
  .btn-send:disabled { opacity: 0.65; }
  .stage {
    flex: 1;
    min-height: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 4px;
    touch-action: none;
  }
  .canvas-box {
    position: relative;
    border-radius: 14px;
    overflow: hidden;
    background: ${escHtml(bg)};
    box-shadow: 0 18px 46px rgba(2, 6, 23, 0.62), 0 0 0 1px rgba(148, 163, 184, 0.25);
    touch-action: none;
  }
  canvas {
    display: block;
    width: 100%;
    height: 100%;
    touch-action: none;
  }
  .dock {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 10px;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 16px;
    flex-shrink: 0;
  }
  .tools {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 6px;
  }
  .tool-btn {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 3px;
    padding: 8px 4px;
    border-radius: 11px;
    font-size: 10.5px;
    font-weight: 600;
    background: rgba(15, 23, 42, 0.55);
    border: 1px solid var(--border);
    color: #cbd5e1;
  }
  .tool-btn svg { width: 19px; height: 19px; }
  .tool-btn.active {
    background: rgba(56, 189, 248, 0.18);
    border-color: var(--accent);
    color: #e0f2fe;
  }
  .row2 {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }
  .swatches {
    display: flex;
    align-items: center;
    gap: 6px;
    overflow-x: auto;
    padding: 2px 0;
  }
  .sw {
    width: 26px;
    height: 26px;
    min-width: 26px;
    border-radius: 50%;
    border: 2px solid rgba(255, 255, 255, 0.25);
    padding: 0;
  }
  .sw.active { border-color: var(--accent); transform: scale(1.12); box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.35); }
  .color-pick {
    width: 28px;
    height: 28px;
    min-width: 28px;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 0;
    background: transparent;
  }
  .size-wrap {
    display: flex;
    align-items: center;
    gap: 7px;
    flex-shrink: 0;
  }
  .size-dot-box {
    width: 26px;
    height: 26px;
    border-radius: 8px;
    background: rgba(15, 23, 42, 0.7);
    border: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .size-dot { border-radius: 50%; background: #f8fafc; }
  input[type="range"] { width: 88px; accent-color: var(--accent); }
  .toast {
    position: fixed;
    top: 66px;
    left: 50%;
    transform: translateX(-50%);
    padding: 8px 14px;
    border-radius: 999px;
    background: rgba(15, 23, 42, 0.94);
    border: 1px solid rgba(56, 189, 248, 0.45);
    color: #f8fafc;
    font-size: 12px;
    font-weight: 600;
    white-space: nowrap;
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.2s;
    z-index: 20;
  }
  .toast.show { opacity: 1; }
</style>
</head>
<body>
  <div class="app">
    <div class="topbar">
      <div class="brand">
        <img src="${escHtml(logoUrl)}" alt="" />
        <span>AnkiSeal</span>
      </div>
      <div class="top-actions">
        <button type="button" id="btnUndo">Undo</button>
        <button type="button" id="btnClear">Clear</button>
        <button type="button" class="btn-send" id="btnSend">Send to Anki</button>
      </div>
    </div>

    <div class="stage" id="stage">
      <div class="canvas-box" id="box">
        <canvas id="c" width="${cw}" height="${ch}"></canvas>
      </div>
    </div>

    <div class="dock">
      <div class="tools">
        <button type="button" class="tool-btn active" data-t="pen">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M4 19c4-1 5-6 9-6s4-6 7-8"/></svg>
          <span>Pen</span>
        </button>
        <button type="button" class="tool-btn" data-t="brush">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.6" stroke-linecap="round"><path d="M4 18c4-2 6-5 10-6s5-4 6-6"/></svg>
          <span>Brush</span>
        </button>
        <button type="button" class="tool-btn" data-t="marker">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="5.2" stroke-linecap="square" opacity="0.86"><path d="M5 17L19 7"/></svg>
          <span>Marker</span>
        </button>
        <button type="button" class="tool-btn" data-t="highlighter">
          <svg viewBox="0 0 24 24" fill="none" stroke="#facc15" stroke-width="7.2" stroke-linecap="butt" opacity="0.65"><path d="M4 15L20 9"/></svg>
          <span>Highlight</span>
        </button>
        <button type="button" class="tool-btn" data-t="eraser">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M6 17l-2-2 9-9 7 7-5 5H6z"/></svg>
          <span>Eraser</span>
        </button>
      </div>
      <div class="row2">
        <div class="swatches" id="swatches">
          <button type="button" class="sw active" data-c="#111827" style="background:#111827;"></button>
          <button type="button" class="sw" data-c="#ffffff" style="background:#ffffff;"></button>
          <button type="button" class="sw" data-c="#ef4444" style="background:#ef4444;"></button>
          <button type="button" class="sw" data-c="#f97316" style="background:#f97316;"></button>
          <button type="button" class="sw" data-c="#facc15" style="background:#facc15;"></button>
          <button type="button" class="sw" data-c="#22c55e" style="background:#22c55e;"></button>
          <button type="button" class="sw" data-c="#3b82f6" style="background:#3b82f6;"></button>
          <button type="button" class="sw" data-c="#a855f7" style="background:#a855f7;"></button>
          <input type="color" class="color-pick" id="colorPick" value="#111827" aria-label="Custom color" />
        </div>
        <div class="size-wrap">
          <div class="size-dot-box"><div class="size-dot" id="sizeDot"></div></div>
          <input type="range" id="sizeRange" min="2" max="56" value="8" aria-label="Brush size" />
        </div>
      </div>
    </div>
  </div>
  <div class="toast" id="toast"></div>

  <script>
    const CODE = ${JSON.stringify(code)};
    const CW = ${cw};
    const CH = ${ch};
    const stage = document.getElementById("stage");
    const box = document.getElementById("box");
    const canvas = document.getElementById("c");
    const ctx = canvas.getContext("2d");
    const sizeRange = document.getElementById("sizeRange");
    const sizeDot = document.getElementById("sizeDot");
    const colorPick = document.getElementById("colorPick");
    const btnSend = document.getElementById("btnSend");
    const toastEl = document.getElementById("toast");

    let tool = "pen";
    let color = "#111827";
    let size = 8;
    let drawing = false;
    let lastPt = null;
    let midPt = null;
    const history = [];
    let toastTimer = null;

    function fitBox() {
      const sw = Math.max(120, stage.clientWidth - 8);
      const sh = Math.max(120, stage.clientHeight - 8);
      const ratio = CW / CH;
      let bw = sw;
      let bh = sw / ratio;
      if (bh > sh) {
        bh = sh;
        bw = sh * ratio;
      }
      box.style.width = Math.floor(bw) + "px";
      box.style.height = Math.floor(bh) + "px";
    }
    window.addEventListener("resize", fitBox);
    fitBox();

    function showToast(msg) {
      toastEl.textContent = msg;
      toastEl.classList.add("show");
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => toastEl.classList.remove("show"), 2600);
    }

    function updateSizeDot() {
      const d = Math.max(4, Math.min(20, Math.round(size * 0.42)));
      sizeDot.style.width = d + "px";
      sizeDot.style.height = d + "px";
      sizeDot.style.background = tool === "eraser" ? "#94a3b8" : color;
    }
    updateSizeDot();

    function getPt(e) {
      const r = canvas.getBoundingClientRect();
      return {
        x: ((e.clientX - r.left) / r.width) * CW,
        y: ((e.clientY - r.top) / r.height) * CH,
      };
    }

    function applyStrokeStyle(pressure) {
      const p = pressure && pressure > 0 ? (0.55 + pressure * 0.9) : 1;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.globalCompositeOperation = tool === "eraser" ? "destination-out" : "source-over";
      if (tool === "pen") {
        ctx.globalAlpha = 1;
        ctx.lineWidth = size * p;
        ctx.strokeStyle = color;
      } else if (tool === "brush") {
        ctx.globalAlpha = 0.72;
        ctx.lineWidth = size * 1.9 * p;
        ctx.strokeStyle = color;
      } else if (tool === "marker") {
        ctx.globalAlpha = 0.85;
        ctx.lineWidth = size * 2.4;
        ctx.lineCap = "square";
        ctx.strokeStyle = color;
      } else if (tool === "highlighter") {
        ctx.globalAlpha = 0.34;
        ctx.lineWidth = size * 3.1;
        ctx.lineCap = "butt";
        ctx.strokeStyle = color;
      } else {
        ctx.globalAlpha = 1;
        ctx.lineWidth = size * 2.2;
        ctx.strokeStyle = "#000000";
      }
    }

    canvas.addEventListener("pointerdown", (e) => {
      if (e.pointerType === "mouse" && e.button !== 0) return;
      e.preventDefault();
      canvas.setPointerCapture(e.pointerId);
      if (history.length >= 25) history.shift();
      history.push(canvas.toDataURL("image/png"));
      drawing = true;
      const pt = getPt(e);
      lastPt = pt;
      midPt = pt;
      applyStrokeStyle(e.pressure);
      ctx.beginPath();
      ctx.moveTo(pt.x, pt.y);
      ctx.lineTo(pt.x + 0.1, pt.y + 0.1);
      ctx.stroke();
    }, { passive: false });

    canvas.addEventListener("pointermove", (e) => {
      if (!drawing) return;
      e.preventDefault();
      const pt = getPt(e);
      const nextMid = { x: (lastPt.x + pt.x) / 2, y: (lastPt.y + pt.y) / 2 };
      applyStrokeStyle(e.pressure);
      ctx.beginPath();
      ctx.moveTo(midPt.x, midPt.y);
      ctx.quadraticCurveTo(lastPt.x, lastPt.y, nextMid.x, nextMid.y);
      ctx.stroke();
      lastPt = pt;
      midPt = nextMid;
    }, { passive: false });

    function endStroke() {
      drawing = false;
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = "source-over";
    }
    canvas.addEventListener("pointerup", endStroke);
    canvas.addEventListener("pointercancel", endStroke);

    document.querySelectorAll(".tool-btn").forEach((b) => {
      b.addEventListener("click", () => {
        document.querySelectorAll(".tool-btn").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        tool = b.dataset.t;
        updateSizeDot();
      });
    });

    document.querySelectorAll(".sw").forEach((b) => {
      b.addEventListener("click", () => {
        document.querySelectorAll(".sw").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        color = b.dataset.c;
        colorPick.value = color;
        updateSizeDot();
      });
    });
    colorPick.addEventListener("input", () => {
      color = colorPick.value;
      document.querySelectorAll(".sw").forEach((x) => x.classList.remove("active"));
      updateSizeDot();
    });
    sizeRange.addEventListener("input", () => {
      size = parseInt(sizeRange.value, 10) || 8;
      updateSizeDot();
    });

    document.getElementById("btnUndo").addEventListener("click", () => {
      if (!history.length) return;
      const prev = history.pop();
      const img = new Image();
      img.onload = () => {
        ctx.clearRect(0, 0, CW, CH);
        ctx.drawImage(img, 0, 0);
      };
      img.src = prev;
    });

    document.getElementById("btnClear").addEventListener("click", () => {
      if (history.length >= 25) history.shift();
      history.push(canvas.toDataURL("image/png"));
      ctx.clearRect(0, 0, CW, CH);
    });

    btnSend.addEventListener("click", async () => {
      btnSend.disabled = true;
      btnSend.textContent = "Sending…";
      try {
        const blob = await new Promise((res) => canvas.toBlob(res, "image/png"));
        if (!blob) throw new Error("Could not export drawing.");
        const resp = await fetch("/draw/" + encodeURIComponent(CODE) + "/upload", {
          method: "POST",
          headers: { "Content-Type": "image/png" },
          body: blob,
        });
        if (!resp.ok) {
          const data = await resp.json().catch(() => ({}));
          throw new Error(data.error || ("HTTP " + resp.status));
        }
        btnSend.textContent = "Sent!";
        btnSend.classList.add("sent");
        showToast("Sent to Anki! Keep drawing & send again anytime.");
        setTimeout(() => {
          btnSend.textContent = "Send to Anki";
          btnSend.classList.remove("sent");
          btnSend.disabled = false;
        }, 1600);
      } catch (err) {
        btnSend.textContent = "Send to Anki";
        btnSend.disabled = false;
        showToast("Failed: " + (err && err.message ? err.message : "Network error"));
      }
    });
  </script>
</body>
</html>`;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }

    if (request.method === "GET" && (path === "/" || path === "/health")) {
      return jsonResp({ ok: true, service: "AnkiSeal Share Worker" });
    }

    if ((request.method === "GET" || request.method === "HEAD") && path.startsWith("/assets/") && path.endsWith(".webp")) {
      const name = path.slice(8).trim();
      if (!/^[a-z0-9_-]+\.webp$/i.test(name)) return new Response("Not found", { status: 404 });
      const data = await env.SEALS.get(`_asset:${name}`, "arrayBuffer");
      if (!data) return new Response("Not found", { status: 404 });
      return new Response(request.method === "HEAD" ? null : data, {
        status: 200,
        headers: {
          "Content-Type": "image/webp",
          "Cache-Control": "public, max-age=86400",
          ...CORS_HEADERS,
        },
      });
    }

    if (request.method === "POST" && path === "/upload") {
      if (env.UPLOAD_KEY) {
        const provided = request.headers.get("X-AnkiSeal-Key") || "";
        if (provided !== env.UPLOAD_KEY) {
          return jsonResp({ error: "Invalid upload key." }, 401);
        }
      }

      const buf = new Uint8Array(await request.arrayBuffer());
      if (buf.length === 0) return jsonResp({ error: "Empty upload." }, 400);
      if (buf.length > MAX_BYTES) return jsonResp({ error: "Challenge file too large (max 2 MB)." }, 413);
      if (!hasValidMagic(buf)) return jsonResp({ error: "Only valid .ankiseal files are accepted." }, 400);

      const metadata = {
        sender: safeDecode(request.headers.get("X-AnkiSeal-Sender"), 80),
        hint: safeDecode(request.headers.get("X-AnkiSeal-Hint"), 220),
        goal: safeDecode(request.headers.get("X-AnkiSeal-Goal"), 80),
      };

      let id = makeId(8);
      for (let i = 0; i < 4; i++) {
        const existing = await env.SEALS.get(id, "arrayBuffer");
        if (!existing) break;
        id = makeId(9);
      }

      await env.SEALS.put(id, buf.buffer, {
        expirationTtl: DEFAULT_TTL_SECONDS,
        metadata,
      });
      const origin = url.origin;
      return jsonResp({ id, url: `${origin}/c/${id}`, rawUrl: `${origin}/raw/${id}` }, 201);
    }

    if (request.method === "GET" && path.startsWith("/raw/")) {
      const id = path.slice(5).trim();
      if (!id || !/^[a-z0-9_-]+$/i.test(id)) return jsonResp({ error: "Invalid ID." }, 400);
      const data = await env.SEALS.get(id, "arrayBuffer");
      if (!data) return jsonResp({ error: "Challenge not found or expired." }, 404);
      return new Response(data, {
        status: 200,
        headers: {
          "Content-Type": "application/octet-stream",
          "Content-Disposition": `attachment; filename="ankiseal-${id}.ankiseal"`,
          "Cache-Control": "public, max-age=31536000, immutable",
          ...CORS_HEADERS,
        },
      });
    }

    if (request.method === "POST" && path === "/draw-session") {
      let body = {};
      try {
        body = await request.json();
      } catch {}
      const meta = {
        bg: safeHexColor(body.bg, "#f8f4ec"),
        w: safeDim(body.w, 800),
        h: safeDim(body.h, 800),
        seq: 0,
        createdAt: Date.now(),
        updatedAt: 0,
      };
      let code = makeId(6);
      for (let i = 0; i < 4; i++) {
        const existing = await env.SEALS.get(`_drawmeta:${code}`, "text");
        if (!existing) break;
        code = makeId(7);
      }
      await env.SEALS.put(`_drawmeta:${code}`, JSON.stringify(meta), {
        expirationTtl: DRAW_TTL_SECONDS,
      });
      return jsonResp(
        {
          code,
          url: `${url.origin}/draw/${code}`,
          pollUrl: `${url.origin}/draw/${code}/poll`,
          imageUrl: `${url.origin}/draw/${code}/image`,
        },
        201
      );
    }

    if (path.startsWith("/draw/")) {
      const sub = path.slice(6).split("/").filter(Boolean);
      const code = (sub[0] || "").trim().toLowerCase();
      const action = sub[1] || "";
      if (!code || !/^[a-z0-9]{5,12}$/.test(code)) {
        return jsonResp({ error: "Invalid session code." }, 400);
      }

      if (request.method === "DELETE" && !action) {
        await env.SEALS.delete(`_drawmeta:${code}`);
        await env.SEALS.delete(`_drawimg:${code}`);
        return jsonResp({ ok: true });
      }

      if (request.method === "GET" && !action) {
        const rawMeta = await env.SEALS.get(`_drawmeta:${code}`, "text");
        if (!rawMeta) {
          return new Response(
            "This AnkiSeal Draw on Phone session has expired. Click Draw on Phone in Anki to start a new one.",
            { status: 404, headers: { "Content-Type": "text/plain; charset=utf-8" } }
          );
        }
        let meta = {};
        try { meta = JSON.parse(rawMeta); } catch {}
        return new Response(drawPhoneHtml(url.origin, code, meta), {
          status: 200,
          headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" },
        });
      }

      if (request.method === "POST" && action === "upload") {
        const rawMeta = await env.SEALS.get(`_drawmeta:${code}`, "text");
        if (!rawMeta) return jsonResp({ error: "Session expired." }, 404);
        const buf = new Uint8Array(await request.arrayBuffer());
        if (buf.length === 0) return jsonResp({ error: "Empty image." }, 400);
        if (buf.length > MAX_BYTES) return jsonResp({ error: "Image too large (max 2 MB)." }, 413);
        if (!hasPngMagic(buf)) return jsonResp({ error: "Only PNG images are accepted." }, 400);

        let meta = { seq: 0 };
        try { meta = JSON.parse(rawMeta); } catch {}
        meta.seq = (meta.seq || 0) + 1;
        meta.updatedAt = Date.now();

        await env.SEALS.put(`_drawimg:${code}`, buf.buffer, {
          expirationTtl: DRAW_TTL_SECONDS,
        });
        await env.SEALS.put(`_drawmeta:${code}`, JSON.stringify(meta), {
          expirationTtl: DRAW_TTL_SECONDS,
        });
        return jsonResp({ ok: true, seq: meta.seq });
      }

      if (request.method === "GET" && action === "poll") {
        const rawMeta = await env.SEALS.get(`_drawmeta:${code}`, "text");
        if (!rawMeta) return jsonResp({ ok: false, expired: true }, 404);
        let meta = { seq: 0 };
        try { meta = JSON.parse(rawMeta); } catch {}
        return new Response(
          JSON.stringify({
            ok: true,
            ready: (meta.seq || 0) > 0,
            seq: meta.seq || 0,
            updatedAt: meta.updatedAt || 0,
          }),
          {
            status: 200,
            headers: {
              "Content-Type": "application/json",
              "Cache-Control": "no-store",
              ...CORS_HEADERS,
            },
          }
        );
      }

      if (request.method === "GET" && action === "image") {
        const data = await env.SEALS.get(`_drawimg:${code}`, "arrayBuffer");
        if (!data) return jsonResp({ error: "No drawing uploaded yet." }, 404);
        return new Response(data, {
          status: 200,
          headers: {
            "Content-Type": "image/png",
            "Cache-Control": "no-store",
            ...CORS_HEADERS,
          },
        });
      }
    }

    if (request.method === "GET" && path.startsWith("/c/")) {
      const id = path.slice(3).trim();
      if (!id || !/^[a-z0-9_-]+$/i.test(id)) return new Response("Invalid link.", { status: 400 });
      const { value, metadata } = await env.SEALS.getWithMetadata(id, "arrayBuffer");
      if (!value) {
        return new Response("This AnkiSeal link was not found or has expired.", {
          status: 404,
          headers: { "Content-Type": "text/plain; charset=utf-8" },
        });
      }
      return new Response(landingHtml(url.origin, id, metadata || {}), {
        status: 200,
        headers: { "Content-Type": "text/html; charset=utf-8" },
      });
    }

    return jsonResp({ error: "Not found." }, 404);
  },
};
