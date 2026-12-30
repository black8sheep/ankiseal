![AnkiSeal — Sealed Art Challenges](docs/screenshots/hero_banner.webp)

# AnkiSeal — Sealed Art Challenges | by black sheep

A calm, spoiler-free Anki add-on that lets you **seal any image or original drawing into an encrypted `.ankiseal` challenge** and share it with a friend. The artwork stays hidden until they finish their card goal — with **zero interruptions during reviews**.

- **Install on AnkiWeb:** https://ankiweb.net/shared/info/1772811968 (code **`1772811968`**)
- **Issues & Contact:** [GitHub Issues](https://github.com/black8sheep/ankiseal/issues)

---

## Key Features

- **Mystery Art Reveals** — Gradual mosaic-to-edge-first reveals keep the surprise intact until `100%`. Only passing reviews (*Hard* / *Good* / *Easy*) advance progress, while missed (*Again*) cards appear cleanly in red on the progress bar.
- **Create a Seal Studio** — Built-in drawing canvas with pen, brush, marker, highlighter, spray, eraser, shapes, text boxes, photo tracing, zoom/pan, clipboard paste, and a personal *My Drafts* gallery.
- **One-Click Link Sharing** — Send encrypted `.ankiseal` challenges as clean sealed-letter links via the bundled Cloudflare Worker backend (`cloudflare-worker/`). Only scrambled blobs are stored — never plaintext images or secret notes.
- **Receiver Controls the Decks** — Senders set the goal (`Review Sprint`, `Mature Cards`, or `Due-Zero Days`); receivers choose which of their own decks count.
- **Quiet Home Gallery** — Only finished (`100%`) pieces hang on the Gallery wall. Choose from 10 seamless photorealistic wall backgrounds, 10 frame styles, custom caption fonts & colors, pinch to zoom, hide the header bar, lock/unlock dragging, or collapse the Gallery into a compact **AnkiSeal** pill.
- **Zero External Python Dependencies** — Pure Python stdlib + Anki's built-in Qt/WebEngine. Reads progress silently from Anki's `revlog` (including synced mobile reviews).

---

## How It Works

### 1. Create & Share a Sealed Challenge

![Step 1: Create, share link, and unlock by studying](docs/screenshots/shot_steps.webp)

Click **+ Create** in the Gallery header (or `Tools → AnkiSeal → Create Challenge…`), draw or pick an image, set your goal & messages, and click **Seal & Copy Link** (or **Seal & Export File…**).

### 2. Progressive Mystery Reveals

![Step 2: Gradual mosaic-to-edge-first reveals](docs/screenshots/shot_reveal.webp)

Progress reads silently from your Anki review log. Switching back to Anki after copying an AnkiSeal link automatically prompts to import.

### 3. Customizable Gallery Wall

![Step 3: Hang finished seals on customizable walls](docs/screenshots/shot_gallery.webp)

Arrange finished seals freely, fit all artworks at `100%`, customize frames & backgrounds, and save unlocked originals as PNGs.

---

## Development

```bash
# Run unit tests (pure Python stdlib, no Anki required)
python3 -m unittest discover -s tests -v

# Build dist/ankiseal.ankiaddon
python3 build_addon.py
```

### Repository Layout

- `addon/` — Anki add-on source (`manifest.json`, Qt dialogs, storage, reveal engine, gallery & art studio UI)
- `cloudflare-worker/` — Optional self-hostable Cloudflare Worker for one-click encrypted link sharing (`DEPLOY.md`, `worker.js`, `wrangler.toml`)
- `preview/` — Standalone browser reveal lab (`preview/index.html`)
- `tests/` — Unit tests for sealing, progress tracking, storage, and link sharing
- `build_addon.py` — Packages `addon/` into `dist/ankiseal.ankiaddon`

### Note on `.ankiseal` Sealing

`.ankiseal` uses pure-Python stdlib compression, SHA-256 counter-mode scrambling, and an HMAC-SHA256 integrity tag so images and secret notes can't be accidentally peeked at in Finder/Explorer or unzip tools, with no third-party Python packages required inside Anki. It is honest anti-peek sealing rather than DRM.

---

**More by black sheep:** [UHub (Study Hub for UWorld)](https://ankiweb.net/shared/info/1774917853) · [Black Sheep](https://sleepblacksheep.org/?utm_source=github&utm_medium=readme&utm_campaign=ankiseal) · [Constellation](https://medconstellation.org/?utm_source=github&utm_medium=readme&utm_campaign=ankiseal) · [Gram Slam](https://gramslam.org/?utm_source=github&utm_medium=readme&utm_campaign=ankiseal)

**Support:** [Buy Me a Coffee](https://buymeacoffee.com/sleepblacksheep) · **License:** [`AGPL-3.0-or-later`](LICENSE)
