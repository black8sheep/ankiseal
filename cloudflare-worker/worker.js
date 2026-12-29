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
const MAX_BYTES = 2 * 1024 * 1024;
const DEFAULT_TTL_SECONDS = 60 * 60 * 24 * 90;

// Update this single line with your AnkiWeb add-on URL once published!
const ANKIWEB_URL = "https://ankiweb.net/shared/info/1772811968";

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, X-AnkiSeal-Key, X-AnkiSeal-Sender, X-AnkiSeal-Hint, X-AnkiSeal-Goal",
};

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
