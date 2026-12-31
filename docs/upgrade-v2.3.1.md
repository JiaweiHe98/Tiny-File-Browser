# Tiny File Browser v2.3.1 — Active-File Ergonomics & Behavioral Contract

> **Current Step:** `Release-A` (synced, ready for `Release-B`/`Release-C`) | **Progress:** `Prep-A ✓` · `Wave 1a ✓` · `Wave 1b ✓` · `Release-A ✓` · `Release-B ▶` · `Release-C ○`  
> **Baseline:** `v2.3.0` (`574d06c`) | **Delivery:** Single-pass (`1 Dev` → `1 Test` → `Release`)  
> **Canonical Contract:** [architecture/file-semantics.md](architecture/file-semantics.md)

---

## 1. Scope (3 Focused Items)

`v2.3.1` closes out the file-integrity overhaul by removing real-world UX friction on actively changing files (such as live log files) and eliminating unnecessary full-file double-hashing on large files:

1. **Delete / Rename / Move Escape Hatch & No Forced Large-File Hashing:**
   - Default metadata precondition `(kind, dev, ino, size, mtime, ctime)` stays active; stop returning `409 coarse_timestamp_unverifiable` or forcing pre-action 2-pass `/checksum` SHA-256 on `> 2 MiB` files.
   - On `409 conflict`, the UI offers a themed `<dialog>` **Force** action (`force: true`). The backend still verifies **`(kind, dev, ino)`** matches `expected_rev` (blocking swapped files) while allowing `size`/`mtime`/`ctime` drift.
2. **Best-Effort Default Downloads, Archives & Read-Only Previews:**
   - Unconditional downloads and `Range` requests (`http_transfer.py`), ZIP/TAR archives (`archive.py`), and read-only previews (`api_text` `mode=preview`) run single-pass best-effort (`os.sendfile()` enabled where supported), never aborting mid-stream when an active log file grows.
   - Explicit `If-Match` / `If-Range` requests and Edit Mode (`mode=edit` + `/save`) remain strictly verified.
3. **Inode-Stable Selection Retention (`PinnedSelection`) & Dedicated Semantics Doc:**
   - `reconcileSelection()` keeps an item selected across refreshes when the **same `(kind, dev, ino)`** merely changes `size`/`mtime`, deselecting only on removal, kind change, or inode replacement.
   - Publish [architecture/file-semantics.md](architecture/file-semantics.md) as the permanent Single Source of Truth for Hard Guarantees, Best-Effort/Escape Hatches, and Explicit Non-Goals.

---

## 2. Explicit Non-Scope

- Cross-FS `xattr` / hard-link / FUSE `no-clobber` escape hatches → deferred to [upgrade-v2.3.2.md](upgrade-v2.3.2.md).
- New productivity features (e.g., resumable transfers) → deferred to `v2.4.0+`.

---

## 3. Verification Gate

- Single Dev pass: `python3 -BP scripts/build.py --check --stats`, `node --check src/tfb/static/js/*.js`, `python3 -BP scripts/check_guardrails.py --base origin/main`, and targeted local verification.
- Single Test pass (`test` branch): update affected `v2.3.0` strict-refusal assertions to the `v2.3.1` contract (registering any required waiver transparently in [waivers.json](waivers.json)) + add live-log Delete (`force: true`), Best-Effort Download/Archive/Preview, and inode-stable selection coverage.
