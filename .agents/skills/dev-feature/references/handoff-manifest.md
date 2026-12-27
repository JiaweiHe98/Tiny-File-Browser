# Factual Dev Handoff Manifest

> **Anti-Coaching Rule:** Record verifiable facts ONLY. Do **not** include subjective suggestions, opinions, or coaching on what edge cases the Independent Test Conversation should test.

- **Base branch / SHA (`origin/main`):** `<base_sha>`
- **Target branch / SHA (`dev`):** `<target_sha>`
- **Clean working tree verified:** `git status --porcelain` is empty (`yes` / `no`)
- **Remote sync:** `origin/dev` updated to `<target_sha>` (`yes` / `no`)

## Changed Files (`git diff --name-only <base_sha>..<target_sha>`)

- `<path>`

## Modified Public Contracts

*(List exact changes to CLI flags, HTTP endpoints/status codes, JSON/WebSocket schemas, UI selectors, keyboard shortcuts, or `localStorage` keys — or write `None`.)*

- `None`

## Approved Waiver IDs (`docs/waivers.json`)

*(List registered `WAIVER-vX.Y.Z-NN` IDs referenced by this change — or write `None`.)*

- `None`

## Baseline Verification Receipt (`dev`)

- **Command:** `python3 -BP scripts/verify.py --full --mode dev-provenance --base origin/main`
- **Result:** `<pass/fail>`, `<N> executed`, `<0> skipped`
- **Bundle check:** `python3 -BP scripts/build.py --check --stats` (`<disk B>` / `<gzip B>` / `<shell gzip B>`)
