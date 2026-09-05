# Frontend

```bash
npm install
npm run dev        # http://localhost:5173
```

Expects the Go API on `:8081` — vite proxies `/api/*` to it, so the app is
same-origin in dev and there's no CORS config to maintain.

Three views: **Build** (URL + plain-language description → confirm a preview
of real records), **Library** (clone an approved connector), **Mine**
(status of yours, and send drafts for review).

skill.md is generated server-side and never shown unless you open the
disclosure — users confirm extracted records, not YAML.
