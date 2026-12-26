# Agent Guidelines

## Repository Language Policy

- All repository artifacts — source code, comments, UI strings, docs, `README.md`, `CHANGELOG.md`, commit messages, and PR descriptions — MUST be written in English.
- Match the user's language in chat conversation only.

## Architecture & Zero-Runtime-Dependency Invariants

- **100% Python standard library at runtime:** Both bundled `file_browser.py` and dev execution (`PYTHONPATH=src python3 -m tfb`) MUST require zero third-party runtime dependencies. Build-time tooling is strictly limited to pinned `esbuild` declared in `package.json` (`devDependencies` only).
- **Never edit `file_browser.py` directly:** Make all changes under `src/tfb/` and regenerate via `python3 scripts/build.py`. Always verify byte-exact determinism with `python3 scripts/build.py --check`.
- **Flat bundled Python namespace:** `scripts/build.py` concatenates every module in `MODULE_ORDER` into a single standalone module. Prefix module-private helpers and constants uniquely (e.g., `_ARCHIVE_*`, `_EXIF_*`, `_WATCH_*`, `_IN_*`) and keep stdlib import aliases consistent across modules (e.g., `import datetime as _dt`).
- **Plain-HTTP / VPN security boundary:** Every read endpoint MUST run behind `_check_auth()` and enforce `resolve_browse_path()` confinement; every mutating endpoint MUST enforce `_check_auth()`, `_check_csrf()`, `_check_writable()`, and `resolve_entry_path()` (operating on symlinks themselves without dereferencing targets). Never add external CDN dependencies or outbound network calls in the frontend.

## Cold-Start Performance & Frontend Consistency Invariants

- **2-RTT boot & single pre-gzipped shell:** Never add extra startup HTTP round trips before the file table renders. Auxiliary endpoints (checksum, EXIF) MUST stay lazy on-demand; background watchers MUST hold 0 watches and consume 0 CPU when no client is connected.
- **WireGuard TCP window budget:** Keep cold `ShellAsset.gzip` comfortably below `~36 KB` (within 2 WireGuard MTU-1420 TCP congestion windows) and inspect `python3 scripts/build.py --stats` after every change.
- **Zero native dialogs & zero `<select>`:** Never call `window.alert()`, `window.confirm()`, `window.prompt()`, or render `<select>`; always use the themed `<dialog>` modals and `.tfb-dropdown` system.
- **Top-layer & cross-environment UI invariants:** Any floating UI triggered while a `<dialog>` is open (`#toast-container`, `#name-tooltip`) MUST reparent into the topmost open `<dialog>` (`.in-modal`) so it paints above `::backdrop`. Every UI change MUST preserve Light/Dark theme parity, `360px` mobile zero horizontal overflow, `prefers-reduced-motion: reduce`, and `--read-only` compatibility.

## Git Commit Identity (Mandatory)

Never create commits using a container or system default Git identity such as `Antigravity <noreply@github.com>` or any generic `noreply@github.com` address. On GitHub, `noreply@github.com` resolves to GitHub's `web-flow` account, making it difficult to track who authored and authorized a commit.

Do **not** hardcode any specific person's name or email in repository config or scripts. Always resolve the Git identity dynamically from the active developer's environment or currently signed-in GitHub account.

Before running `git commit` in a fresh environment or session:

1. If GitHub CLI (`gh`) is available, run `gh auth status` first so any container-managed GitHub integration syncs the signed-in account's Git identity into user-level config.
2. Check the effective Git identity and its source:
   ```bash
   git config --show-origin user.name
   git config --show-origin user.email
   ```
3. If `user.email` is already configured to a real developer address (not unset, not `noreply@github.com`, and `user.name` is not `Antigravity`), keep it as-is.
4. Otherwise (if `user.name`/`user.email` is unset or falls back to a container/system default such as `/etc/gitconfig` with `Antigravity` or `noreply@github.com`):
   - Derive the identity dynamically from the currently signed-in GitHub account and set it in repo-local Git config:
     ```bash
     git config user.name "$(gh api user --jq 'if (.name // "") != "" then .name else .login end')"
     git config user.email "$(gh api user --jq '"\(.id)+\(.login)@users.noreply.github.com"')"
     ```
   - If `gh` is not authenticated or cannot resolve the account, stop and ask the user for the `user.name` and `user.email` to use before committing.
5. After committing, verify the latest commit identity before pushing:
   ```bash
   git log -1 --format="%an <%ae> | %cn <%ce>"
   ```

## Branch, Confirmation & Release Workflow

- Always work on the single permanent `dev` branch (fast-forward/sync with `main` before starting new work, open a Pull Request into `main` rather than pushing directly to `main`, and **never delete `dev`** after merge).
- **Always obtain explicit user confirmation before running `git commit`, `git push`, opening/merging a PR, or creating release tags.**
- On every version release, synchronize: `VERSION`, `src/tfb/config.py`, `src/tfb/http_handler.py`, rebuilt `file_browser.py`, `tests/__init__.py`, `tests/test_fs_multipart.py`, `tests/test_frontend_build_and_http.py` (size guards), `CHANGELOG.md`, `docs/design.md`, `README.md`, `docs/upgrade-vX.Y.Z.md`, and all README screenshots.

## Release Screenshots (Mandatory on Version Changes)

- Whenever the project version changes (e.g., updating `VERSION` / `src/tfb/config.py`), regenerate **all** UI screenshots referenced in `README.md` (`docs/screenshots/*.png`, currently `main-view.png`, `bulk-and-actions.png`, `shortcuts-modal.png`, and `dark-mode.png`) against the rebuilt `vX.Y.Z` bundle so every screenshot matches the new version badge and current UI.

## Verification & Testing Gate (Mandatory)

- Before finishing any code task, verify:
  - `python3 scripts/build.py --check` exits `0` and `python3 scripts/build.py --stats` fits approved ceilings.
  - `node --check` passes on frontend JS sources.
  - `python3 -m unittest -v test_file_browser.py` passes 100% with **`0 skipped`** (Playwright real-browser E2E MUST run, with zero uncaught page/console errors and zero unexpected native browser dialogs).
- Every new backend/frontend feature MUST ship with unit, HTTP/API (including error, auth, and read-only paths), and Playwright E2E coverage (desktop + `360px` mobile + Light/Dark).
