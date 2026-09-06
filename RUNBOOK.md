# Running the whole thing

What works today: scrape → sandbox → pipeline → embeddings → connector
builder → approval → moodboard.

## One-time setup

```bash
cp env.example .env
# fill in JWT_SECRET and SECRETS_KEY:
#   openssl rand -base64 48   # JWT_SECRET
#   openssl rand -base64 32   # SECRETS_KEY
```

**LLM credentials.** The connector builder and the metadata mapper call a
model. Either works:

```bash
# A) Anthropic
ANTHROPIC_API_KEY=sk-ant-...

# B) anything OpenAI-compatible, including a local Ollama — no key needed
LLM_PROVIDER=openai
LLM_BASE_URL=http://ollama:11434/v1
LLM_MODEL=qwen2.5:3b
```

For (B):

```bash
docker compose --profile local-llm up -d ollama
docker exec ollama ollama pull qwen2.5:3b
```

It sits behind a compose profile so it only starts when you ask for it —
it's a ~2GB image plus model weights that most runs don't need.

Everything except the builder works with no credentials at all.

## Start

```bash
./scripts/dev.sh up          # infra, migrations, workers, the 3 Go services
cd frontend && npm install && npm run dev
```

Then <http://localhost:5173>. `./scripts/dev.sh status` shows what's up,
`down` stops the Go services.

Go services run on the host because `runner` shells out to the local docker
CLI to launch per-job sandboxes — containerising it would mean mounting the
docker socket for no benefit.

## The flow

### 1. Sign up
Any email + 8-char password. First account is a normal user.

### 2. Build a connector — **Build** tab
Paste a listing page and say what you want in plain English:

```
https://books.toscrape.com/
the book title, price and cover image for each product
```

"Read this page" fetches it **inside the sandbox** (a user-supplied URL is
exactly the untrusted input the sandbox is for), asks the model for
selectors, validates them against that page, and extracts real records.

The confirm screen shows those records as cards. That's the point: you're
confirming data you can see, not a selector you can't evaluate. The
generated `skill.md` is behind "View the generated configuration" — you
never need to read it.

Saving creates a **draft** and sends it for review. Generation never
bypasses approval.

Or skip all that: **Library** → "Use this" on an already-approved connector.
It's runnable straight away — an unmodified copy of a vetted config, on a
domain already allowlisted, has nothing left for a reviewer to assess.

### 3. Approve it — needs an admin

There's no way to make the first admin except SQL (no bootstrap flow yet):

```bash
docker compose exec postgres psql -U scraper -d scraper \
  -c "UPDATE users SET role='admin' WHERE email='you@example.com';"
```

Sign out and back in — the role is baked into the JWT.

```bash
BASE=http://localhost:8081
TOK=$(curl -sS -X POST $BASE/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"yourpassword"}' | jq -r .token)

curl -sS $BASE/admin/connectors -H "Authorization: Bearer $TOK" | jq
curl -sS $BASE/admin/connectors/<id> -H "Authorization: Bearer $TOK" | jq

# risk_tier is required and has no default: it's what unlocks stealth mode,
# so it must be a deliberate human decision (§6a).
curl -sS -X POST $BASE/admin/connectors/<id>/approve \
  -H "Authorization: Bearer $TOK" -H 'Content-Type: application/json' \
  -d '{"risk_tier":"green"}'
```

Approval opens egress immediately — the response carries `"egress": "open"`.
That covers the connector's domain plus any `extra_domains` it declares (the
image CDN, the API a client-rendered listing fetches from), which is why a
real storefront comes back with pictures and not just names and prices. The
orchestrator's 30s tick stays as the backstop that also expires old grants.

There is no admin **UI** yet — the API is what enforces the boundary.

### 4. Run it

```bash
curl -sS -X POST $BASE/jobs -H "Authorization: Bearer $TOK" \
  -H 'Content-Type: application/json' -d '{"connector_id":"<id>"}'

curl -sS $BASE/jobs/<job-id> -H "Authorization: Bearer $TOK" | jq
```

Each job runs in its own ephemeral container — memory/CPU/pids capped,
seccomp applied, no route anywhere except the egress proxy. Records land
normalized and deduped; CLIP embeddings and moderation follow on the `ml`
queue a moment later.

Watch it: `docker compose logs -f worker-scrape worker-ml`

### 5. Moodboard — **Boards** tab
Create a board → **Add items** → click to place. Drag, scale, rotate;
layout autosaves. Click an item for its fields, palette and source link.

**Arrange by similarity** orders tiles by CLIP embedding distance. Because
CLIP puts images and text in one space, a mixed board still groups
sensibly. Items still awaiting enrichment keep their position.

Export **PNG** or **PDF**.

## Verifying the security properties

```bash
# private/loopback/metadata addresses are refused at the proxy, not in app code
docker run --rm --network agentic-scrapper_sandbox \
  -e http_proxy=http://egress-proxy:3128 curlimages/curl \
  -sS -o /dev/null -w '%{http_code}\n' http://169.254.169.254/   # 403

# a domain nobody approved
docker run --rm --network agentic-scrapper_sandbox \
  -e https_proxy=http://egress-proxy:3128 curlimages/curl \
  -sS -o /dev/null -w '%{http_code}\n' https://www.wikipedia.org/  # 403

# stored assets are not world-readable (drop the ?signature)
curl -sS -o /dev/null -w '%{http_code}\n' \
  http://localhost:9000/scraped-assets/<key>                       # 403
```

## Tests

```bash
cd worker && docker run --rm -v "$PWD":/app -w /app python:3.12-slim \
  bash -c "pip install -q -r requirements-dev.txt && python -m pytest -q"   # 104
cd gateway && go test ./... && go vet ./...
cd frontend && npm run build
```

## Known gaps

- **No admin UI** — review is API-only.
- **No admin bootstrap** — the first admin needs the SQL above.
- **No pre-approval dry-run.** The builder's probe covers most of it; an
  admin can't yet run a sandboxed sample from the review screen.
- **Text records aren't moderated.** Different model, unsettled policy for
  scraped prose, and nothing can reach another user's records while boards
  are private. Revisit when sharing ships.
- **Tier 4 (browser-use) isn't built** — see the plan's Phase 11.
- **Obscura can't render every SPA.** It works on server-rendered and
  simpler JS pages, but a heavy client-side app (Next.js App Router with
  streamed RSC payloads, for one) can crash its engine — the page comes back
  as the site's own "Something went wrong". Those pages need real Chromium.
  See "Sites that don't work yet" below.

## Sites that don't work yet

Client-rendered storefronts where the data never reaches the DOM. Example:
a Next.js App Router site streams products inside `self.__next_f` script
payloads. Tier 1 sees a shell (124 chars of text in 306KB of HTML), and
Obscura's engine throws while executing the app, so tier 2 renders nothing
either. The data IS in the page — just not anywhere a CSS selector can
reach.

Fixing it properly means a real Chromium fallback for tier 2 when Obscura
returns an error or an empty render. That reverses part of the Phase 4
footprint tradeoff, so it's a deliberate call rather than a silent one.
- **Editing `worker/` isn't enough for the sandbox.** Celery workers pick up
  the bind mount, but ephemeral sandbox containers run the baked image:
  `docker compose build worker-scrape` after changing scraper code.
