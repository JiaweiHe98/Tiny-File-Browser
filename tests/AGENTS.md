# Test Suite Guidelines (`tests/` & `test_file_browser.py`)

> **Scope:** Applies to Test-Code Paths (`tests/**/*.py` and root `test_file_browser.py`).  
> **Canonical Docs:** [Root AGENTS.md](../AGENTS.md) · [Dev/Test Workflow](../docs/architecture/dev-test-workflow.md) · [Budgets SSOT](../docs/architecture/budgets.json) · [Waivers](../docs/waivers.json)  
> **Governance:** **`tests/AGENTS.md` itself is Governance-Protected** and NOT writable by the Test Agent on `test`.

---

## Test Suite Catalog

- Root `test_file_browser.py` — unittest discovery entrypoint (`loader.discover(..., pattern="test_*.py", ...)`)
- `helpers.py` — shared `ServerCase`, `BUNDLE` loader, HTTP/JSON/multipart/WebSocket harness
- `test_fs_multipart.py` — path confinement, symlink semantics, Range parsing, multipart parsing, version parity
- `test_http_api.py` — directory listing, search, save/mkdir/rename/move/copy/delete, thumbs, snippets, diff, auth & read-only APIs
- `test_transfers_archive.py` — Range/206/416, `sendfile`, atomic uploads, streaming ZIP/TAR archives
- `test_ws_security_cli.py` — WebSocket framing, CSRF, `--read-only`, `--token`, CLI/NIC binding, watcher, EXIF guards, canonical `/_tfb/*` security matrix
- `test_frontend_build_and_http.py` — HTML minifier, esbuild compile + `node --check`, determinism/ceilings, shell gzip/ETag/304, `TCP_NODELAY`
- `test_edge_cases_and_cli.py` — dev/bundle parity, API edge cases, static dialog/`<select>` checks, WS Ping heartbeat, CLI errors
- `test_cross_storage.py` — `CrossStorageAndCliTests`: multi-storage capabilities (APFS/HFSX/FAT32/exFAT), coarse timestamps (`C01`), real `curl` CLI matrix (`C03`), Unicode normalization move (`C06`)
- `e2e_harness.py` — `_SubprocessServer`, `E2EBaseCase` (single Playwright skip & `_open_page` listeners)
- `test_e2e_core_layout.py` — `E2ECoreLayoutTests`: boot, theme, toolbar, scroll cues, breadcrumbs, layout shift
- `test_e2e_crud_upload.py` — `E2ECrudUploadTests`: CRUD, WS sync, readonly/token, upload dock/FIFO, confirm/copy
- `test_e2e_views_dnd.py` — `E2EViewsDndTests`: selection, 2-RTT/ZIP/menus, picker, DnD, Card/marquee/mobile
- `test_e2e_preview_diff.py` — `E2EPreviewDiffTests`: preview, toast/SHA/EXIF, FS sync, zoom/Gallery/Hex, Diff, Edit
- `test_e2e_cross_storage.py` — `E2ECrossStorageTests`: Playwright E2E across mounted volumes (APFS/HFSX/FAT32/exFAT) and Linux (`D01`/`D03`/`D05`/`D07`/`D08`/`D09`/`D10`)
- `test_agent_framework.py` — positive/negative self-tests for guardrails, integrity, hooks, `verify.py`, screenshots

---

## Independent Test/QA Role (`test` Branch)

- **Fresh conversation required:** Run QA inside a brand-new Independent Test Conversation on permanent branch `test` with zero Dev-session history.
- **Strict Test-Code Paths ONLY:** Never edit `src/tfb/`, non-`tfb` paths under `src/`, `file_browser.py`, `scripts/`, `package*.json`, `.agents/`, `.github/`, `**/AGENTS.md`, `docs/`, or root metadata on `test`.
- **Two-Pass Protocol:**
  1. **Pass 1 (Opaque-Box):** Read only the spec, living docs, `AGENTS.md`, and the Factual Dev Handoff Manifest to build a Requirements-to-Test Traceability Plan.
  2. **Pass 2 (White-Box Diff Audit):** Inspect `git diff <base>..<target>` to add adversarial tests covering missed branches, security guards, and fixture-hardcoding risks.
- **Defect loop:** When a bug is found, commit a failing regression test on `test` (`test_repro_sha`) and issue a Structured Defect Report. Dev reproduces read-only on `dev` via `python3 -BP scripts/verify.py --run-from-ref test --test <dotted_path>` and fixes `src/tfb/`. Push `origin/dev` before pushing resynced `test` (`git merge --no-edit dev`).
- **5-Layer Coverage Bar:** Cover (1) Unit & Boundary, (2) HTTP/API & Security (incl. canonical `/_tfb/*` Endpoint Security Matrix with the `POST /_tfb/api/archive` read-only-safe exception), (3) Bundle Parity & CLI, (4) Playwright E2E (desktop + `360px` + Light/Dark + `--read-only` + `prefers-reduced-motion` + `.in-modal` geometry + zero console errors / dialogs / non-loopback requests), and (5) Adversarial & Regression.

---

## Anti-Shortcut & `0 skipped` Iron Rules

- **`0 skipped`, `0 failures`, `0 errors`:** All final runs must execute real Playwright E2E and `node --check` (`TFB_REQUIRE_E2E=1`, `TFB_REQUIRE_NODE=1`).
- **Banned shortcuts:** Zero new `@unittest.skip` / `skipIf` / `skipUnless` / `skipTest` / `expectedFailure`; zero empty/assertion-less/tautological tests; zero direct early `return` in `test_*` bodies; zero swallowed `except: pass` / `except Exception: pass` in test classes/methods; zero arbitrary `time.sleep()` in E2E `test_*` methods; zero unreviewed `allow_console_errors=True` (keyword or positional); zero mocking/rebinding of `sync_playwright`, security/dispatch guards, or path confinement; zero duplicate `ClassDef` / `def test_*` names; zero module-level `def load_tests` inside `tests/test_*.py`.
- **Waivers:** Any intentional test deletion, rename, security-assertion relaxation, or floor reduction requires a Human-approved entry in [docs/waivers.json](../docs/waivers.json).
- **No stdlib shadowing:** Never name a test helper after a stdlib module, `sitecustomize`, or `usercustomize`.

## Commands

- Targeted run: `python3 -BP -m unittest tests.<module>`
- Full discovery: `python3 -BP -m unittest -v test_file_browser.py`
- Full gated run: `python3 -BP scripts/verify.py --full`
