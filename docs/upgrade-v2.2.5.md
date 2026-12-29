# Tiny File Browser v2.2.5 — Cross-Storage Data Integrity, Snapshot Consistency & Reliability Upgrade Plan

> **Current Step:** `Release-A` (synced, awaiting `Release-B` sign-off) | **Progress:** `Prep-A ✓` · `Prep-B ✓` · `Wave 1a ✓` · `Wave 1b ✓` · `Wave 1c ✓` · `Wave 1d ✓` · `Wave 2a ✓` · `Wave 2b ✓` · `Wave 2c ✓` · `Wave 2d ✓` · `Wave 3a ✓` · `Wave 3b ✓` · `Release-A ✓` · `Release-B ▶` · `Release-C ○`  
> **Baseline:** `v2.2.4` (`84e4a0c9b2888983733818b76e18e5ae15f9dc73`; bundled `file_browser.py` SHA-256 `41286f1c188e6d5d1324c5124179498653db9f219d6b1be9ed63c2190d63e499`; post-tag `dev` doc/governance prep `0cd0e22`, `436894b` with zero runtime delta; archived plan: [archive/upgrade-v2.2.4.md](archive/upgrade-v2.2.4.md))  
> **Audit Sources:** [audits/audit-v2.2.4.md](audits/audit-v2.2.4.md) (`26` A/C findings: `11 P0`, `11 P1`, `4 P2`; `6` remaining risks `R1`–`R6`) · [audits/audit-v2.2.2.md](audits/audit-v2.2.2.md) (`47` historical regression controls `01`–`47`)  
> **Target:** `v2.2.5` (Cross-Storage Data Integrity, Snapshot Consistency & Honest Refusals)  
> **Workflow:** 4-role disjoint path governance + permanent `main`/`dev`/`test` branches + Two-Pass independent QA + canonical `Prep -> Wave -> Release` lifecycle ([architecture/dev-test-workflow.md](architecture/dev-test-workflow.md))  
> **Budgets & Waivers:** [architecture/budgets.json](architecture/budgets.json) · [waivers.json](waivers.json)

---

## 1. Executive Summary, Approved Decisions & Hard Invariants

Independent verification against `v2.2.4` (`84e4a0c`) confirmed all **26 A/C findings** (`11 P0`, `11 P1`, `4 P2`) documented in [audits/audit-v2.2.4.md](audits/audit-v2.2.4.md). While `v2.2.4` closed the headline single-host defects from `v2.2.2`, six systemic gaps remained: single-Linux mocked storage testing instead of real FAT32/HFSX/APFS images, point-by-point patching leaving adjacent paths asymmetric (`Copy` vs `Move`, `Move` Pass-2 vs `Delete`, `xhr.error` vs `abort`, multipart vs raw upload), external in-place rewrite races during open reads/saves/copies, spec-vs-code drift (strong `ETag` above `2 MiB` and missing queued save snapshot text), path-string staging ownership breaking across parent renames, and unreviewed legacy surfaces (`curl -C -`, Unicode line separators in `diff.py`).

**Release hold gate:** Hold the writable `v2.2.5` release until:
- All **11 `P0` findings** (`A02`, `A03`, `A04`, `A05`, `A06`, `A07`, `A08`, `C01`, `C02`, `C03`, `C08`) have independent evidence proving data preservation or safe refusal across all affected entry points. A disclaimer alone is insufficient for any `P0`.
- All **11 `P1` findings** (`A01`, `A09`, `A10`, `A11`, `A12`, `A14`, `A15`, `C04`, `C05`, `C06`, `C07`) are corrected or enforced behind a visible, bounded safe refusal preventing misleading success or unintended scope.
- All **4 `P2` findings** (`A13`, `A16`, `A17`, `A18`) resolve their contract, build reproducibility, or fixture assumptions with regression checks.
- All **6 combined interaction test groups** (Section 3.4) pass, historical controls `01`–`47` and remaining risks `R1`–`R6` are dispositioned, and `python3 -BP scripts/verify.py --full` passes with **`0 skipped`**.

Protect the last complete copy first. Refusing an unsafe operation honestly is acceptable; silently losing bytes, acting on an unreviewed object, or reporting success for an incomplete result is a release blocker.

### 1.1 Human-Approved Architectural Decisions

All seven architectural and verification decisions for `v2.2.5` are approved as follows:

1. **External Concurrent-Writer & Snapshot Boundaries (`A02`, `A03`, `C02`, `A07`, `A08`):**
   - `A02` (Save): Re-verify complete `stat` (`st_dev`, `st_ino`, `st_size`, `st_mtime_ns`, `st_ctime_ns`) plus content SHA-256 immediately before `os.replace()`, holding both the in-process directory lock and best-effort POSIX advisory locking (`fcntl.flock` where available). Document the irreducible kernel window for non-cooperating external writers in [architecture/security-model.md](architecture/security-model.md).
   - `A03` (cross-device Move): **Forbid blind `shutil.rmtree(src)` on `EXDEV` directory moves.** Copy and verify each leaf file against unchanged source identity/content before unlinking that individual leaf; remove directories solely with `os.rmdir()`. Any modified or newly added descendant stays intact on disk and triggers an explicit `partial_source_retained` per-item result.
   - `C02` (Copy): Verify pre/post full `fstat` and exact byte count (plus SHA-256 comparison on coarse-timestamp volumes) for every copied file, with at most 1 bounded retry; destroy unverified staging files and return `409 Conflict` on persistent drift.
   - `A07` (streaming ZIP/TAR): Record complete member `stat` during `preflight_archive_items()`, match identity at member open, and verify full `fstat` (including `st_mtime_ns` and `st_ctime_ns`, not `st_size` alone) after streaming. On drift, invoke `chunked.abort()` and `self.close_connection = True` without emitting a ZIP Central Directory, TAR EOF blocks, gzip trailer, or chunk `0\r\n\r\n` terminator.
   - `A08` (pinned Range downloads): For files `<= 2 MiB` with strong ETags, serve requested `Range` bytes directly from the verified in-memory snapshot buffer read during hashing (eliminating in-place rewrite splicing completely). For files `> 2 MiB`, emit weak `W/` ETags (blocking unsafe `If-Range`/`If-Match` `206` splicing while preserving `preview-hex.js` weak-validator notice and `> 4 GiB` sparse pagination) and withhold the final streamed byte until a final `fstat` check succeeds so mid-stream edits abort short of `Content-Length`.

2. **Strict Token Separation & Coarse-Timestamp Storage Safety (`A01`, `C01`):**
   - Retain the existing `"v1:file:"` prefix (compatibility with existing tests) while strictly distinguishing 7-colon content-bound tokens (`make_content_rev`) from 6-colon metadata entry tokens (`make_entry_rev`).
   - Require a full-edit content-bound token exclusively on `/_tfb/api/save`; reject metadata entry tokens, partial preview tokens, and snippet tokens with `409 Conflict` (rolled out via Plan A: additive in `Wave 1a`, test caller updates in `Wave 1b`, strict lock in `Wave 1c`).
   - Keep `api_list` fast (zero directory-wide hashing on cold boot for 2-RTT startup). Add cached per-`st_dev` volume capability probing (`case_insensitive`, `unicode_normalizing`, `coarse_timestamps`, `supports_hardlink`, `supports_rename_noreplace`).
   - On coarse-timestamp volumes (FAT32 2 s / HFSX 1 s), bind destructive mutations (`delete`, `rename`, `move`) on regular files (`<= 2 MiB`) to content-bound verification before mutating disk; when a large file exceeds the digest cutoff and storage cannot rule out same-size in-place writes, explicitly disclose or refuse unsafe silent destruction.
   - Emit weak `W/` ETags for all files `> 2 MiB` in `src/tfb/http_transfer.py` so `If-Range`, `If-Match`, and `If-None-Match` never treat metadata-only tags as strong validators.

3. **macOS Resource Fork & Extended-Attribute Preservation (`C08`):**
   - Implement using 100% Python standard library: `os.listxattr`/`os.getxattr`/`os.setxattr` on Linux, and Darwin libc via `ctypes` plus `..namedfork/rsrc` on macOS (zero third-party runtime packages).
   - Before destructive publication in Edit/Save (including unchanged-text Save) and before source removal in cross-device Move, detect non-empty resource forks and safe user extended attributes (excluding platform-managed security/ACL/quarantine keys), copy them to staging, and independently read them back to verify byte parity.
   - If the destination cannot store required secondary streams (for example, APFS to FAT32) or verification fails, stop before replacement or source deletion and preserve both the original object and any draft.
   - Align `os.utime` timestamp preservation between standalone-file and tree Copy/`EXDEV` Move, and explicitly document semantics for Overwrite uploads, ordinary Copy, and hard-link sharing in [architecture/backend-and-api.md](architecture/backend-and-api.md).

4. **Genuine No-Clobber Publication Without Silent `os.replace` Fallback (`A05`):**
   - Standardize a cross-platform atomic no-clobber publication chain: Linux `renameat2(RENAME_NOREPLACE)` -> macOS `renameatx_np(RENAME_EXCL)` via `ctypes` -> POSIX `os.link` + `os.unlink`.
   - When a linkless filesystem (such as FAT32) rejects all atomic no-clobber primitives, **refuse** `skip`/`rename` publication with an explicit actionable error (`409` or `501`, `code: "no_clobber_unsupported"`) instead of silently falling back to TOCTOU `exists() + os.replace()`.

5. **Safe Default `Copy curl command` (`C03`):**
   - Remove blind `-C -` automatic continuation from `copyCurlCommand()` in `src/tfb/static/js/uploads-core.js`.
   - Emit a non-clobbering command that checks the target filename does not already exist, downloads via `curl -fL` to a temporary `.part` file, and commits without overwriting (`mv -n` / explicit refusal if the local file already exists), eliminating silent cross-file prefix splicing and `416` exit-`0` false success.

6. **Recursive Deletion Scope & API Contract Alignment (`A13`, `A16`):**
   - `A13`: Standardize directory deletion semantics as "root identity verified + removes all descendants present at execution time," disclosed explicitly in the Delete confirmation `<dialog>` and [architecture/backend-and-api.md](architecture/backend-and-api.md).
   - `A16`:
     - Enforce `expected_kind` strictly on Rename, Move, and Delete (additive in `Wave 1a`, Plan A test updates in `Wave 1b`, strict `428 Precondition Required` lock in `Wave 1c`).
     - Clarify `If-Match` write-header fallback: return explicit `409` with `code: "etag_not_revision"` when a quoted download ETag is supplied instead of a TFB revision token, preserving valid revision-token callers.
     - Remove silent `.strip()` in `safe_child()`; reject names with leading or trailing whitespace with `400 Bad Request` (aligned with uploads).
     - Document and clarify `can_load_full_edit` as eligibility to attempt full-edit fetch (strict full-buffer UTF-8 validation remains enforced on `?mode=edit`).

7. **GitHub Actions macOS `hdiutil` CI Matrix & `Prep-B` Governance Prep (`A17`, `A18`, `WAIVER-v2.2.5-01`):**
   - Add a GitHub Actions macOS job in `.github/workflows/ci.yml` that mounts temporary disposable `hdiutil` APFS, case-sensitive HFSX, and FAT32 disk images (distinct `st_dev`) to exercise real cross-device moves (`A03`), coarse-timestamp collisions (`C01`), resource forks/xattrs (`C08`), linkless no-clobber (`A05`), Unicode normalization collisions (`C06`), macOS build reproducibility (`A17`), and capability-aware fixtures (`A18`).
   - Upgrade `.agents/skills/independent-testing/SKILL.md` and `.agents/skills/independent-testing/references/{traceability-matrix,evidence-report}.md` in `Prep-B` to mandate verbatim `docs/audits/` reading in Pass 1, enforce an anti-mock-only Layer 5 rule (real concurrent writers, forwarding proxy, real external CLIs, real mounted volumes), require a per-ID disposition table, and require an explicit untested-environments section.
   - Record unavailable environments (Windows, production network shares, sudden power loss, physical device removal) explicitly as release boundaries — never count them as passing.
   - Register Human-approved `WAIVER-v2.2.5-01` (`category: "budget-ceiling"`) in `Prep-B` (isolated Governance commit) raising planned artifact ceilings from current `360 / 124 / 64 KiB` (`368,640 / 126,976 / 65,536 B`, with only `8,875 B` disk headroom left at `359,765 B`) to `420 / 146 / 72 KiB` (`430,080 / 149,504 / 73,728 B`). *(Planned `Prep-B` target only — [architecture/budgets.json](architecture/budgets.json) remains the single machine-readable source of truth until updated in `Prep-B`.)*

### 1.2 Non-Negotiable Project Invariants

1. **100% stdlib runtime & single-file parity:** Both `file_browser.py` and `PYTHONPATH=src python3 -m tfb` stay zero-third-party-runtime-dependency. Build tooling remains pinned strictly to `esbuild@0.28.2` (`devDependencies` only). Never hand-edit `file_browser.py`; rebuild via `python3 -BP scripts/build.py` and check with `python3 -BP scripts/build.py --check --stats`.
2. **Flat bundled namespace & AST invariants:** Keep unique module-private prefixes (`_FS_*`, `_ARCHIVE_*`, `_DIFF_*`, `_WATCH_*`, `_IN_*`, `_HTTP_*`, `_EXIF_*`). Keep `class FileBrowserHandler`, `_route_get`, and `_route_post` directly inside `src/tfb/http_handler.py`, preserving the read-only-safe `POST /_tfb/api/archive` exception before `_check_writable()`.
3. **2-RTT cold boot & zero idle watches:** No extra startup round trips before the file table renders. Auxiliary endpoints and directory-wide content hashing stay lazy on-demand; `DirectoryWatcher` holds `0` OS watches and consumes `0` CPU with no connected WebSocket client.
4. **Frontend & top-layer consistency:** Maintain `0` cross-file JS forward refs, mandatory `src/tfb/static/manifest.json`, zero native dialogs (`alert`/`confirm`/`prompt`), zero `<select>`, zero external CDN/non-loopback requests, `.in-modal` reparenting inside open `<dialog>` modals, Light/Dark parity, `360px` mobile zero horizontal overflow, `prefers-reduced-motion: reduce`, and `--read-only` compatibility.
5. **4-role governance, canonical naming & `0 skipped`:** Never mix Governance-Protected edits with runtime `src/tfb/**` edits in one commit. Never edit `tests/` on `dev`. Always push `origin/dev` before `test`. Use Merge-Commit-only (`--no-ff`) PRs and follow `Prep-A/B -> Wave Na/Nb -> Release-A/B/C` per [architecture/dev-test-workflow.md](architecture/dev-test-workflow.md). Every wave passes `python3 -BP scripts/verify.py --full` with `0 skipped`.

---

## 2. Five Cohesive Architectural Workstreams

Workstreams follow the audit's five-stage dependency order: contain immediate unsafe operations -> unify object/revision/destination identity -> harden publication/cleanup/secondary streams -> guarantee streamed/exported representation fidelity -> complete cross-platform CI, fixtures, and boundary evidence.

### Workstream 1 — Immediate Containment & Contract Alignment (`C03`, `A06`, `A10`, `A13`, `A16`)

**Modules:** `src/tfb/static/js/uploads-core.js`, `src/tfb/static/js/preview-modal.js`, `src/tfb/static/js/menus.js`, `src/tfb/fs.py`, `src/tfb/http_api_read.py`, `src/tfb/http_api_write.py`, `src/tfb/http_handler.py`

- **Non-clobbering curl command (`C03`):** Remove `-C -` from `copyCurlCommand()`. Guard against pre-existing destination files, stream to a `.part` temporary file with `curl -fL`, and move into place without replacing any existing file.
- **Immutable queued save snapshot (`A06`):** Store `{ submittedText, expectedRev, eol, bom, exitAfterSave, breakHardLinks, sessionId }` when queueing an overlapping save in `preview-modal.js`. Drain strictly with the frozen `submittedText` rather than re-reading `textarea.value`; keep edits typed afterward (`C`) dirty and unsaved.
- **Draft-preserving failed conflict reload (`A10`):** In `loadTextPreview()`, do not clear `state.previewEditing`, editor DOM, or the dirty marker until the replacement fetch returns `200 OK` and decodes cleanly. On `404`, conflict, or network failure during Reload latest, keep the draft editable and recoverable (Retry, Copy, Save as copy).
- **Explicit recursive delete scope (`A13`):** Disclose in the Delete `<dialog>` confirmation text that deleting a folder removes all descendants present at execution time (including items added after the list loaded), matching the documented contract.
- **Unified API & filename contracts (`A16`):** Reject leading/trailing whitespace in `safe_child()` with `400 Bad Request`; emit explicit `code: "etag_not_revision"` when a quoted download ETag is passed via `If-Match` to write endpoints; tighten `expected_kind` enforcement on Rename/Move/Delete (Plan A in `Wave 1b`, `428` lock in `Wave 1c`); clarify `can_load_full_edit` in API docs.

### Workstream 2 — Volume Capabilities, Identity Tokens & Destination Binding (`A01`, `A02`, `A04`, `C01`, `C05`, `C06`, `C07`, `A09`)

**Modules:** `src/tfb/fs.py`, `src/tfb/http_api_read.py`, `src/tfb/http_api_write.py`, `src/tfb/http_upload.py`, `src/tfb/http_transfer.py`, `src/tfb/static/js/picker.js`, `src/tfb/static/js/dnd.js`, `src/tfb/static/js/uploads-queue.js`, `src/tfb/static/js/uploads-core.js`

- **Cached volume capability probe (`C01`, `C06`, `A05`):** Add a per-`st_dev` probe helper in `src/tfb/fs.py` distinguishing five independent booleans: `case_insensitive`, `unicode_normalizing`, `coarse_timestamps`, `supports_hardlink`, and `supports_rename_noreplace` (cleaning up probe files through active-staging registration). Stop gating Unicode NFD normalization on `case_insensitive` so case-sensitive normalizing volumes (HFSX) detect `café` (NFC) vs `café` (NFD) collisions before mutating any item (`C06`).
- **Directory identity token (`C07`, `A09`):** Emit `dir_id` (format `d1:<dev_hex>:<ino_hex>`, intentionally omitting directory `mtime` so sequential items within the same batch do not invalidate one another) from `api_list` and `inspect_entry()` for directories. Carry and verify `expected_dest_id` on `/_tfb/api/move` and `/_tfb/api/copy` (`picker.js`, `dnd.js`, `C07`) and `X-TFB-Dest-Id` on uploads (`uploads-queue.js`, `http_upload.py`, `A09`). Reject replaced destination directories before mutation or source removal.
- **Strict content-bound Save & coarse-timestamp protection (`A01`, `C01`, `A02`):**
  - Keep `"v1:file:"` prefix while requiring a 7-colon content-bound token strictly on `/_tfb/api/save` (rejecting 6-colon metadata/preview/snippet tokens via Plan A -> `Wave 1c`).
  - On coarse-timestamp volumes, bind `delete`, `rename`, and `move` on regular files (`<= 2 MiB`) to content-bound digest verification before mutation, refusing or flagging unverifiable `> 2 MiB` entries.
  - Upgrade `http_transfer.py` to emit weak `W/` ETags for all files `> 2 MiB` (matching the original `v2.2.4` intent).
  - In `api_save_text()` (`A02`), acquire advisory `fcntl.flock` where supported alongside `get_dir_lock()` and re-verify full `stat` and content hash right before `os.replace()`.
- **Symmetric source & Pass-2 revalidation (`A04`, `C05`):**
  - Revalidate every `api_move` source's `(kind, rev)` and destination `dir_id` inside `get_dir_lock()` immediately before moving each item (`A04`), never escalating a file selection to a directory move. Return `completed` / `conflict` / `unattempted` per item.
  - Bind Copy source `(kind, rev)` preconditions in `picker.js`, `dnd.js`, and `api_copy()` (`C05`), revalidating before each item and preventing unreviewed file-to-directory expansion (Plan A in `Wave 1b`, `428` lock in `Wave 1c`).

### Workstream 3 — Descriptor Staging, Atomic No-Clobber, Secondary Streams & Safe Cross-Device Moves (`A03`, `A05`, `C02`, `C04`, `C08`)

**Modules:** `src/tfb/fs.py`, `src/tfb/http_api_write.py`, `src/tfb/http_upload.py`, `src/tfb/archive.py`, `src/tfb/watcher.py`

- **Inode-keyed staging ownership & active-parent guard (`C04`):** Key `_FS_ACTIVE_STAGING` by `(st_dev, st_ino)` (populated immediately upon `O_CREAT | O_EXCL`) rather than resolved pathname strings so renaming an ancestor never hides active staging files from listings/Copy/archives. Keep an open `parent_fd` (`O_RDONLY | O_DIRECTORY`) during active uploads so cleanup unlinks by exact name/inode via `os.unlink(..., dir_fd=parent_fd)` (never touching unrelated user files), and track active upload ancestor `(st_dev, st_ino)` counts so TFB Rename/Move refuses mutating an ancestor with an active upload (`409 active_upload_in_parent`).
- **Cross-platform no-clobber publication without unsafe fallback (`A05`):** Unify `publish_file_no_clobber()` and directory/EXDEV publication behind: (1) Linux `renameat2(RENAME_NOREPLACE)`, (2) macOS `renameatx_np(RENAME_EXCL)` via `ctypes`, (3) POSIX `os.link` + `os.unlink`. If a destination rejects all atomic no-clobber primitives, fail safely with `code: "no_clobber_unsupported"` rather than executing `exists() + os.replace()`.
- **Resource fork & safe user-xattr fidelity (`C08`):** Add pure-stdlib helpers to enumerate, copy, and independently read-back-verify macOS resource forks (`..namedfork/rsrc` / libc `getxattr`/`setxattr` with `com.apple.ResourceFork`) and non-managed user xattrs on Linux (`os.*xattr`) and macOS (`ctypes` libc). Filter out OS-managed security/ACL/quarantine keys. Refuse destructive Save (including identical-text Save) or cross-device Move source removal whenever secondary bytes cannot be preserved or verified; align `os.utime` for standalone files and trees.
- **Verified Copy & `rmdir`-only cross-volume Move (`C02`, `A03`):**
  - Wrap single-file and tree Copy in pre/post full `fstat` + byte-count verification (plus SHA-256 on coarse-timestamp volumes) with max 1 retry; remove unverified staging files and return `409 Conflict` if source drifted (`C02`).
  - Rewrite `_fs_move_exdev_no_clobber()` (`A03`) to copy and verify each leaf file (main stream + secondary streams + unchanged source `fstat`/digest) before calling `unlink()` on that leaf only, removing directories solely via `os.rmdir()`. Return `partial_source_retained` identifying every retained changed/new source entry.

### Workstream 4 — Coherent Streams, Honest Uploads & Exact Patch Export (`A07`, `A08`, `A11`, `A12`, `A14`, `A15`)

**Modules:** `src/tfb/archive.py`, `src/tfb/http_transfer.py`, `src/tfb/http_upload.py`, `src/tfb/diff.py`, `src/tfb/static/js/uploads-queue.js`, `src/tfb/static/js/diff-render.js`

- **Coherent fail-loud streaming archives (`A07`, `A14`):** Capture full `stat` signatures during `preflight_archive_items()`. Match identity when opening each member and verify complete `fstat` (`st_dev`, `st_ino`, `st_size`, `st_mtime_ns`, `st_ctime_ns`) after reading; abort without ZIP CD / TAR EOF / gzip trailer / chunk `0\r\n\r\n` on any drift (`A07`). Handle POSIX special files (FIFOs/sockets/devices) explicitly: either reject preflight with an actionable error listing unsupported entries or record explicit exclusion disclosures while preserving empty directory entries after filtering (`A14`).
- **Snapshot-pinned Range responses (`A08`):** For `<= 2 MiB` files, return `Range` slices directly from the verified in-memory buffer hashed for the strong ETag. For `> 2 MiB` files, serve weak `W/` ETags (refusing unsafe strong-pinned `If-Range`/`If-Match` `206` splicing) and hold back the last byte of any streamed transfer until a final `fstat` confirms stability; terminate the socket (`close_connection = True`) short of `Content-Length` on drift. Confirm `preview-hex.js` handles weak validators cleanly for `> 4 GiB` sparse files.
- **Honest upload failure reconciliation & multipart accounting (`A11`, `A12`):**
  - Track `startedSending` for `xhr.error` symmetrically with `xhr.abort` in `uploads-queue.js` (`A11`); classify post-send network/drop failures as `outcome_unknown` (never safely retryable `failed`), trigger automatic directory refresh for reconciliation, and display server-renamed paths.
  - Eliminate silent `NullWriter` + `continue` drops in `http_upload.py` (`A12`). Record every submitted multipart file/dir part with explicit disposition (`saved`, `skipped`, `failed`, `unattempted`) and reason, preserving symlinks and their targets untouched.
- **Strict unified-diff line splitting (`A15`):** Replace `text.splitlines()` in `src/tfb/diff.py` with explicit splitting strictly on `\r\n`, `\n`, and `\r` so content characters such as `U+2028`, `U+2029`, `NEL` (`\x85`), and form feed (`\x0c`) remain intact within lines and produce byte-exact patches verified with `git apply --check` and full post-apply byte equality.

### Workstream 5 — Reproducible Builds, Multi-Storage CI & Evidence (`A17`, `A18`, `R1`–`R6`)

**Modules (Governance-Protected `Prep-B` / Test `test`):** `scripts/build.py`, `.github/workflows/ci.yml`, `docs/waivers.json`, `docs/architecture/budgets.json`, `tests/*`

- **Deterministic gzip header (`A17`):** Normalize RFC 1952 header byte offset 9 (`OS` field) to `0x03` (Unix/Linux) in `scripts/build.py` after `gzip.compress(..., compresslevel=9, mtime=0)`, guaranteeing byte-identical `file_browser.py` rebuilds on both Linux and macOS while keeping decompressed content parity checks.
- **Capability-aware fixtures & bounded cleanup wait (`A18`):** In `tests/` (on `test` branch), probe actual destination capabilities (case folding vs Unicode normalization independently) instead of assuming Linux ext4 semantics, and replace the race-prone immediate `list` assertion in `test_aborted_upload_leaves_no_partial_or_temp_files` with a bounded wait for the active upload worker to finish (keeping a dedicated separate test for active staging visibility).
- **macOS `hdiutil` CI job (`.github/workflows/ci.yml`):** Add a macOS runner job mounting disposable `hdiutil` APFS, case-sensitive HFSX, and FAT32 images (distinct `st_dev`) to run real cross-volume, coarse-timestamp, resource-fork, linkless no-clobber, Unicode-normalization, and build-reproducibility tests. Verify zero skipped tests on every platform-scoped check and report untested platforms (Windows, network shares, power loss, physical removal) explicitly.

---

## 3. Complete Action Register & Verification Traceability

### 3.1 All 26 A/C Action Items (`11 P0`, `11 P1`, `4 P2`)

| ID | Priority | Target Wave | WS | Primary Surfaces | Storage / Platform Scope | Safe Fallback / Refusal | Exit Criterion |
| :---: | :---: | :---: | :---: | :--- | :--- | :--- | :--- |
| `A01` | `P1` | `1a`–`1c` | 2 | `fs.py`, `http_api_read.py`, `http_api_write.py` | All volumes | `409` on non-content/preview/snippet `rev` | Only full-edit 7-colon content `rev` authorizes Save; intentional shortening of full load still passes. |
| `A02` | `P0` | `1a` | 2 | `http_api_write.py`, `fs.py` | All POSIX volumes | `409` + preserve draft & original | In-place edit during Save detected before `os.replace()`; both versions preserved; residual non-cooperating boundary documented. |
| `A03` | `P0` | `2a` | 3 | `fs.py`, `http_api_write.py` | Cross-device (`EXDEV`, APFS -> HFSX/FAT32) | Retain source + `partial_source_retained` | Changing file or late child during cross-device Move stays on disk; `rmdir`-only never deletes unaccounted data. |
| `A04` | `P0` | `1a` | 2 | `http_api_write.py` | All volumes | Stop item with `conflict`; remaining `unattempted` | Locked per-item revalidation in `api_move` stops replaced/type-changed later item without moving unrelated tree. |
| `A05` | `P0` | `2a` | 3 | `fs.py`, `http_upload.py` | Linkless storage (FAT32) + POSIX | `no_clobber_unsupported` refusal (no `os.replace`) | Competing `O_CREAT \| O_EXCL` creator never clobbered under `skip` or `rename` across Linux/macOS/FAT32. |
| `A06` | `P0` | `1a` | 1 | `preview-modal.js` | Browser (delayed proxy) | Immutable queued snapshot (or busy refusal) | Saving `A`, queuing `B`, typing `C` commits `A` then `B` and leaves `C` dirty and unsaved. |
| `A07` | `P0` | `3a` | 4 | `archive.py`, `http_transfer.py` | All volumes (ZIP/TAR/TAR.GZ) | Abort without CD / EOF / `0\r\n\r\n` + close | Same-size in-place rewrite during streaming causes unmistakably aborted archive, never CRC-passing mixture. |
| `A08` | `P0` | `3a` | 4 | `http_transfer.py`, `preview-hex.js` | All volumes (`<=` and `> 2 MiB`) | In-memory snapshot `<= 2 MiB`; weak ETag + tail check `> 2 MiB` | No response delivers different bytes under a pinned strong ETag; `> 4 GiB` Hex pagination stays intact. |
| `A09` | `P1` | `1a`–`1c` | 2 | `uploads-queue.js`, `dnd.js`, `http_upload.py` | All volumes | `409` on `X-TFB-Dest-Id` mismatch | Queued upload batch never splits across a replaced directory identity. |
| `A10` | `P1` | `1a` | 1 | `preview-modal.js` | Browser (conflict + external rename) | Keep editor + draft mounted on failed reload | Failed Reload latest leaves draft editable and recoverable (Retry, Copy, Save as copy). |
| `A11` | `P1` | `3a` | 4 | `uploads-queue.js` | Browser (dropped ACK proxy) | Label `outcome_unknown` + auto-refresh | Committed upload whose ACK drops is shown uncertain (not safely retryable `failed`) and reconciled. |
| `A12` | `P1` | `3a` | 4 | `http_upload.py` | All volumes (multipart API) | Per-part disposition (`saved`/`skipped`/`failed`/`unattempted`) | Zero silent `NullWriter` drops; symlink targets untouched; counts reconcile across all parts. |
| `A13` | `P2` | `1a` | 1 | `uploads-core.js`, `docs/architecture/backend-and-api.md` | All volumes | Explicit modal disclosure | Recursive Delete modal and docs state clearly that all descendants present at execution time are removed. |
| `A14` | `P1` | `3a` | 4 | `archive.py` | POSIX special files (FIFOs/sockets) | Explicit exclusion disclosure or preflight refusal | FIFO-only directory never silently produces an empty ZIP; empty dir structure preserved when promised. |
| `A15` | `P1` | `3a` | 4 | `diff.py`, `diff-render.js` | UTF-8 (`U+2028`, `U+2029`, `NEL`, `FF`) | Exact `\r\n`/`\n`/`\r` split or disable export | Exported patch passes `git apply --check` and produces byte-identical output for all separators. |
| `A16` | `P2` | `1a`–`1c` | 1 | `fs.py`, `http_api_read.py`, `http_api_write.py` | All volumes | Strict `400` whitespace / `428` `expected_kind` / `etag_not_revision` | One aligned contract across UI, API, and docs for tokens, mandatory fields, literal names, and `can_load_full_edit`. |
| `A17` | `P2` | `Prep-B` | 5 | `scripts/build.py` | Linux + macOS | Normalize gzip OS byte (`0x03`) | `build.py --check --stats` produces byte-identical `file_browser.py` on both Linux and macOS. |
| `A18` | `P2` | `1b`–`3b` | 5 | `tests/test_fs_multipart.py`, `tests/test_http_api.py`, `tests/test_transfers_archive.py` | APFS, HFSX, Linux | Capability-aware fixtures + bounded worker wait | Zero false failures from case/normalization assumptions or immediate post-disconnect cleanup timing. |
| `C01` | `P0` | `1a` | 2 | `fs.py`, `http_api_write.py`, `http_transfer.py` | FAT32 (2 s), HFSX (1 s), APFS | Content-bound checks `<= 2 MiB`; weak ETag `> 2 MiB` | Stale Delete/Rename/Move/Save and Range validation cannot silently consume edited versions on coarse timestamps. |
| `C02` | `P0` | `2a` | 3 | `fs.py`, `http_api_write.py` | All volumes | Discard staging + `409` on drift (max 1 retry) | All 5 writer patterns (stable, rewrite, nested rewrite, truncate, append, atomic replace) never publish mixed bytes. |
| `C03` | `P0` | `1a` | 1 | `uploads-core.js`, `menus.js` | Real `curl` CLI | No `-C -`; `.part` + no-clobber commit | Unrelated/stale local file never silently spliced or falsely reported as exit-`0` success on `416`. |
| `C04` | `P1` | `2a` | 3 | `fs.py`, `http_upload.py`, `http_api_write.py`, `archive.py` | All POSIX volumes | `(st_dev, st_ino)` registry + `dir_fd` + ancestor guard | Moving/renaming upload parent never leaks staging into list/Copy/ZIP or defeats owned cleanup. |
| `C05` | `P1` | `1a`–`1c` | 2 | `picker.js`, `dnd.js`, `http_api_write.py` | All volumes | `409` on Copy source `kind`/`rev` mismatch | Replacing a Copy-selected file with a directory forces fresh review instead of copying the new tree. |
| `C06` | `P1` | `1a` | 2 | `fs.py`, `picker.js` | Case-sensitive normalizing (HFSX) | Independent case vs NFD probe | `café` (NFC) + `café` (NFD) collision caught before mutating item 1 on HFSX. |
| `C07` | `P1` | `1a`–`1c` | 2 | `picker.js`, `dnd.js`, `http_api_write.py` | All volumes | `409` on `expected_dest_id` mismatch | Replaced destination folder rejected before writing or removing Move source; adding normal children stays allowed. |
| `C08` | `P0` | `2a` | 3 | `fs.py`, `http_api_write.py`, `http_upload.py` | macOS APFS/HFSX + Linux xattrs | Stop before replace/source-unlink if unsupported/mismatch | Stable Edit/Save (incl. unchanged text) and cross-device Move preserve resource fork + safe user xattrs or refuse safely. |

### 3.2 Plan A Test Caller Upgrade Inventory (`Wave 1b`, `test` Branch)

Before `Wave 1c` locks strict `428`/`409` enforcement on `dev`, the Independent Test Conversation in `Wave 1b` updates these existing callers on `test`:

- **`api_save_text` metadata-rev callers (`A01`):** `tests/test_http_api.py:702,712,2009,2195` (switch from entry metadata `rev` to full-edit content `rev` obtained via `api_text`).
- **`api_copy` source + destination preconditions (`C05`, `C07`):** Existing `/_tfb/api/copy` callers across `tests/test_http_api.py`, `tests/test_edge_cases_and_cli.py`, and `tests/test_ws_security_cli.py` (supply `expected` source specs and `expected_dest_id`).
- **`api_move` destination identity (`C07`):** Existing `/_tfb/api/move` callers across `tests/test_http_api.py`, `tests/test_edge_cases_and_cli.py`, and `tests/test_ws_security_cli.py` (supply `expected_dest_id`).
- **`rename` / `delete` mandatory `expected_kind` (`A16`):** Legacy and JSON callers across `tests/test_http_api.py` and `tests/test_edge_cases_and_cli.py` omitting `expected_kind` (verify `Wave 1b` updates happy paths while preserving dedicated `428` negative tests for `Wave 1c`).
- **`A18` fixtures:** Capability-aware case/Unicode tests (`tests/test_fs_multipart.py:375`, `tests/test_http_api.py:821,893`) and bounded worker cleanup wait (`tests/test_transfers_archive.py:132`).

### 3.3 Mandatory Concrete Reproduction Harnesses (Anti-Mock-Only QA Bar)

Independent QA on `test` MUST execute real end-to-end harnesses matching [audits/audit-v2.2.4.md](audits/audit-v2.2.4.md) alongside deterministic unit/barrier tests — `mock.patch` alone does **not** satisfy Layer 5 acceptance for any ID below:

1. **Unmodified-server real external concurrent writers:**
   - **`A02` (Save during in-place rewrite):** Start a `2 MiB` Save against the unmodified server; watch for the staging file and rewrite the existing inode in place (including same-length writes and restored timestamps); verify both the external edit and user draft remain recoverable.
   - **`A03` (cross-device Move cleanup):** Use real distinct-`st_dev` volumes (APFS -> HFSX and APFS -> FAT32); during a `32 MiB` directory Move after staging bytes appear, create a late child (`004.jpg`) at the source, and in a separate single-file Move rewrite the first `4 KiB`; verify unaccounted/modified source entries stay on disk with `partial_source_retained`.
   - **`C02` (Copy coherence):** Stage a `48 MiB` file filled with `A` (both standalone and nested inside a folder); act once `1 MiB` appears in destination staging across all 6 writer patterns — static control, in-place rewrite with `48 MiB` of `B`, nested member rewrite, truncate `48 MiB -> 1 MiB`, append `1 MiB`, and atomic pathname replacement; compare full independent reference bytes (never rely on size or output-only digest).
   - **`A07` (streamed archive rewrite):** Request ZIP, TAR, and TAR.GZ for a `16 MiB` regular member; after receiving `256 KiB` of body, rewrite the open inode in place with equally long `B`; confirm the server unmistakably aborts without a valid ZIP Central Directory, TAR EOF blocks, gzip trailer, or chunk `0\r\n\r\n` terminator (never deliver a CRC-passing mixture).
   - **`A08` (pinned Range rewrite):** Keep the first `1 MiB` of a `16 MiB` file `A` and request remaining bytes with `If-Match`; after receiving `256 KiB`, rewrite the inode in place with equally long `B`; confirm no different bytes are delivered under the pinned strong ETag, include atomic-replace control, and test both sides of the `2 MiB` cutoff.
   - **`A04` (batch Move mid-flight replacement):** Submit a multi-item Move batch (for example, `240` files, plus a deterministic `3`-item barrier test); once the first destination appears, replace a later source file with a non-empty directory; verify the replacement tree is untouched and outcomes report `completed` / `conflict` / `unattempted`.

2. **Local forwarding proxy (controlled latency & dropped ACK):**
   - **`A06` (queued Save snapshot):** Proxy Save POST acknowledgements with `420 ms` and `650 ms` delay; type `A` and Save, type `B` and Save again, then type `C` without saving; verify disk ends at `B` and `C` stays dirty and unsaved in Edit (never commits `C` or auto-exits).
   - **`A09` (queued upload directory replacement):** Delay upload acknowledgements by `800 ms` across a `3`-file upload into `d`; after files 1–2 commit, move `d` aside and create a replacement `d`; verify file 3 is refused rather than landing in the replacement and never reports `"3 uploaded"`.
   - **`A11` (lost post-commit ACK):** Allow the upload POST to commit on disk, then drop the TCP connection before forwarding HTTP `200`; verify the UI shows `outcome_unknown` (never safely retryable `failed`) and reconciles via directory refresh.

3. **Real external CLI consumers & stateful UI/API workflows:**
   - **`C03` (real `curl` matrix):** Exercise the exact command generated by `copyCurlCommand()` with real `curl` across all 5 local states: clean dir, timed-out same-revision partial, timed-out partial after remote atomic replace, unrelated smaller same-basename file from another folder, and equal/larger unrelated local file (`416` must not masquerade as exit-`0` success or splice prefixes).
   - **`A15` (real `git apply` round-trip):** Generate exported patches for inputs containing literal `U+2028`, `U+2029`, `NEL` (`\x85`), and form feed (`\x0c`); run `git apply --check` and `git apply` onto expected base bytes and compare final bytes for both clipboard and download exports.
   - **`C04` (active upload parent rename):** Start a `2 MiB` raw upload paused at `1 MiB`; rename/move the parent via both TFB and an external utility; verify live listing, recursive Copy, and ZIP exclude the active staging file, and verify clean completion and early EOF leave zero owned staging residue (keep legitimate user `.tfb-tmp-*` files intact).
   - **`A10` (failed conflict reload):** Trigger `409` conflict dialog, externally rename the file, then click **Reload latest**; verify `404` keeps the editor open and the draft recoverable (Retry, Copy, Save as copy).
   - **`A12` (multipart accounting):** Submit a valid first file followed by an existing in-root symlink name; verify per-part disposition reports both parts cleanly with zero silent drops and symlink untouched.
   - **`A14` (FIFO archive disclosure):** Archive a FIFO-only directory and a mixed directory; verify explicit exclusion disclosure or preflight refusal (and preserved empty directory entry when promised after filtering).
   - **`C05` & `C07` (Chrome picker & DnD replacement):** Swap a Copy-selected file for a non-empty directory before submit (`C05`), and replace a selected destination folder before Move/Copy submit (`C07`); verify both flows require fresh review without mutating the replacement.

4. **Real multi-filesystem `hdiutil` storage matrix (macOS CI):**
   - **`C01` (coarse-timestamp collisions):** Run immediate in-place two-byte edit + `2.25 s` delayed control on APFS, FAT32, and HFSX for Delete, Rename, Move, and Save; verify Download `If-Range`/`If-Match`/`If-None-Match` matrix across `2 B`, `2 MiB`, and `2 MiB + 1 B`.
   - **`C08` (resource fork & custom xattr):** On APFS with `com.apple.ResourceFork` payload, `org.example.marker`, and a hard-linked sibling, test Chrome Save, direct unchanged-text Save, Overwrite/Skip upload, local Copy/Move, APFS -> HFSX Move, and APFS -> FAT32 Move; read back each stream independently.
   - **`A05` (linkless no-clobber):** On mounted FAT32 (hard-link unsupported), race upload `skip` and `rename` against an independent `O_CREAT | O_EXCL` creator; verify zero clobber or explicit `no_clobber_unsupported` refusal.
   - **`C06` (Unicode-normalizing case-sensitive HFSX):** Move `café` (NFC) and `café` (NFD) from separate directories in both orders via Chrome recursive search and direct API; verify collision refusal before mutating item 1.

### 3.4 Six Mandatory Combined Interaction Tests

Per [audits/audit-v2.2.4.md](audits/audit-v2.2.4.md), independent QA MUST execute all six combined interaction scenarios (not just isolated unit cases):

| Combined Group | Failure a Narrow Fix Could Miss | Passing Condition |
| :--- | :--- | :--- |
| `A01 + A02 + C01 + C08` | Strengthening the editor token leaves a publication race or discards a resource fork | Full-edit eligibility, intervening edits, and secondary streams verified independently; rejected Save leaves draft and complete original recoverable. |
| `A03 + C02 + C08` | Copied file matches its own checksum despite mixed bytes or missing secondary streams | Publish only a verified coherent version across all promised streams; retain unaccounted sources and report exact partial outcome. |
| `A04 + A05 + C05–C07` | Batch preflight succeeds and a source, destination dir, or final name shifts mid-batch | Affected item stops without touching any replacement; earlier commits and remaining unattempted work reported exactly once. |
| `A07 + A14 + C04` | Valid-looking archive includes active staging bytes or drops requested entries | Names, types, and extracted bytes match stable manifest; exclusions disclosed and errors withhold ordinary success framing. |
| `A08 + C01 + C03` | Fixing server validators leaves an unrelated local resume prefix untouched | Prefix provenance and final bytes validated independently; existing local file stays intact whenever uncertain. |
| `A06 + A10 + A11` | Delayed response arrives after a subsequent edit, failed reload, or retry | Correct draft survives, uncertain commits reconcile, and duplicate publication is prevented. |

### 3.5 Potential Risks, Historical Controls (`01`–`47`), Remaining Risks (`R1`–`R6`) & Release Disposition Contract

- **Historical controls (`01`–`47`):** Retain regression checks from [audits/audit-v2.2.2.md](audits/audit-v2.2.2.md) and the control mapping in [audits/audit-v2.2.4.md](audits/audit-v2.2.4.md) (`#legacy`), ensuring no `v2.2.4` fix regresses.
- **Remaining risks (`R1`–`R6`):** Document and verify boundaries explicitly across `R1` (crash durability vs atomic visibility), `R2` (cross-volume writes/cleanup), `R3` (staging ownership across deeper ancestors and Save/multipart), `R4` (notifications and selection drift), `R5` (name conversion, aliases, whitespace, case-only rollback), and `R6` (concurrent reads across hashing, Diff gaps, Hex pagination, previews).

#### Nine-Item Potential Risks & Unverified-Environment Matrix

| # | Potential Risk / Scenario | Linked IDs | Verification Mode | Release Handling |
| :---: | :--- | :---: | :--- | :--- |
| 1 | Sudden power loss during Save/Move/Upload | `R1` | Process-interruption & failed-flush simulation | Document atomic visibility vs power-loss durability boundary (unverified on hardware power cut). |
| 2 | Disk full (`ENOSPC`) mid-write / mid-copy | `R1`, `R2` | Fault-injected write/flush failure test | Must preserve prior committed copy and clean owned staging; report explicit failure. |
| 3 | Physical USB drive unplug mid-write | `R2` | Simulated `EIO`/source-unlink failure | Record physical unplug as unverified hardware boundary; verify safe partial retention on `EIO`. |
| 4 | NAS / SMB / NFS share disconnect | `R2` | Unverified network-share boundary | Record explicitly as untested in `Release-B` receipt; never claim network-share certification. |
| 5 | Windows NTFS Alternate Data Streams (ADS) | `C08` | Unverified OS boundary | Record explicitly as untested (macOS Resource Fork & Linux xattrs covered separately). |
| 6 | `exFAT` coarse timestamps & linkless semantics | `C01`, `A05` | Capability probe + boundary check | Test if mountable in macOS CI; otherwise record explicitly as unverified storage boundary. |
| 7 | ACLs, ownership & hard-link metadata preservation | `C08` | Unit/integration checks + policy doc | Document exact preserved attributes (`mode & 0o777`, `rsrc`, safe user xattrs, `utime`) and non-preserved items. |
| 8 | Concurrent edits during Checksum, Hex pagination & Diff gap expansion | `R6` | Live concurrent-writer HTTP/API tests | Return `409`/reload prompt or weak-validator notice; never present mixed revisions as verified equality. |
| 9 | Large directory (`1,999` / `2,000` / `2,001` entries) watcher fidelity | `47`, `R4` | Real `inotify` (Linux) + polling fallback tests | Verify in-place edit detection on `inotify` and `freshness: "uncertain"` disclosure on polling `> 2,000`. |

- **Mandatory 26-row release return table & untested-environments block:** Before `Release-B` sign-off, QA and Dev return one disposition row per A/C ID recording: *ID & priority · candidate commit & role · fixture/platform/event order · baseline vs candidate outcomes · independent test path & evidence · disposition (`verified fixed`, `safely disabled`, `policy resolved`, `open`, or `unverified`) & remaining boundary*, plus an explicit **Untested Environments & Remaining Boundaries** section.

---

## 4. Canonical Execution Runbook (`Prep` -> `Wave` -> `Release`)

| Step | Owner & Branch | Scope | Mandatory Exit Gate |
| :--- | :--- | :--- | :--- |
| **`Prep-A`** *(done)* | Dev (`dev`) | Archive `docs/upgrade-v2.2.4.md` verbatim to [archive/upgrade-v2.2.4.md](archive/upgrade-v2.2.4.md); publish `docs/upgrade-v2.2.5.md` (incl. concrete QA harnesses & 9-item risk matrix); update living-doc links (`docs/README.md`, `docs/design.md`, `docs/architecture/overview.md`, `README.md`). Zero code, `tests/`, or Governance edits. | `check_guardrails.py`, `governance-audit`, `dev-diff`, zero CJK/broken links, Human commit approval. |
| **`Prep-B`** *(done)* | Governance Mode (`dev`, isolated commit) | Fix `A17` gzip OS byte (`0x03`) in `scripts/build.py`; register `WAIVER-v2.2.5-01` in [waivers.json](waivers.json) and update [architecture/budgets.json](architecture/budgets.json) (`420 / 146 / 72 KiB`); upgrade `.agents/skills/independent-testing/SKILL.md` and `references/{traceability-matrix,evidence-report}.md` (mandatory `docs/audits/` Pass-1 reading, anti-mock-only Layer 5 rule, per-ID disposition + untested-environments blocks); add macOS `hdiutil` job (APFS, HFSX, FAT32) to `.github/workflows/ci.yml`. | `check_guardrails.py`, `governance-audit`, `build.py --check --stats` (`fa4cbff`), Human commit approval. |
| **`Wave 1a`** *(done)* | Dev (`dev`) | Implement WS 1 (`C03`, `A06`, `A10`, `A13`, `A16`) + WS 2 (`A01`, `A02`, `A04`, `C01`, `C05`, `C06`, `C07`, `A09`) with additive precondition compatibility (`expected_kind`, Copy `expected`, `expected_dest_id`, `X-TFB-Dest-Id`, Save 7-colon `rev`); rebuild `file_browser.py`. | `build.py --check --stats`, `node --check`, `verify.py --full --mode dev-provenance`, push `origin/dev`. |
| **`Wave 1b`** *(done)* | Independent Test (`test` -> `--no-ff` PR `dev`) | Plan A caller upgrades (Section 3.2) + `A18` fixture hardening + 5-layer & proxy-delay QA for `Wave 1a` (incl. macOS `hdiutil` FAT32/HFSX checks for `C01`, `C06`, real `curl` matrix for `C03`, delayed Save proxy for `A06`). | `verify.py --full --mode test-diff --base origin/dev` (`0 skipped`), SHA-Bound Test Evidence Report, `--no-ff` PR (`81023f9`). |
| **`Wave 1c`** *(done)* | Dev (`dev`) | Lock strict `428`/`409` enforcement for `A01` (Save content `rev`), `A09` (`X-TFB-Dest-Id`), `A16` (`expected_kind`), `C05` (Copy `expected`), and `C07` (`expected_dest_id`); rebuild `file_browser.py`. | `build.py --check --stats`, `verify.py --full --mode dev-provenance` (`fd9f578`), push `origin/dev`. |
| **`Wave 1d`** *(done)* | Independent Test (`test` -> `--no-ff` PR `dev`) | Strict-lock negative tests (`428` missing, `409` `etag_not_revision`, `400` whitespace `safe_child`), WS macOS polling stabilization, and regression verification. | `verify.py --full --mode test-diff --base origin/dev` (`228/228`, `0 skipped`), `--no-ff` PR #27 (`a249f25`). |
| **`Wave 2a`** *(done)* | Dev (`dev`) | Implement WS 3 (`C04` inode/`dir_fd` staging + ancestor guard, `A05` `renameat2`/`renameatx_np`/`os.link` w/ explicit refusal, `C08` resource fork & user xattrs, `C02` verified Copy, `A03` `rmdir`-only `EXDEV` Move); rebuild `file_browser.py`. | `build.py --check --stats`, `verify.py --full --mode dev-provenance` (`e5a26e6`, `ba390e9` fixing `DEF-v2.2.5-01`). |
| **`Wave 2b`** *(done)* | Independent Test (`test` -> `--no-ff` PR `dev`) | Update legacy `v2.2.4` fallback mocks, plus real two-volume `hdiutil` tests for `A03`, `A05`, `C08`, concurrent writer tests for `C02` (all 6 patterns), ancestor-rename tests for `C04`, and combined groups `A01+A02+C01+C08`, `A03+C02+C08`, `A04+A05+C05–C07`. | `verify.py --full --mode test-diff --base origin/dev` (`246/246`, `0 skipped`), CI macOS + Linux green, `--no-ff` PR #28 (`f569d68`). |
| **`Wave 2c`** *(done)* | Dev (`dev`) | Lock `copy_tree_staged(..., strict_no_clobber=True)` (removing non-atomic `os.rename` directory-copy fallback), delete the `same_dev` `shutil.rmtree(src)` bridge in `_fs_move_exdev_no_clobber()` (all `EXDEV` moves unconditionally call `move_entry_exdev_verified()`), propagate `errno.EXDEV` directly from `_fs_try_rename_noreplace()` and route distinct `st_dev` dirs/symlinks directly in `move_entry_no_clobber()`, and rebuild `file_browser.py`. | `build.py --check --stats`, `node --check`, `verify.py --full --mode dev-provenance` (`4861abf`), push `origin/dev`. |
| **`Wave 2d`** *(done)* | Independent Test (`test` -> `--no-ff` PR `dev`) | Strict-lock negative tests for `Wave 2c` (`copy_tree_staged` default strict refusal, unconditional `rmdir`-only `EXDEV` directory cleanup, `_fs_try_rename_noreplace` `EXDEV` propagation) and switch the 4 mocked-`EXDEV` tests (`tests/test_fs_multipart.py:665-705`, `tests/test_http_api.py:2014,2124,4637`) from `os.rename -> EXDEV` to `_fs_try_rename_noreplace -> EXDEV`. | `verify.py --full --mode test-diff --base origin/dev` (`250/250`, `0 skipped`), `--no-ff` PR #29 (`5cc6525`; macOS FAT32 `test_cross_storage.py:1342` assertion note deferred to `Wave 3b`). |
| **`Wave 3a`** *(done)* | Dev (`dev`) | Implement WS 4 (`A07` full-`fstat` fail-loud archives, `A14` special-file refusal & empty dirs, `A08` snapshot `<= 2 MiB` + weak ETag/tail-byte check `> 2 MiB`, `A11` `xhr.error`/invalid-ACK -> `outcome_unknown` + reconciliation, `A12` multipart per-part `results`, `A15` strict diff line splitter) and replace the final same-`st_dev` `os.rename()` fallback in `move_entry_no_clobber()` with `NoClobberUnsupportedError`; rebuild `file_browser.py`. | `build.py --check --stats`, `node --check`, `verify.py --full --mode dev-provenance` (`73b133d`, `fcc10a0` fixing `DEF-v2.2.5-02`/`DEF-v2.2.5-03`), push `origin/dev`. |
| **`Wave 3b`** *(done)* | Independent Test (`test` -> `--no-ff` PR `dev`) | Real streamed rewrite tests (`A07`, `A08`), `git apply` round-trip (`A15`), dropped-ACK proxy (`A11`), multipart symlink (`A12`), FIFO archive (`A14`), combined groups `A07+A14+C04`, `A08+C01+C03`, `A06+A10+A11`, Pass 2 defect verification (`DEF-v2.2.5-02`, `DEF-v2.2.5-03`), and `R1`–`R6` / `01`–`47` controls + 9-item risk matrix boundaries. | `verify.py --full --mode test-diff --base origin/dev` (`271/271`, `0 skipped`), Linux + macOS CI `4/4` green (`52473562016`), `--no-ff` PR #30 (`051ef96`). |
| **`Release-A`** *(synced, awaiting `Release-B` sign-off)* | Dev (`dev`) | Sync `VERSION` (`2.2.5`), `src/tfb/config.py`, `src/tfb/http_handler.py` docstring, rebuilt `file_browser.py` (`429,989 B` / `419.9 KiB` disk, `132,502 B` / `129.4 KiB` gzip wire, `62,000 B` / `60.5 KiB` shell gzip, `237,495 B` plain shell, SHA-256 `462f8311e9e99a19402657c165bc366f953b6d6712103c7e329dec3937358eed`), 4 regenerated `1280×800` screenshots, `CHANGELOG.md`, `README.md`, `docs/design.md`, living specs under `docs/architecture/`, and this plan (zero `tests/` or Governance edits). | `build.py --check --stats`, `verify.py --full --mode dev-provenance`, Human commit approval. |
| **`Release-B`** | Independent Test (`test`, local pre-push) | Final diff audit, 26-row disposition return table + untested-environments block, and `verify.py --full --mode static` against the exact shipped `file_browser.py` bundle. | `0 skipped`, SHA-Bound Release Verification Receipt. |
| **`Release-C`** | Human Maintainer (`main`) | Verify Rulesets/merge settings, push `origin/dev` before `test`, merge `--no-ff` PR `dev -> main`, create & push annotated tag `v2.2.5`, fast-forward `dev` then `test` to `origin/main`. | Explicit Human confirmation at every git/PR/tag action; Linux + macOS CI green. |

---

## 5. Release Sign-Off Acceptance Checklist

- [x] **`Prep-A`:** `docs/upgrade-v2.2.4.md` archived verbatim to [archive/upgrade-v2.2.4.md](archive/upgrade-v2.2.4.md); `docs/upgrade-v2.2.5.md` published with concrete QA harnesses, 9-item risk matrix, zero CJK characters, and zero broken links; living-doc links updated.
- [x] **`Prep-B`:** `A17` gzip OS byte normalized in `scripts/build.py`; `WAIVER-v2.2.5-01` recorded in [waivers.json](waivers.json) and [architecture/budgets.json](architecture/budgets.json); `independent-testing` skill & templates upgraded; macOS `hdiutil` job added to `.github/workflows/ci.yml` (`fa4cbff`).
- [x] **All 11 `P0` findings closed or safely refused:** `A02`, `A03`, `A04`, `A05`, `A06`, `A07`, `A08`, `C01`, `C02`, `C03`, `C08` verified independently across affected entry points using Section 3.3 harnesses.
- [x] **All 11 `P1` findings closed or explicitly bounded:** `A01`, `A09`, `A10`, `A11`, `A12`, `A14`, `A15`, `C04`, `C05`, `C06`, `C07` verified independently.
- [x] **All 4 `P2` findings resolved:** `A13`, `A16`, `A17`, `A18` verified with regression coverage.
- [x] **All 6 combined interaction test groups passing:** Section 3.4 matrix verified on Linux and macOS `hdiutil` fixtures where applicable.
- [ ] **Historical controls & risk boundaries dispositioned:** `01`–`47`, `R1`–`R6`, and the 9-item potential-risk matrix reviewed; 26-row disposition table + untested-environments block attached to `Release-B` receipt.
- [x] **Budgets, determinism & full suite green:** `build.py --check --stats` within [architecture/budgets.json](architecture/budgets.json) (`429,989 B` / `430,080 B` disk, `132,502 B` / `149,504 B` gzip, `62,000 B` / `73,728 B` shell gzip), `node --check` passing, and `verify.py --full` passing on Linux and macOS CI (`051ef96`, `271/271`, **`0 skipped`**).
- [ ] **`Release-A` / `Release-B` / `Release-C` complete:** Version synced, screenshots regenerated, `--no-ff` PR merged to `main`, annotated tag `v2.2.5` pushed, permanent `dev` and `test` fast-forwarded to `origin/main`.
