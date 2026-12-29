# Deploy the AnkiSeal Share Worker (Free Tier — ~2 minutes)

This tiny Cloudflare Worker stores **already-encrypted `.ankiseal` blobs** in Cloudflare KV (no plaintext images or secret notes ever touch the server). Free tier handles ~14,000 challenges and 100k reads/day, and challenges auto-expire after 90 days.

## Option A — CLI (fastest)

```bash
cd cloudflare-worker
npx wrangler login
npx wrangler kv namespace create SEALS
```

Copy the `id` printed by Wrangler into `wrangler.toml` replacing `REPLACE_WITH_YOUR_KV_NAMESPACE_ID`, then deploy:

```bash
npx wrangler deploy
```

Wrangler will print your URL, e.g.:
`https://ankiseal-share.<your-subdomain>.workers.dev`

*(Optional)* Lock uploads so only you/friends with your key can create links (anyone with a link can still import):

```bash
npx wrangler secret put UPLOAD_KEY
```

## Option B — Cloudflare Dashboard (no terminal)

1. Go to **Storage & Databases → KV** → **Create namespace** named `SEALS`.
2. Go to **Workers & Pages → Create → Create Worker** → name it `ankiseal-share` → **Deploy**.
3. Click **Edit code**, paste the contents of `worker.js`, and click **Deploy**.
4. Go to **Settings → Bindings → Add → KV namespace**:
   - Variable name: `SEALS`
   - KV namespace: `SEALS`
5. *(Optional)* Add an encrypted **Secret** named `UPLOAD_KEY` under **Settings → Variables and Secrets**.

## Connect It in AnkiSeal

1. Open **`Tools → AnkiSeal → Settings…`** in Anki.
2. Paste your Worker URL (e.g. `https://ankiseal-share.<you>.workers.dev`) under **Share Links (Cloudflare Worker)**.
3. If you set `UPLOAD_KEY`, paste it there too — then click **Save Settings**.

Now **`+ Create → Seal & Copy Link`** creates a short shareable URL in one click, and your friends can paste it into **`Tools → AnkiSeal → Import from Link…`**!
