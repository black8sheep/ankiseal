"""Pure-stdlib Cloudflare Worker link upload/download helpers for AnkiSeal."""

from __future__ import annotations

import json
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional, Tuple

from .seal_format import MAGIC, SealFormatError, read_header

DEFAULT_WORKER_URL = "https://ankiseal-share.black8sheep.workers.dev"
MAX_DOWNLOAD_BYTES = 5 * 1024 * 1024  # 5 MB safety cap
DEFAULT_TIMEOUT = 20


class LinkShareError(RuntimeError):
    """Raised when uploading or downloading a shared AnkiSeal link fails."""


def _ssl_context() -> ssl.SSLContext:
    """Build a verified TLS context that works cleanly inside macOS/Anki Python."""
    try:
        import certifi  # Bundled with Anki

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass
    for cafile in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(cafile):
            return ssl.create_default_context(cafile=cafile)
    return ssl.create_default_context()


def normalize_worker_url(worker_url: str) -> str:
    url = (worker_url or "").strip().rstrip("/")
    if not url:
        raise LinkShareError(
            "No Cloudflare Worker URL configured yet.\n"
            "Set it in Tools → AnkiSeal → Settings… → Share Links."
        )
    if not url.startswith(("https://", "http://")):
        url = "https://" + url
    parsed = urllib.parse.urlparse(url)
    if not parsed.netloc:
        raise LinkShareError("That Worker URL doesn't look valid.")
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")


def extract_share_url(text: str) -> str:
    """Extract the first http(s) URL from raw link or multi-line invite message."""
    raw = (text or "").strip()
    m = re.search(r"https?://[^\s<>\"']+", raw)
    return m.group(0).rstrip(".,);]") if m else raw


def normalize_download_url(raw_input: str) -> str:
    """Turn a share landing URL (/c/:id), invite message, or raw URL into a direct download URL."""
    url = extract_share_url(raw_input)
    if not url:
        raise LinkShareError("Please paste a challenge link.")
    if not url.startswith(("https://", "http://")):
        raise LinkShareError("Link must start with https:// or http://.")

    parsed = urllib.parse.urlparse(url)
    if not parsed.netloc:
        raise LinkShareError("That link doesn't look valid.")

    # Auto-rewrite our Worker's landing page URL /c/:id -> /raw/:id
    if parsed.path.startswith("/c/"):
        cid = parsed.path[3:].strip("/")
        if cid:
            return urllib.parse.urlunparse(
                (parsed.scheme, parsed.netloc, f"/raw/{cid}", "", "", "")
            )
    return url


def format_share_message(
    share_url: str,
    sender: str = "",
    hint: str = "",
    goal_label: str = "",
) -> str:
    """Build a friendly, non-spammy text-message invite containing AnkiSeal context + link."""
    who = (sender or "").strip() or "Someone"
    goal_part = f" ({goal_label.strip()})" if (goal_label or "").strip() else ""
    lines = [f"AnkiSeal — {who} sent you a sealed Anki challenge{goal_part}"]
    if (hint or "").strip():
        lines.append(f'"{hint.strip()}"')
    lines.append(share_url.strip())
    return "\n".join(lines)


def upload_seal_blob(
    blob: bytes,
    worker_url: str,
    upload_key: str = "",
    sender: str = "",
    hint: str = "",
    goal_label: str = "",
    timeout: int = DEFAULT_TIMEOUT,
) -> Tuple[str, str]:
    """POST encrypted .ankiseal bytes to the Cloudflare Worker.

    Only public spoiler-free metadata (sender, public hint, goal label) is attached
    for the landing page and link preview card — never the secret message or image.
    Returns (share_url, id).
    """
    base = normalize_worker_url(worker_url)
    endpoint = f"{base}/upload"
    headers = {
        "Content-Type": "application/octet-stream",
        "User-Agent": "AnkiSeal/1.0",
    }
    if (upload_key or "").strip():
        headers["X-AnkiSeal-Key"] = upload_key.strip()
    if (sender or "").strip():
        headers["X-AnkiSeal-Sender"] = urllib.parse.quote(sender.strip()[:80])
    if (hint or "").strip():
        headers["X-AnkiSeal-Hint"] = urllib.parse.quote(hint.strip()[:220])
    if (goal_label or "").strip():
        headers["X-AnkiSeal-Goal"] = urllib.parse.quote(goal_label.strip()[:80])

    req = urllib.request.Request(endpoint, data=blob, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("error", "")
        except Exception:
            pass
        raise LinkShareError(
            f"Upload failed (HTTP {exc.code}){': ' + detail if detail else '.'}"
        ) from exc
    except urllib.error.URLError as exc:
        raise LinkShareError(f"Could not reach your Worker URL:\n{exc.reason}") from exc
    except Exception as exc:
        raise LinkShareError(f"Upload failed: {exc}") from exc

    share_url = str(body.get("url") or body.get("rawUrl") or "").strip()
    share_id = str(body.get("id") or "").strip()
    if not share_url:
        raise LinkShareError("Worker response did not include a share URL.")
    return share_url, share_id


def download_seal_blob(
    raw_url: str,
    timeout: int = DEFAULT_TIMEOUT,
) -> bytes:
    """Download and verify a .ankiseal blob from a share link or direct URL."""
    dl_url = normalize_download_url(raw_url)
    req = urllib.request.Request(
        dl_url,
        headers={"User-Agent": "AnkiSeal/1.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            data = resp.read(MAX_DOWNLOAD_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise LinkShareError("This challenge link was not found or has expired.") from exc
        raise LinkShareError(f"Download failed (HTTP {exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise LinkShareError(f"Could not download challenge:\n{exc.reason}") from exc
    except Exception as exc:
        raise LinkShareError(f"Download failed: {exc}") from exc

    if len(data) > MAX_DOWNLOAD_BYTES:
        raise LinkShareError("Downloaded file exceeds the 5 MB safety limit.")
    if not data.startswith(MAGIC):
        raise LinkShareError("That link did not return a valid .ankiseal file.")

    # Verify HMAC signature before returning
    try:
        read_header(data)
    except SealFormatError as exc:
        raise LinkShareError(str(exc)) from exc
    return data


# ---------------------------------------------------------------------------
# Draw on Phone temporary relay sessions (15-min TTL on Cloudflare Worker)
# ---------------------------------------------------------------------------

def create_draw_session(
    worker_url: str,
    bg_color: str = "#f8f4ec",
    width: int = 800,
    height: int = 800,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """Create a short-lived phone drawing session; returns {code, url, pollUrl, imageUrl}."""
    base = normalize_worker_url(worker_url)
    payload = json.dumps({
        "bg": (bg_color or "#f8f4ec").strip(),
        "w": int(width or 800),
        "h": int(height or 800),
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/draw-session",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "AnkiSeal/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise LinkShareError(f"Could not start phone session (HTTP {exc.code}).") from exc
    except Exception as exc:
        raise LinkShareError(f"Could not reach AnkiSeal server:\n{exc}") from exc
    if not body.get("code") or not body.get("url"):
        raise LinkShareError("Server did not return a valid session.")
    return body


def poll_draw_session(worker_url: str, code: str, timeout: int = 10) -> dict:
    """Check whether the phone has uploaded a new drawing snapshot."""
    base = normalize_worker_url(worker_url)
    req = urllib.request.Request(
        f"{base}/draw/{urllib.parse.quote(code)}/poll",
        headers={"User-Agent": "AnkiSeal/1.0"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_draw_image(worker_url: str, code: str, timeout: int = DEFAULT_TIMEOUT) -> bytes:
    """Download the latest PNG drawn on the phone."""
    base = normalize_worker_url(worker_url)
    req = urllib.request.Request(
        f"{base}/draw/{urllib.parse.quote(code)}/image",
        headers={"User-Agent": "AnkiSeal/1.0"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        data = resp.read(MAX_DOWNLOAD_BYTES + 1)
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise LinkShareError("Phone drawing exceeds size limit.")
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise LinkShareError("Invalid PNG received from phone.")
    return data


def delete_draw_session(worker_url: str, code: str, timeout: int = 8) -> None:
    """Best-effort cleanup of a temporary phone drawing session."""
    try:
        base = normalize_worker_url(worker_url)
        req = urllib.request.Request(
            f"{base}/draw/{urllib.parse.quote(code)}",
            headers={"User-Agent": "AnkiSeal/1.0"},
            method="DELETE",
        )
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()):
            pass
    except Exception:
        pass
