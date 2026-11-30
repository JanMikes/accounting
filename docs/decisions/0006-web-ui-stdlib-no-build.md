# 0006 — Web UI: stdlib server, vanilla JS, no build step

- Status: accepted
- Date: 2026-11-30

## Context
The UI is a local, single-user tool. A build pipeline (npm, bundler) would add maintenance
surface for an autonomous agent with little benefit.

## Decision
`http.server.ThreadingHTTPServer` with a tiny router (`interfaces/web/api.py` holds pure
handler functions), one `index.html`, one `app.js`, one `app.css`, charts as inline SVG.
Security for a local server without auth: bind 127.0.0.1; reject foreign `Host` headers
(DNS rebinding); POST requires `Content-Type: application/json` and a same-origin `Origin`
(blocks CSRF from other sites); strict CSP; PDFs addressed by invoice number only.
Issuing from the web uses preview → confirm with the previewed number re-checked.

## Consequences
Zero JS dependencies and nothing to compile. If the UI grows substantially, revisit
(e.g. a small framework served as static files, still without a build step).
