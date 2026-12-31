# File Operation Semantics & Explicit Non-Goals

> **Baseline:** `v2.3.2`  
> **Scope:** Single Source of Truth for what Tiny File Browser strictly guarantees, what operates on practical POSIX best-effort / escape-hatch semantics, and what is explicitly a Non-Goal.

Tiny File Browser is a **fast, ergonomic SFTP replacement over VPN/SSH**, not a transactional database. Like `sftp`, `scp`, Finder, and Nautilus, it follows practical POSIX file semantics: protect user data against silent corruption and path traversal, while never letting theoretical concurrency edge cases lock out everyday operations (such as deleting or downloading a live log file).

---

## 1. Hard Guarantees (Always Enforced)

These invariants are never relaxed:

1. **Path Confinement & Symlink Safety:** All read/write paths stay strictly inside the configured browse root. Mutating endpoints operate on symlinks themselves (`resolve_entry_path`) and never follow leaf symlinks into arbitrary targets.
2. **Atomic Writes & Default No-Clobber:** Uploads and inline saves write to sibling `.tfb-tmp-*` staging files and publish atomically. Existing files are never silently overwritten unless the user explicitly chooses Overwrite.
3. **Inline Text Editor Safety (`/save` & `?mode=edit`):**
   - Inline editing always loads the full file up to `max_edit_bytes` (never a truncated preview).
   - Saving strictly requires a matching content-bound `expected_rev` (`409 conflict` on external edits), preserves drafts on conflict, and blocks editing binary/mixed-EOL files and leaf symlinks.
4. **Explicit HTTP Preconditions:** Requests carrying explicit `If-Match` or `If-Range` headers continue to enforce strict byte/revision coherence (`412 Precondition Failed` on mismatch).
5. **Safe Cross-Device Move Cleanup:** Cross-device (`EXDEV`) moves never blindly `shutil.rmtree(src)`; source entries are removed only after destination publication succeeds.

---

## 2. Best-Effort Defaults & Practical Escape Hatches

### Active in `v2.3.1` (Active/Growing Files & Large-File Ergonomics)

| Operation | Default Behavior | Escape Hatch / Concurrent-Writer Behavior |
| :--- | :--- | :--- |
| **Delete / Rename / Move** | Checks `(kind, dev, ino, size, mtime, ctime)` metadata precondition (no forced full-file SHA-256 pre-hashing on `> 2 MiB` files). | On `409 conflict` (e.g., a live log file being appended), the UI offers a **Force** action (`force: true`). The backend still verifies **`(kind, dev, ino)`** matches the selected file (blocking swapped/replaced files), while permitting `size`/`mtime`/`ctime` drift. |
| **Download & `Range` (unconditional)** | Single-pass **best-effort** streaming (`os.sendfile()` zero-copy when eligible), serving up to the opened `Content-Length`. | Does **not** re-read/hash files twice or abort mid-stream if an external process appends to the file while downloading. |
| **ZIP / TAR Archive Export** | Single-pass **best-effort** streaming per member up to its opened `st_size`. | Does **not** abort the entire archive because one log file inside a folder grew during export. |
| **Read-Only Text Preview (`mode=preview`)** | Single-pass **best-effort** snapshot of the current preview slice. | Never returns `409 file_changed` just because a log file appended while opening preview. |
| **Directory Selection (`PinnedSelection`)** | Tracks selected entries by `(kind, dev, ino)`. | Refresh keeps an item selected if the **same inode** merely changed `size`/`mtime`. Auto-deselects only when an entry vanishes, changes kind, or is replaced by a different inode. |

### Active in `v2.3.2` (Cross-Storage & Heterogeneous Mount Escape Hatches)

- **Cross-FS `xattr` / Resource-Fork Loss (`409 secondary_data_unsupported`):** Default behavior warns when destination storage cannot store user xattrs or macOS resource forks; the UI offers a user-confirmed **"Continue without attributes"** escape hatch (`ignore_secondary_data: true`) on Copy, Move, and Save.
- **Cross-FS Hard-Link Move (`409 hard_link_cross_volume_unsupported`):** Default behavior warns when moving a folder with intra-tree hard links onto a volume without hard-link support (e.g., FAT32/exFAT); the UI offers **"Move as independent copies"** (`break_hard_links: true`).
- **Non-Atomic Mounts (FUSE / SMB / NFS):** When destination storage lacks both `RENAME_NOREPLACE`/`RENAME_EXCL` and hard-link support, Upload, Rename, Copy, and Move fall back safely to an existence check + `os.replace`/`os.rename` under the directory lock instead of failing with `409 no_clobber_unsupported`.

---

## 3. Explicit Non-Goals

Tiny File Browser explicitly does **not** guarantee:

1. **Snapshot Isolation or POSIX ACID Transactions:** Without OS/filesystem snapshots (ZFS/Btrfs/APFS clones), concurrent external writers modifying files during a Download, Archive, Copy, or Preview can produce a point-in-time best-effort byte stream.
2. **Cryptographic Defense Against Coarse-Timestamp Same-Inode Tampering on Large Files:** On coarse-timestamp volumes (e.g., FAT32 2-second mtime), files `> 2 MiB` are identified by `(dev, ino, size, mtime, ctime)` rather than forcing full-file multi-pass SHA-256 reads before every Delete, Rename, Move, or Download.
3. **Lossless OS-Specific Metadata Across Incompatible Filesystems:** Preserving macOS extended attributes, resource forks, or hard-link topologies onto FAT32/exFAT/SMB/FUSE is best-effort/opt-in rather than a hard requirement when the target filesystem does not support them.
4. **Preventing External Processes from Holding Open Unlinked Files:** Standard POSIX unlink semantics apply when deleting an actively written log file (disk space is reclaimed once the writer closes its descriptor).

---

## 4. Related Living Documents

- [Architecture Overview](overview.md) — product identity, core principles, and repo layout
- [Backend Modules & HTTP/WS API](backend-and-api.md) — route contracts and module inventory
- [Security Model](security-model.md) — VPN trust boundary, confinement, CSRF, and auth
