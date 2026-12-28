# Tiny File Browser v2.2.4 — Data Integrity & Reliability Upgrade Plan

> **Baseline:** `v2.2.3` (archived plan: [archive/upgrade-v2.2.3.md](archive/upgrade-v2.2.3.md))  
> **Audit Source:** Data integrity requirements review against `v2.2.2` (`main` at `2511f5cd11980b09abc53f7b17afc4dc7f344f32`, 27 December 2026) — `47` findings (`01`–`47`) plus `6` risk investigations (`R1`–`R6`), remapped onto the `v2.2.3` modularized codebase  
> **Target:** `v2.2.4` (Data Integrity, Concurrency Safety & Lossless Operations)  
> **Workflow:** 4-role disjoint path governance + permanent `main`/`dev`/`test` branches + Two-Pass independent QA staged across Waves `0`–`4` ([architecture/dev-test-workflow.md](architecture/dev-test-workflow.md))  
> **Budgets & Waivers:** [architecture/budgets.json](architecture/budgets.json) · [waivers.json](waivers.json)

---

## 1. Executive Summary, Approved Decisions & Hard Invariants

Because `v2.2.3` performed pure structural modularization with zero behavioral changes, the data-loss, identity-confusion, race-condition, silent-truncation, and validator defects identified against `v2.2.2` remain present in `v2.2.3` under their new flat backend modules (`src/tfb/http_*.py`) and semantic frontend modules (`src/tfb/static/js/*.js`).

**Release gate rule:** Hold the writable `v2.2.4` release until:
- All **13 `P0` findings** (`01`, `02`, `04`, `05`, `10`, `15`, `21`, `23`, `37`–`41`) are eliminated (or safely refused) with deterministic regression tests proving preservation or explicit refusal.
- All **26 `P1` findings** (`03`, `06`–`09`, `11`–`14`, `16`–`17`, `19`–`20`, `22`, `24`–`26`, `29`, `31`–`32`, `36`, `42`–`45`, `47`) satisfy their integrity criteria, with any bounded residual risk documented and user-visible.
- All **8 `P2` findings** (`18`, `27`–`28`, `30`, `33`–`35`, `46`) have corrected contracts, UX disclosures, or documented capacity bounds tested cleanly.
- All **6 risk investigations** (`R1`–`R6`) are verified and recorded as reproduced/fixed, ruled out with evidence, mitigated, or accepted with an explicit limitation.

Reliability takes strict precedence over feature additions, latency tweaks, UI polish, and schedule. Refusing an unsafe operation explicitly is acceptable; a warning followed by silent data loss is unacceptable.

### 1.1 Human-Approved Architectural Decisions

All five architectural policy choices for `v2.2.4` are approved as follows:

1. **Uniform Strict Preconditions (`04`, `38`, `40`):** Require identity and revision preconditions (`expected_rev` / `expected_kind` / `If-Match`) uniformly across `/_tfb/api/save`, `/_tfb/api/delete`, `/_tfb/api/rename`, `/_tfb/api/move`, and legacy `POST /<path>?action=delete|rename`. Return `428 Precondition Required` when a precondition is missing and `409 Conflict` on revision or entry-type mismatch. Roll out cleanly through staged compatibility: Wave 1a (emit tokens, enforce whenever supplied, SPA always sends) -> Wave 1b (Plan A test caller updates on `test`) -> Wave 1c (lock strict `428` on `dev`) -> Wave 1d (strict-enforcement regression tests on `test`).
2. **2 MiB Full-File Edit Mode (`01`, `08`, `09`):** Keep initial preview fast at `512 KiB` (`max_preview_bytes`). Clicking **Edit** on a file with `512 KiB < size <= 2 MiB` issues `GET /_tfb/api/text?path=...&mode=edit` to fetch the complete buffer (up to `max_edit_bytes = 2 MiB`), validates lossless strict UTF-8 across every byte, and binds a content-hashed `rev` before mounting the editor `<textarea>`. Truncated preview buffers can never enter `/_tfb/api/save`.
3. **No Inline Editing Through Symlinks (`40`):** Refuse inline editing whenever the selected leaf entry itself is a symlink (`editable: false` with a clear notice displaying the target path so users can open and edit the real target directly). Preserve symlink-only rename and delete semantics via `resolve_entry_path()`, enforce `O_NOFOLLOW` plus ancestor `(st_dev, st_ino)` checks on regular-file saves, and reconcile the documented semantics in [architecture/backend-and-api.md](architecture/backend-and-api.md).
4. **Strict POSIX Upload Separator Contract (`36`):** Treat `/` as the sole relative path separator in uploads (`X-TFB-Filename`, multipart `filename`) and `empty_dirs`. Reject literal backslashes `\` with `400 Bad Request` before mutating disk, aligning uploads with `safe_child()` and `resolve_entry_path()`. Coordinate the `tests/test_fs_multipart.py` expectation update via Plan A in Wave 1b on `test`.
5. **Governance Budget Ceiling Waiver (Wave 0b):** At `v2.2.3`, `file_browser.py` disk size is `259,335 B` (`253.3 KiB`), gzip wire is `96,035 B` (`93.8 KiB`, `2,269 B` headroom), and cold `ShellAsset.gzip` is `52,992 B` (`51.8 KiB`, only `256 B` headroom). The conflict-recovery modal, editor session machine, partial-batch UI, upload reconciliation, and 64-bit Hex logic require an isolated Wave 0b Governance commit registering Human-approved `WAIVER-v2.2.4-01` (`category: "budget-ceiling"`) in [waivers.json](waivers.json) and raising the planned ceilings in [architecture/budgets.json](architecture/budgets.json) *(planned Wave 0b targets only — [architecture/budgets.json](architecture/budgets.json) remains the single machine-readable source of truth until committed in Wave 0b)*:
   - `artifacts.file_browser_disk_bytes`: `276480` (`270 KiB`) -> `317440` (`310 KiB`)
   - `artifacts.file_browser_gzip_bytes`: `98304` (`96 KiB`) -> `110592` (`108 KiB`)
   - `artifacts.shell_gzip_bytes`: `53248` (`52 KiB`) -> `59392` (`58 KiB`)
   Implementers must still keep changes lean and aim well below these target ceilings.

### 1.2 Non-Negotiable Project Invariants

1. **Zero runtime dependencies & single-file parity:** Both `file_browser.py` and dev execution (`PYTHONPATH=src python3 -m tfb`) stay 100% Python standard library at runtime. Build tooling stays pinned to `esbuild@0.28.2` (`devDependencies` only). Never edit `file_browser.py` directly; regenerate via `python3 -BP scripts/build.py` and verify with `python3 -BP scripts/build.py --check --stats`.
2. **Flat bundled Python namespace & AST invariants:** Keep unique module-private prefixes (`_FS_*`, `_ARCHIVE_*`, `_DIFF_*`, `_WATCH_*`, `_IN_*`, `_HTTP_*`, `_EXIF_*`). Keep `class FileBrowserHandler`, `_route_get`, and `_route_post` directly inside `src/tfb/http_handler.py`. Preserve the intentional read-only-safe exception where `POST /_tfb/api/archive` enforces `_check_auth()` and `_check_csrf()` **before** `_check_writable()`.
3. **2-RTT cold boot & zero-overhead idle watcher:** Initial page load renders the file table without extra startup round trips. Auxiliary endpoints (`/checksum`, `/exif`, `/thumb`, `/diff`, `?snippet=1`, `?mode=edit`) stay lazy on-demand. `DirectoryWatcher` holds `0` OS watches and consumes `0` CPU with no connected WebSocket client.
4. **Frontend & top-layer consistency:** Maintain `0` cross-file JS forward references (enforced by `scripts/check_guardrails.py`), mandatory `src/tfb/static/manifest.json`, zero native dialogs (`alert`/`confirm`/`prompt`), zero `<select>`, zero external URLs/outbound calls, `.in-modal` reparenting for floating UI inside open `<dialog>` modals, Light/Dark parity, `360px` mobile zero horizontal overflow, `prefers-reduced-motion: reduce`, and `--read-only` compatibility.
5. **4-role governance & `0 skipped` verification:** Never mix Governance-Protected edits with runtime `src/tfb/**` edits in one commit. Never edit `tests/` on `dev`. Always push `origin/dev` before `test`. Use Merge-Commit-only (`--no-ff`) PRs. Every wave must pass `python3 -BP scripts/verify.py --full` with `0 skipped`.

---

## 2. Seven Root-Cause Architectural Workstreams

The `47` findings and `6` risk investigations collapse into `7` cohesive architectural workstreams targeting the exact `v2.2.3` module layout:

### Workstream 1 — Path & Object Identity Contract (`02`, `20`, `36`, `R5`)

**Modules:** `src/tfb/fs.py`, `src/tfb/http_handler.py`, `src/tfb/http_api_read.py`, `src/tfb/http_api_write.py`, `src/tfb/http_upload.py`, `src/tfb/watcher.py`, `src/tfb/archive.py`, `src/tfb/static/js/core.js`, `src/tfb/static/js/uploads-queue.js`, `src/tfb/static/js/state-selection.js`

- **Single-decode path boundary (`02`):** Split `_normalize_url_parts(raw_path, encoded=True)` in `src/tfb/fs.py` and propagate `encoded: bool` through `resolve_browse_path()` and `resolve_entry_path()`.
  - `encoded=True` (exactly one `unquote()`) applies **only** to raw HTTP request paths: direct `GET /<path>`, `/_tfb/download/*`, `/_tfb/raw/*`, `/_tfb/archive/*`, and legacy `POST /<path>?action=...`.
  - `encoded=False` (zero extra decoding) applies to all already-parsed inputs: `parse_qs()` query parameters (`?path=`, `?a=`, `?b=`), JSON request bodies, `X-TFB-Filename` (after single header `unquote()`), and WebSocket `watch` payloads.
  - Ensure `encodePathSegments()` / `decodePath()` in `js/core.js` round-trip literal `%`, spaces, `+`, Unicode, and nested names losslessly across `history.pushState`/`popstate`, preview, download, edit, Diff, checksum, copy, move, rename, delete, upload destination, and archive links.
- **Active staging-path registry (`20`, `R3`):** Replace blanket `.tfb-tmp-` prefix filtering in `list_directory()`, `search_entries()`, `_iter_archive_items()`, and `_watch_snapshot_dir()`/`inotify` with a thread-safe in-process registry `_FS_ACTIVE_STAGING` (using unique `.tfb-tmp-<pid>-<rand>` paths tracked for the lifetime of active uploads/saves/copies). Legitimate user entries named `.tfb-tmp-user` stay discoverable, searchable, copyable, and archivable; unfinished staging files owned by active operations are hidden from listings, exports, and recursive copies without ever deleting unrelated user files by prefix alone.
- **Strict upload path separator & platform aliases (`36`, `R5`):** Reject literal backslashes `\` in upload filenames and `empty_dirs` with `400 Bad Request` before creating any parent directory (strict lock finalized in Wave 1c after Wave 1b Plan A updates `tests/test_fs_multipart.py`). Normalize/audit leading and trailing whitespace, Unicode NFC/NFD collisions, OS reserved names, and case-only renames so any non-preservable name is explicitly disclosed or refused prior to mutation.

### Workstream 2 — Revision Tokens, Mandatory Preconditions, No-Clobber & Validators (`03`, `04`, `15`, `37`, `38`, `40`, `43`, `44`, `45`, `R1`)

**Modules:** `src/tfb/fs.py`, `src/tfb/http_api_read.py`, `src/tfb/http_api_write.py`, `src/tfb/http_upload.py`, `src/tfb/http_transfer.py`, `src/tfb/static/js/core.js`, `src/tfb/static/js/preview-modal.js`, `src/tfb/static/js/uploads-core.js`, `src/tfb/static/js/picker.js`, `src/tfb/static/js/dnd.js`

- **Opaque revision tokens (`04`, `38`, `40`):** Emit an opaque entry token `rev` in `inspect_entry()` encoding `(kind, st_dev, st_ino, st_size, st_mtime_ns, st_ctime_ns, symlink_target_hash)`. In `api_text()`, emit a content-hashed edit `rev` incorporating full-file SHA-256 read from a single open file descriptor verified by before/after `fstat()`.
- **Mandatory preconditions (`04`, `38`):** Require `expected_rev` (and `expected_kind` for delete/rename/move) on `/_tfb/api/save`, `/_tfb/api/delete`, `/_tfb/api/rename`, `/_tfb/api/move`, and legacy `POST /<path>?action=delete|rename`. Missing preconditions return `428 Precondition Required` (enforced strictly starting Wave 1c); stale or type-replaced targets return `409 Conflict` with `{code, current_kind, current_rev}`. Frontend delete confirmations capture observed `(path, kind, rev)` per item at prompt open time so replacing a file with a directory can never authorize recursive `shutil.rmtree()`. Also protect stale rename, move, and overwrite actions against replacement.
- **Symlink edit refusal & safe save (`40`):** Return `editable: false` (with `edit_blocked_reason: "symlink"` and target metadata) from `api_text()` when the leaf entry is a symlink; reject `/_tfb/api/save` through any leaf symlink with `403`/`409`. Open targets with `os.O_NOFOLLOW` where available and re-verify parent `(st_dev, st_ino)` before committing replacement.
- **Mode preservation & hard-link protection (`03`):** Create save/upload staging files with restrictive `0o600`, then preserve safe existing permission bits (`st_mode & 0o777`, never restoring setuid/setgid/sticky `0o7000`) via `os.fchmod()` before publication. Detect `st_nlink > 1` on inline save (and documented overwrite policy on upload) and return `409 Conflict` (`code: "hard_link_split"`) unless the user explicitly confirms breaking the link (`break_hard_links: true`). Document platform boundaries for ownership, ACLs, and extended attributes.
- **Kernel-level no-clobber publication & alias collision detection (`15`, `37`):** Replace TOCTOU `unique_path() + os.replace()` in upload `rename`/`skip` commits, file copies, and moves with atomic no-clobber publication:
  - POSIX regular files: `os.link(tmp, dest)` + `os.unlink(tmp)` inside a retry loop on `FileExistsError` (for `rename`) or immediate skip (for `skip`), ensuring two concurrent workers can never both claim the same path or silently overwrite an external target.
  - Directories / linkless filesystems: combine per-directory server locks with Linux `renameat2(RENAME_NOREPLACE)` where available and safe non-replacing fallbacks otherwise.
  - In `plan_move_operations()`, probe the destination filesystem dynamically for case-sensitivity and Unicode-normalization equivalence (via safe temp-probe caching or `os.path.samefile` / directory-entry matching) so `m1/Cat` + `m2/cat` are caught as collisions on case-insensitive volumes while staying legal on case-sensitive volumes (`37`).
- **Strong validators, strict `If-Range` & single-fd checksum (`43`, `44`, `45`):**
  - Upgrade `make_etag()` to incorporate `(st_ino, st_ctime_ns, st_mtime_ns, st_size)` plus a SHA-256 content prefix for files `<= 2 MiB` (and emit weak `W/` tags when identity on coarse-timestamp large files cannot rule out same-size in-place rewrites, preventing unsafe `206` splicing). Never reuse download ETags as editor conflict tokens (`43`).
  - Enforce strict RFC 9110 `If-Range` handling in `send_file_response()`: authorize `206 Partial Content` **only** when `If-Range` is a strong quoted ETag matching the current strong ETag exactly; weak tags, HTTP-dates, stale tags, and malformed values fall back safely to full `200 OK` (`44`).
  - Refactor `api_checksum()` to hash and `fstat()` a single open file descriptor before and after hashing; if `(st_dev, st_ino, st_size, st_mtime_ns, st_ctime_ns)` shifts mid-read, return `409 Conflict` instead of pairing an old digest with a new size (`45`). Bind preview SHA-256 displays to the displayed revision.
- **Crash durability policy (`R1`):** Call `os.fsync(fd)` on temp staging files before `os.replace()`/`os.link()` (and directory `fsync` best-effort on POSIX where supported) and explicitly document the guarantee boundary between atomic publication and full power-loss durability.

### Workstream 3 — Safe Text Preview & Editor Session State Machine (`01`, `05`, `06`, `07`, `08`, `09`, `10`, `39`)

**Modules:** `src/tfb/config.py`, `src/tfb/http_base.py`, `src/tfb/http_api_read.py`, `src/tfb/http_api_write.py`, `src/tfb/static/js/core.js`, `src/tfb/static/js/preview-image.js`, `src/tfb/static/js/preview-modal.js`

- **Full-file edit fetch (`01`):** Keep `GET /_tfb/api/text?tail=0|1` capped at `max_preview_bytes` (`512 KiB`) for fast previews, returning `editable: false` if preview bytes are truncated unless the file qualifies for full edit load (`<= max_edit_bytes`, non-symlink, lossless UTF-8), signaled via a separate capability flag (`can_load_full_edit: true`). Clicking **Edit** on a `512 KiB < size <= 2 MiB` file calls `GET /_tfb/api/text?path=...&mode=edit` to load the entire buffer, verifying `len(raw) == fstat.st_size <= max_edit_bytes` and full-buffer strict UTF-8 decode. Server rejects any truncated or unverified payload and verifies `expected_rev`.
- **Lossless full-buffer UTF-8 & line endings (`07`, `08`):** Require `raw.decode("utf-8", errors="strict")` across the **entire** file before setting `editable=true` or `can_load_full_edit=true`; keep heuristic lossy preview read-only with an explicit warning (`08`). Return `{bom, eol, trailing_nl}` (`LF`, `CRLF`, `CR`, `Mixed`, `None`). Normalize `\r\n` -> `\n` only inside the `<textarea>` editing model so opening a `CRLF`/`CR` file never triggers a false Unsaved badge, and restore the exact original BOM, terminator style, and final-newline state on save (`07`). Keep `Mixed` line-ending files read-only by default (or require explicit confirmation before normalizing).
- **Aligned request body limit (`09`):** Add `max_save_body_bytes` in `ServerConfig` (sized for worst-case JSON escaping plus path/metadata overhead, e.g., `max_edit_bytes * 6 + 65536`) for `/_tfb/api/save` while strictly enforcing `len(encoded_utf8_bytes) <= max_edit_bytes`. Add client-side UTF-8 byte-size preflight keeping the draft intact and reporting clear errors before submission or on `413`.
- **Editor session ownership & serialized save queue (`05`, `06`, `10`, `39`):**
  - Introduce monotonic `previewSessionId` (bumped on open, close, reopen, file switch, or mode switch) and `previewViewReqId` (bumped on Head/Tail/Hex switch and Edit entry). Stale success or error callbacks abort immediately without mutating editor content, notices, dirty state, buttons, or close actions (`10`, `39`).
  - Freeze an immutable `saveSnapshot = { sessionId, path, content, expectedRev }` when submitting a save. Acknowledgement clears dirty state **only** if the live `<textarea>` still matches `saveSnapshot.content`; keystrokes typed while a save is in flight remain dirty and recoverable (`05`).
  - Route Save button, `Ctrl+S`, `Cmd+S`, and Save & Close through one unified submission queue that coalesces identical in-flight snapshots and serializes distinct updates against the latest acknowledged `rev` (`06`).
  - On `409 Conflict`, preserve the draft and present a themed `<dialog>` offering **Reload latest**, **Save as copy**, or **Keep editing** (`04`). Ensure Discard distinguishes unsent drafts from already-in-flight/committed requests (`39`).

### Workstream 4 — Transactional Batch Operations, Upload Lifecycle & Watchdog (`11`–`14`, `16`–`19`, `24`, `41`, `42`, `R2`, `R3`)

**Modules:** `src/tfb/fs.py`, `src/tfb/http_api_write.py`, `src/tfb/http_upload.py`, `src/tfb/server.py`, `src/tfb/static/js/uploads-core.js`, `src/tfb/static/js/uploads-queue.js`, `src/tfb/static/js/picker.js`, `src/tfb/static/js/dnd.js`, `src/tfb/static/js/events-boot.js`

- **Unified Pass-1 overlap & alias preflight (`11`, `12`):** Reject ancestor/descendant overlaps, duplicates, protected browse root, and unsupported entry types (such as POSIX FIFOs/sockets) **before** mutating disk across Move, Copy, and Delete, independent of input order.
- **Structured item-level results & guaranteed notifications (`12`, `13`, `16`, `19`):** Return per-item `results` (`source`, `destination`, `status`: `completed` | `skipped` | `failed` | `partial_source_retained` | `unattempted`, `error`) from Move, Copy, Delete, empty-dir creation, and multipart uploads. Always broadcast `broadcast_change()` for every actually modified parent directory inside `finally:` — even after partial or mid-batch failures. Update UI handlers (`picker.js`, `uploads-core.js`, `uploads-queue.js`) to derive counts exclusively from server `results`, deselect only completed items, and never retry already-completed deletes by pathname.
- **Staging directory copy & cross-device move (`14`, `R2`, `R3`):** Pre-scan source trees to reject unsupported special files and skip active staging entries registered in `_FS_ACTIVE_STAGING`. Copy trees into a sibling staging directory `.tfb-tmp-dir-<pid>-<rand>` registered in `_FS_ACTIVE_STAGING`, then publish via no-clobber rename; clean up **only** the owned staging directory on failure. Handle cross-device moves (`EXDEV`) by staging and publishing at the destination first and removing the source **only** after full publication succeeds; if source removal fails, report `partial_source_retained` explicitly.
- **Upload path conflicts (`18`):** Classify `NotADirectoryError` / file-blocking-parent conflicts inside `http_upload.py` as `409 Conflict` JSON (distinct from `500` storage errors) with zero fabricated saves.
- **Synchronous drop snapshot & enumeration errors (`17`, `41`):** Inside `dnd.js`, synchronously extract all top-level `DataTransferItem` entries (via `webkitGetAsEntry()`), freeze the destination directory (`dest || state.currentPath`), and freeze `conflictPolicy` at the `drop` gesture before awaiting any async filesystem callbacks. In `traverseEntry()`, surface file read failures and incomplete `readEntries()` batches with path and reason instead of silently returning `[]` or a partial subset. Display the frozen destination throughout enumeration and queuing.
- **Honest upload cancellation (`42`):** Track per-file transport state (`queued`, `sending`, `committed`, `failed`, `canceled_unsent`, `outcome_unknown`). When canceled after request bytes have been sent (or on lost/delayed response), mark those items `outcome_unknown`, report them separately from `canceled_unsent`, refresh the destination directory automatically to reconcile, and display server-returned renamed filenames.
- **Watchdog activity protection (`24`):** Wrap every mutating endpoint (`save`, `mkdir`, `rename`, `move`, `copy`, `delete`, legacy `POST`) plus `conflict=skip` request-body draining in `_begin_transfer()` / `_end_transfer()` with `try ... finally` so idle timeout shutdown never fires mid-mutation or skips cleanup/publication.

### Workstream 5 — Zero-Silent-Loss Streaming Downloads & Archives (`21`, `22`, `23`, `34`, `35`)

**Modules:** `src/tfb/http_transfer.py`, `src/tfb/archive.py`, `src/tfb/static/js/uploads-core.js`

- **Offset-accurate `sendfile` fallback & EOF handling (`21`, `22`):** Hoist `offset` and `remaining` outside the `os.sendfile()` branch in `_stream_open_file()`. If `os.sendfile()` raises `BrokenPipeError`/`ConnectionResetError`, abort immediately. If `os.sendfile()` fails with an unsupported-source error after partial progress, continue the read/write fallback loop from the exact unsent `offset` and `remaining`. Treat `sent == 0` or `read() == b""` while `remaining > 0` as a premature EOF error, raise, and set `self.close_connection = True` so no subsequent HTTP/1.1 response can be appended onto a truncated body.
- **Preflighted, fail-loud streaming archives (`23`):**
  - Run archive discovery and readability preflight (opening/stating targets and trees) **before** emitting HTTP `200` headers; return `403`/`404` JSON/error pages for known missing or unreadable sources before streaming starts.
  - Inside `stream_zip_archive()` and `stream_tar_archive()`, remove silent `except OSError: continue` blocks and verify that exact bytes read per member equal its `fstat().st_size` (detecting shrinks/growth/short reads). On any mid-stream read or serialization error, **abort immediately without writing** the ZIP Central Directory, TAR EOF blocks, or HTTP chunked `0\r\n\r\n` terminator, and set `self.close_connection = True` so every client and extractor flags the archive as incomplete rather than silently valid.
- **Bulk ZIP UX & documented capacity bounds (`34`, `35`):** Add an `AbortController`-backed cancel button and honest preparation/streaming status indicator for multi-selection POST ZIP downloads in `uploads-core.js` (`34`). Document preflight tree-walk metadata cost, startup latency, and browser Blob memory/storage limits transparently in [architecture/backend-and-api.md](architecture/backend-and-api.md) and [architecture/frontend-ui.md](architecture/frontend-ui.md) without weakening `23`'s completeness guarantee (`35`).

### Workstream 6 — Recursive Search, Large-Directory Watcher & Selection Sync (`25`–`28`, `47`, `R4`)

**Modules:** `src/tfb/fs.py`, `src/tfb/http_api_read.py`, `src/tfb/watcher.py`, `src/tfb/http_handler.py`, `src/tfb/static/js/state-selection.js`, `src/tfb/static/js/ws.js`, `src/tfb/static/js/events-boot.js`, `src/tfb/static/js/uploads-core.js`

- **Generation-guarded recursive search (`25`, `26`):** Guard `runRecursiveSearch()` with monotonic `searchReqId` and verify `(currentPath, filterText, showHidden, recursiveSearch, listReqId)` match before rendering results or errors (`25`). Preserve active recursive search semantics on manual refresh, WS live sync, reconnect, and upload completion, marking results as refreshing while reloading and reconciling `state.selected` against fresh search results rather than direct children only (`26`).
- **Hidden-subtree pruning & incremental deadline (`27`, `28`):** Add `include_hidden=0|1` to `/_tfb/api/search` (defaulting to `0` when the UI hidden toggle is off) so hidden directories are pruned before applying the `200`-result cap (`27`). Stream `os.scandir()` incrementally instead of calling `list(scanner)` up front, checking `time.monotonic() >= deadline` per entry and reporting `truncated: true` accurately (noting that a single blocking OS syscall may exceed the soft budget) (`28`).
- **Large-directory watcher fidelity & sync reconciliation (`47`, `R4`):** In `src/tfb/watcher.py`, when Linux `inotify` fires on a directory exceeding `_WATCH_MAX_ENTRIES` (`2,000`), forward the event without letting the coarse `("large", ...)` snapshot suppress in-place edits; under polling fallback above `2,000` entries, flag the directory as `freshness: "uncertain"` in WebSocket messages and display a subtle reconciliation hint in the UI (`47`). Trigger directory/search reconciliation on WebSocket reconnect (never let the `Live` badge imply freshness after a gap), and disclose any selected items currently hidden by filters or search inside destructive confirmation prompts (`R4`).

### Workstream 7 — Online Diff Accuracy & 64-Bit Hex Viewer (`29`–`33`, `46`, `R6`)

**Modules:** `src/tfb/diff.py`, `src/tfb/http_api_read.py`, `src/tfb/static/js/diff-render.js`, `src/tfb/static/js/diff-modal.js`, `src/tfb/static/js/preview-hex.js`

- **Truthful Diff verdicts (`29`, `30`):** Compute whole-file identity strictly from complete byte sequences of stable revisions (never infer `identical=true` from matching `"Mixed"` EOL classes alone). Detect bare `\r` endings, track `lossy_decode`, distinguish `identical` (exact byte equality), `text_identical` (text matches under active options), and `unknown` (incomplete/uncertain). When `ignore_ws` is active and bytes differ, display `Equivalent (whitespace ignored)` instead of `✓ Identical` (`30`).
- **Lossless, complete patch export (`31`, `32`):** Emit `\ No newline at end of file` markers in `_buildUnifiedPatch()` for both directions of trailing-newline differences. Disable **Copy patch** and **Download patch** (with explanatory tooltip/reason) whenever the comparison is truncated, Head/Tail windowed, stale, loading, `ignore_ws`-normalized, lossy-decoded, or contains metadata differences (BOM / EOL-only) that cannot round-trip faithfully.
- **Unicode code-point highlight slicing (`33`):** Convert line text to code-point arrays (`Array.from(str)`) in `_appendMarkedText()` so Python character spans align accurately with JavaScript rendering across supplementary-plane emoji and combining sequences.
- **53-bit-safe Hex offsets (`46`):** Replace 32-bit `(num >>> 0)` formatting in `_hex8()` with safe integer hex formatting (up to `Number.MAX_SAFE_INTEGER`, `8 PiB`, dynamically widening beyond `8` hex digits above `0xFFFFFFFF`). Reject negative, non-finite, or unsafe-integer Go-to inputs explicitly with a toast error.
- **Revision-bound read consistency (`R6`):** Return `(rev_a, rev_b)` from `/_tfb/api/diff`, validate them on gap-expansion `slice_a`/`slice_b` requests (returning `409 Conflict` if either file changed mid-inspection), and send `If-Match` / verify returned strong `ETag` across Hex viewer `Range` page loads to prevent mixing bytes from different file revisions.

---

## 3. Complete Finding & Risk Traceability Matrix

### 3.1 Findings `01`–`47` (`13 P0`, `26 P1`, `8 P2`)

| ID | Priority | Wave | Workstream | `v2.2.3` Modules | Target Contract & Disposition |
| :---: | :---: | :---: | :---: | :--- | :--- |
| `01` | `P0` | `1a` | WS 3 | `config.py`, `http_api_read.py`, `http_api_write.py`, `preview-modal.js` | Preview stays `512 KiB`; **Edit** fetches `?mode=edit` up to `2 MiB` full verified buffer; truncated data never saved. |
| `02` | `P0` | `1a` | WS 1 | `fs.py`, `http_handler.py`, `http_api_read.py`, `http_api_write.py`, `http_upload.py`, `watcher.py`, `core.js` | Split `encoded=True` vs `encoded=False`; zero double URL decoding across all routes, history, and WS. |
| `03` | `P1` | `1a` | WS 2 | `http_api_write.py`, `http_upload.py`, `preview-modal.js` | Preserve safe `st_mode & 0o777` (strip `0o7000`); detect `st_nlink > 1` hard-link splits and require opt-in (`409`). |
| `04` | `P0` | `1a`–`1c` | WS 2/3 | `fs.py`, `http_api_read.py`, `http_api_write.py`, `preview-modal.js` | Strict `expected_rev` precondition (`428` missing in 1c, `409` stale); conflict recovery modal preserves draft. |
| `05` | `P0` | `1a` | WS 3 | `preview-modal.js` | Acknowledgement applies only to submitted snapshot; subsequent keystrokes remain dirty and recoverable. |
| `06` | `P1` | `1a` | WS 3 | `preview-modal.js` | Unified serialized save queue across button, `Ctrl/Cmd+S`, and Save & Close; coalesce identical in-flight saves. |
| `07` | `P1` | `1a` | WS 3 | `http_api_read.py`, `http_api_write.py`, `preview-modal.js` | Preserve BOM, `LF`/`CRLF`/`CR`, and final-newline state; no false dirty state on open; `Mixed` read-only or explicit confirm. |
| `08` | `P1` | `1a` | WS 3 | `fs.py`, `http_api_read.py` | Full-buffer strict UTF-8 round-trip required before edit enabled; lossy previews stay read-only with warning. |
| `09` | `P1` | `1a` | WS 3 | `config.py`, `http_base.py`, `http_api_write.py`, `preview-modal.js` | Separate `max_save_body_bytes` envelope from `max_edit_bytes` payload check; client byte preflight preserves draft. |
| `10` | `P0` | `1a` | WS 3 | `preview-modal.js` | `previewViewReqId` invalidates stale preview/error responses on Edit entry, mode switch, or file switch. |
| `11` | `P1` | `2a` | WS 4 | `fs.py`, `http_api_write.py`, `picker.js`, `dnd.js` | Order-independent Pass-1 overlap/duplicate/alias preflight before any move/copy mutation. |
| `12` | `P1` | `2a` | WS 4 | `http_api_write.py`, `uploads-core.js` | Pass-1 overlap/root/unsupported-type preflight before first delete; `finally:` notifies all touched parents. |
| `13` | `P1` | `2a` | WS 4 | `http_api_write.py`, `picker.js`, `uploads-core.js` | Item-level `results` statuses and actual destination names on batch errors; retry unresolved items only. |
| `14` | `P1` | `2a` | WS 4 | `http_api_write.py` | Stage directory copies in owned `.tfb-tmp-dir-<pid>-<rand>` and publish atomically via no-clobber rename; clean owned staging only. |
| `15` | `P0` | `1a` | WS 2 | `http_upload.py`, `fs.py` | Kernel no-clobber `os.link` + `unlink` (plus dir lock / `RENAME_NOREPLACE`) for `rename`/`skip`; zero silent concurrent clobber. |
| `16` | `P1` | `2a` | WS 4 | `http_upload.py`, `uploads-queue.js` | Server returns per-directory outcomes (`created`/`existing`/`failed`/`unattempted`); UI never counts requests as successes. |
| `17` | `P1` | `2a` | WS 4 | `uploads-queue.js` | Surface unreadable file and incomplete `readEntries()` errors with path/reason; unknown counts stay unknown. |
| `18` | `P2` | `2a` | WS 4 | `http_upload.py` | *(Correction verified in audit: generic `500` JSON already returned.)* Classify blocked-parent conflict as `409 Conflict`. |
| `19` | `P1` | `2a` | WS 4 | `http_upload.py` | Multipart error responses report previously committed parts/dirs accurately and broadcast touched parents in `finally:`. |
| `20` | `P1` | `1a` | WS 1 | `fs.py`, `archive.py`, `watcher.py`, `http_api_write.py`, `http_upload.py` | Replace `.tfb-tmp-` prefix hiding with `_FS_ACTIVE_STAGING` registry so user `.tfb-tmp-*` files stay visible and exportable. |
| `21` | `P0` | `2a` | WS 5 | `http_transfer.py` | Track `offset`/`remaining` across `os.sendfile` into fallback so already-sent prefixes are never resent. |
| `22` | `P1` | `2a` | WS 5 | `http_transfer.py` | Fail immediately on premature EOF (`remaining > 0`) and set `close_connection = True` to forbid socket reuse. |
| `23` | `P0` | `2a` | WS 5 | `archive.py`, `http_transfer.py` | Preflight before HTTP `200`; abort mid-stream errors without ZIP CD / TAR EOF / chunk `0\r\n\r\n`; verify exact byte counts. |
| `24` | `P1` | `2a` | WS 4 | `server.py`, `http_api_write.py`, `http_upload.py` | Track all mutations and `conflict=skip` body drain via `_begin_transfer()` / `_end_transfer()` to block premature idle shutdown. |
| `25` | `P1` | `3a` | WS 6 | `state-selection.js` | Guard recursive search with `searchReqId` + `(dir, query, showHidden, listReqId)` check before rendering. |
| `26` | `P1` | `3a` | WS 6 | `state-selection.js`, `events-boot.js`, `uploads-queue.js` | Preserve active recursive search across refresh, WS sync, and uploads; reconcile selection against search results. |
| `27` | `P2` | `3a` | WS 6 | `fs.py`, `http_api_read.py`, `state-selection.js` | *(Policy decision.)* Exclude hidden subtrees server-side (`include_hidden=0`) before applying the `200`-item search limit. |
| `28` | `P2` | `3a` | WS 6 | `fs.py` | Stream `os.scandir()` incrementally with per-entry deadline checks; report `truncated: true` and note soft syscall limit. |
| `29` | `P1` | `3a` | WS 7 | `diff.py`, `diff-render.js` | Require full stable byte sequences for `identical`; detect bare `\r` and lossy decode; separate `text_identical`/`unknown`. |
| `30` | `P2` | `3a` | WS 7 | `diff.py`, `diff-render.js` | *(Wording decision.)* Render `Equivalent (whitespace ignored)` instead of unqualified `✓ Identical` when `ignore_ws` is active. |
| `31` | `P1` | `3a` | WS 7 | `diff-render.js` | Emit `\ No newline at end of file` in unified patches; refuse lossless export when unrepresentable. |
| `32` | `P1` | `3a` | WS 7 | `diff.py`, `diff-render.js`, `diff-modal.js` | Disable Copy/Download Patch for truncated, windowed, stale, pending, `ignore_ws`, lossy, or metadata-only diffs. |
| `33` | `P2` | `3a` | WS 7 | `diff-render.js` | Slice inline highlight marks using Unicode code points (`Array.from`) for emoji/non-BMP accuracy. |
| `34` | `P2` | `2a` | WS 5 | `uploads-core.js` | *(Capacity limit.)* Add cancelable preparation status UI for multi-select Blob ZIP; document browser memory/latency limit. |
| `35` | `P2` | `2a` | WS 5 | `archive.py`, `docs/architecture/backend-and-api.md` | *(Capacity limit.)* Document preflight tree-walk latency/memory bounds; retain preflight needed by `23`. |
| `36` | `P1` | `1a`–`1c` | WS 1 | `fs.py`, `http_upload.py`, `uploads-queue.js` | Reject literal `\` in upload filenames and `empty_dirs` with `400 Bad Request` (`/` is sole separator); Wave 1b Plan A updates `test_fs_multipart.py`. |
| `37` | `P0` | `1a` | WS 2 | `fs.py`, `http_api_write.py`, `picker.js` | Dynamic destination case/Unicode-alias probe catches `Cat`/`cat` collisions on case-insensitive volumes while keeping them legal on POSIX case-sensitive volumes. |
| `38` | `P0` | `1a`–`1c` | WS 2 | `uploads-core.js`, `http_api_write.py` | Bind delete prompt to `(path, kind, rev)`; reject file->directory replacement with `409` instead of recursive `rmtree`. |
| `39` | `P0` | `1a` | WS 3 | `preview-modal.js` | Monotonic `previewSessionId` isolates every editor lifetime across Discard, close/reopen, and file switch. |
| `40` | `P0` | `1a` | WS 2 | `fs.py`, `http_api_read.py`, `http_api_write.py`, `preview-modal.js` | Disable inline editing through leaf symlinks; enforce `O_NOFOLLOW` + ancestor verification on save; update docs. |
| `41` | `P0` | `2a` | WS 4 | `dnd.js`, `uploads-queue.js` | Capture top-level entries, drop destination, and conflict policy synchronously on `drop`; navigation never redirects pending work. |
| `42` | `P1` | `2a` | WS 4 | `uploads-queue.js`, `events-boot.js` | Distinguish `canceled_unsent` vs `outcome_unknown` on cancel; auto-refresh to reconcile and show actual renamed paths. |
| `43` | `P1` | `1a` | WS 2 | `fs.py`, `http_transfer.py` | Strengthen `make_etag()` (`ino`, `ctime_ns`, `mtime_ns`, `size`, SHA-256 prefix for `<= 2 MiB`; weak fallback when uncertain). |
| `44` | `P1` | `1a` | WS 2 | `http_transfer.py` | Strictly accept only matching strong quoted ETags for `If-Range`; weak/date/stale/malformed values serve full `200`. |
| `45` | `P1` | `1a` | WS 2 | `http_api_read.py`, `preview-image.js` | Hash + `fstat()` single open fd before/after in `api_checksum()`; `409` on mid-read change; bind preview hash to `rev`. |
| `46` | `P2` | `3a` | WS 7 | `preview-hex.js` | Replace 32-bit `>>> 0` with safe 53-bit hex offset formatting (dynamic width > `0xFFFFFFFF`) and strict Go-to validation. |
| `47` | `P1` | `3a` | WS 6 | `watcher.py`, `http_handler.py`, `ws.js`, `events-boot.js` | Forward `inotify` events for `> 2,000`-entry dirs directly; disclose uncertain freshness in UI under polling `> 2,000`. |

### 3.2 Risk Investigations `R1`–`R6`

| Risk | Wave | Target Surfaces | Investigation & Passing Condition |
| :---: | :---: | :--- | :--- |
| `R1` | `1a` | `http_api_write.py`, `http_upload.py`, `docs/architecture/security-model.md` | Add staging `fsync` before publish; simulate interrupted temp write/low-space error; document atomic-publication vs power-loss durability boundary clearly. |
| `R2` | `2a` | `http_api_write.py` | Simulate `EXDEV` cross-device move, write failure, and failed source unlink; preserve complete copy and return `partial_source_retained` without silent loss. |
| `R3` | `1a`/`2a` | `fs.py`, `http_api_write.py`, `archive.py` | Copy/archive tree during active large upload; verify `_FS_ACTIVE_STAGING` keeps unfinished staging excluded and cleanup deletes only owned temp objects. |
| `R4` | `3a` | `ws.js`, `events-boot.js`, `uploads-core.js`, `state-selection.js` | Interrupt WS, modify files, reconnect, apply filters hiding selected items; verify auto-reconciliation and hidden-selection count disclosure before destructive confirm. |
| `R5` | `1a` | `fs.py`, `http_api_write.py`, `http_upload.py` | Test leading/trailing whitespace, NFD/NFC Unicode pairs, reserved names, and case-only renames; disclose or refuse non-preservable names and preflight collisions. |
| `R6` | `3a` | `diff.py`, `http_api_read.py`, `diff-render.js`, `preview-hex.js` | Modify source during Diff, gap expansion, and Hex pagination; verify `rev_a`/`rev_b` and `ETag`/`If-Match` reject mixed-revision slices with `409`/reload prompt. |

---

## 4. Baseline Witness Controls & 5-Layer Verification Contract

### 4.1 Mandatory Baseline Witness Controls

Every witness reproduced in the `v2.2.2` audit report MUST have a deterministic passing regression test in `v2.2.4` before release sign-off:

| Witness | `v2.2.2` Baseline Observation | `v2.2.4` Passing Evidence Required |
| :--- | :--- | :--- |
| `01` · append 1 byte at `768 KiB` | Saved `524,289 B` after Head edit | Exact `786,433 B` via `?mode=edit` full load (plus refusal tests above `2 MiB` and on partial buffers) |
| `02` · `a%20b.txt` & `a b.txt` siblings | Rename, move, and delete acted on decoded sibling | Only selected entry changes across list, history, preview, edit, download, rename, move, delete, archive, Diff, and watch |
| `15` · two concurrent same-name uploads | Both claimed same path; one payload lost | Two distinct saved paths under `rename`; one saved and one `skipped` under `skip`; existing data untouched |
| `23` · source read fails at byte `524,288` | ZIP passed `testzip()` missing `75,712 B` | Preflight `403`/`404` when known, or aborted incomplete stream with no ZIP CD / TAR EOF / chunk `0\r\n\r\n` |
| `37` · `m1/Cat` & `m2/cat` move | Count `2`, one file left on case-insensitive volume | Both sources preserved on conflict on case-insensitive volumes; both moved distinctly on case-sensitive volumes |
| `38` · file replaced by directory | File delete prompt ran recursive `rmtree` | Replacement directory and child untouched; explicit `409 Conflict` with fresh reload prompt |
| `44` · `If-Range` validator controls | Stale date and weak tag returned `206` | Strong matching ETag -> `206`; weak tag, HTTP-date, stale tag, malformed -> full `200 OK` |
| `47` · `2,000` vs `2,001` entry directory | Equal snapshot hid in-place edit at `2,001` | Change detected via `inotify`, or uncertain freshness disclosed in UI under polling fallback, on both sides of `2,000` |

### 4.2 Independent Verification & Environment Matrix

- **Before/after disk manifests:** Assert names, entry types, exact bytes or SHA-256 digests, sizes, POSIX permission bits, hard-link counts, symlink targets, untouched siblings, sources, destinations, and zero leftover owned temp files. HTTP `200`, UI toasts, entry counts, and `zipfile.testzip()` alone never establish completeness.
- **Deterministic barrier tests:** Retain forced-order tests using synchronization events/delayed routes alongside normal integration tests for `05`, `06`, `10`, `14`, `15`, `21`–`24`, `38`–`42`, `45`, and `R6`.
- **Both runtime modes:** Run verification against both modular `PYTHONPATH=src python3 -m tfb` and regenerated standalone `file_browser.py` (`python3 -BP scripts/build.py --check --stats`).
- **Environment matrix:** Test case-sensitive volume (Linux default), simulated/real case-insensitive destination (`37`), real/simulated `EXDEV` cross-device move (`R2`), polling watcher and Linux `inotify` (`47`), desktop + `360px` mobile + Light/Dark + `--read-only` + `prefers-reduced-motion` Playwright E2E. Explicitly document any unavailable OS/hardware environment in the release evidence report; **never** count skipped tests as passes.

---

## 5. Phased Execution Runbook & Per-Commit Governance Discipline

Because `governance-audit` rejects any non-merge commit mixing Governance-Protected paths with runtime `src/tfb/**` paths, and `dev-diff` forbids `tests/` edits on `dev`, execution proceeds strictly through isolated waves:

| Wave | Owner & Branch | Scope | Mandatory Gate |
| :--- | :--- | :--- | :--- |
| **Wave 0a: Plan & Archive** *(done)* | Dev (`dev`) | Archive `docs/upgrade-v2.2.3.md` verbatim to [archive/upgrade-v2.2.3.md](archive/upgrade-v2.2.3.md); publish `docs/upgrade-v2.2.4.md`; update living-doc links (`docs/README.md`, `docs/design.md`, `docs/architecture/overview.md`, `README.md`). Zero code, `tests/`, or Governance edits. | `check_guardrails.py`, `governance-audit`, `dev-diff`, zero CJK/broken links, Human commit approval. |
| **Wave 0b: Budget Waiver** *(done)* | Governance Mode (`dev`, isolated commits) | Register Human-approved `WAIVER-v2.2.4-01` (`310 / 108 / 58 KiB`) and `WAIVER-v2.2.4-02` (`360 / 124 / 64 KiB` for Waves 2–3) in [waivers.json](waivers.json) and [architecture/budgets.json](architecture/budgets.json) with `max_values`/`min_values` guardrail enforcement. | `check_guardrails.py`, `governance-audit`, Human commit approval. |
| **Wave 1a: Identity, No-Clobber & Safe Editor** *(done)* | Dev (`dev`) | Implement Workstreams 1–3 (`01`, `02`, `03`, `05`–`10`, `15`, `20`, `37`, `39`, `40`, `43`–`45`, `R1`, `R5`) plus additive precondition support and `DEF-v2.2.4-01..05` fixes; rebuild `file_browser.py`. | `build.py --check --stats`, `node --check`, `verify.py --full --mode dev-provenance --base origin/main`, push `origin/dev`. |
| **Wave 1b: Plan A + Wave 1 QA** *(done — PR #17)* | **Independent Test Conversation** (`test`, PR -> `dev`) | Update legacy callers in `tests/test_http_api.py`, `tests/test_edge_cases_and_cli.py`, and `tests/test_ws_security_cli.py` to supply `rev`/`kind`; update `tests/test_fs_multipart.py` backslash expectation for `36`; add 5-layer regressions for Wave 1a (incl. Witnesses `01`, `02`, `15`, `37`, `44`). Merge Commit (`--no-ff`) PR #17 (`2629f4b`). | `verify.py --full --mode test-diff --base origin/dev` (`0 skipped`), SHA-Bound Test Evidence Report, push `dev` before `test`. |
| **Wave 1c: Strict Precondition & Backslash Lock** *(done)* | Dev (`dev`) | Flip missing preconditions to strict `428 Precondition Required` across `/_tfb/api/save`, `/_tfb/api/delete`, `/_tfb/api/rename`, `/_tfb/api/move`, and legacy `POST ?action=delete|rename`; strictly reject `\` in uploads (`36`) with `400 Bad Request`; fix `DEF-v2.2.4-06..07`; rebuild `file_browser.py`. | `build.py --check --stats`, `verify.py --full --mode dev-provenance --base origin/main`, push `origin/dev`. |
| **Wave 1d: Strict-Lock QA** *(done — PR #18)* | **Independent Test Conversation** (`test`, PR -> `dev`) | Add deterministic regressions for missing precondition -> `428`, stale/type-replaced -> `409`, backslash upload -> `400`, and Witness `38`. Merge Commit (`--no-ff`) PR #18 (`b352bf7`). | `verify.py --full --mode test-diff --base origin/dev` (`0 skipped`), SHA-Bound Test Evidence Report. |
| **Wave 2a: Batch, Upload & Streaming Safety** *(done)* | Dev (`dev`) | Implement Workstreams 4–5 (`11`–`14`, `16`–`19`, `21`–`24`, `34`–`35`, `41`–`42`, `R2`, `R3`) and `DEF-v2.2.4-08..13` fixes; rebuild `file_browser.py`. | `build.py --check --stats`, `node --check`, `verify.py --full --mode dev-provenance --base origin/main`, push `origin/dev`. |
| **Wave 2b: Wave 2 QA** *(done — PR #19)* | **Independent Test Conversation** (`test`, PR -> `dev`) | Add 5-layer deterministic barrier/fault-injection regressions (incl. Witness `23`, `sendfile` partial fallback, premature EOF, `EXDEV` move, active upload copy, drop-navigation race, cancel reconciliation, idle watchdog CLI test). Merge Commit (`--no-ff`) PR #19 (`c293e53`). | `verify.py --full --mode test-diff --base origin/dev` (`0 skipped`), SHA-Bound Test Evidence Report. |
| **Wave 3a: Search, Watcher, Diff & Hex** *(done)* | Dev (`dev`) | Implement Workstreams 6–7 (`25`–`33`, `46`–`47`, `R4`, `R6`), `DEF-v2.2.4-14..19`, and archive `_end_transfer()` race fix; rebuild `file_browser.py`. | `build.py --check --stats`, `node --check`, `verify.py --full --mode dev-provenance --base origin/main`, push `origin/dev`. |
| **Wave 3b: Wave 3 QA** *(done — PR #20)* | **Independent Test Conversation** (`test`, PR -> `dev`) | Add 5-layer regressions (incl. Witness `47`, stale search ordering, hidden-subtree pruning, incremental deadline, Diff EOL/BOM/patch round-trip, emoji highlight offsets, `> 4 GiB` sparse Hex offset, revision-bound Diff/Hex). Merge Commit (`--no-ff`) PR #20 (`fb1c9fd`). | `verify.py --full --mode test-diff --base origin/dev` (`0 skipped`), SHA-Bound Test Evidence Report. |
| **Wave 4: Release Sync (`v2.2.4`)** *(Phase 6a in progress)* | Dev (`dev`) -> Test (`test`) -> Human (`main`) | Phase 6a sync (`VERSION` = `2.2.4`, `src/tfb/config.py`, `src/tfb/http_handler.py` docstring, rebuilt `file_browser.py`, 4 regenerated screenshots via `scripts/generate_screenshots.py`, `CHANGELOG.md`, `README.md`, `docs/design.md`, `docs/architecture/*.md`, `docs/upgrade-v2.2.4.md`); Phase 6b independent `test` final sign-off; Phase 6c push `dev` before `test`, Merge Commit PR `dev -> main`, annotated tag `v2.2.4`, fast-forward `dev` & `test`. | `verify.py --full` (`0 skipped`), CI green, explicit Human approval at every commit/push/PR/tag step. |

---

## 6. Release Sign-Off Acceptance Criteria

- [x] **Wave 0a:** `docs/upgrade-v2.2.3.md` archived verbatim to [archive/upgrade-v2.2.3.md](archive/upgrade-v2.2.3.md) and `docs/upgrade-v2.2.4.md` published with zero broken links and zero CJK characters.
- [x] **Wave 0b:** `WAIVER-v2.2.4-01` and `WAIVER-v2.2.4-02` (`budget-ceiling`) recorded in [waivers.json](waivers.json) and ceilings updated in [architecture/budgets.json](architecture/budgets.json) via isolated Governance commits.
- [x] **All 13 `P0` findings closed:** `01`, `02`, `04`, `05`, `10`, `15`, `21`, `23`, `37`, `38`, `39`, `40`, `41` proven preserved or explicitly refused with zero reachable data-loss paths (verified in PRs `#17`–`#20`).
- [x] **All 26 `P1` findings closed:** `03`, `06`–`09`, `11`–`14`, `16`–`17`, `19`–`20`, `22`, `24`–`26`, `29`, `31`–`32`, `36`, `42`–`45`, `47` satisfy integrity criteria with bounded residual risks explicitly documented (verified in PRs `#17`–`#20`).
- [x] **All 8 `P2` findings closed:** `18`, `27`–`28`, `30`, `33`–`35`, `46` resolved with contracts, disclosures, and tests (verified in PRs `#17`–`#20`).
- [x] **All 6 risk investigations dispositioned:** `R1`–`R6` verified with recorded evidence and explicit limitations.
- [x] **All 8 baseline witness controls passing:** `01`, `02`, `15`, `23`, `37`, `38`, `44`, `47` pass independently verified disk/byte checks in both modular and standalone bundle modes.
- [x] **Budget, determinism & quality gates green:** `file_browser.py` (`359,765 B` / `351.3 KiB` disk, `117,550 B` / `114.8 KiB` `gzip -9` wire, `59,771 B` / `58.4 KiB` cold shell gzip; `7,875` lines) strictly within [architecture/budgets.json](architecture/budgets.json) ceilings, `0` cross-file JS forward refs, `node --check` passing, and `python3 -BP scripts/verify.py --full` passing (`193` tests, `41` E2E, `26` framework self-tests, **`0 skipped`**).
- [ ] **Release `v2.2.4` synced & published:** Phase 6a synced on `dev` (`VERSION`, `config.py`, `http_handler.py` docstring, `file_browser.py`, all 4 `1280×800` screenshots, `CHANGELOG.md`, `README.md`, `docs/design.md`, and living specs under `docs/architecture/`); pending Phase 6b independent `test` final sign-off, Phase 6c Merge Commit PR `dev -> main`, tag `v2.2.4`, and fast-forward of permanent `dev`/`test` branches.
