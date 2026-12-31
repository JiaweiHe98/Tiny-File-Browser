# Tiny File Browser v2.3.2 — Cross-Storage & Heterogeneous Mount Ergonomics

> **Current Step:** `Release-A` (synced, ready for `Release-B`/`Release-C`) | **Progress:** `Prep-A ✓` · `Wave 1a ✓` · `Wave 1b ✓` · `Release-A ✓` · `Release-B ▶` · `Release-C ○`  
> **Baseline:** `v2.3.1` (`4513f84`) | **Delivery:** Single-pass (`1 Dev` → `1 Test` → `Release`)  
> **Canonical Contract:** [architecture/file-semantics.md](architecture/file-semantics.md)

---

## 1. Scope (3 Focused Items)

`v2.3.2` completes the practical usability pass by adding clear escape hatches for cross-filesystem and heterogeneous mount operations (external USB drives, FAT32/exFAT, NFS/SMB, FUSE, Docker bind mounts):

1. **Cross-FS `xattr` / Resource-Fork Escape Hatch (`409 secondary_data_unsupported`):**
   - Keep default detection so users are warned when destination storage cannot store user xattrs or macOS resource forks, and add a user-confirmed **"Continue without extended attributes"** option (`ignore_secondary_data: true`) on Copy and Move.
2. **Cross-FS Hard-Link Move Escape Hatch (`409 hard_link_cross_volume_unsupported`):**
   - When moving a directory containing intra-tree hard links onto a volume without hard-link support (e.g., FAT32/exFAT), offer a clear user-confirmed option to materialize independent copies instead of hard-failing.
3. **Non-Atomic Mount Fallback (`409 no_clobber_unsupported`):**
   - On FUSE/SMB/NFS mounts lacking both `RENAME_NOREPLACE` and hard-link support, provide a safe, documented fallback (existence check + lock + `os.replace`) rather than permanently blocking Upload, Rename, and Copy.

---

## 2. Roadmap Handoff

Once `v2.3.2` ships, the file-integrity usability series is complete. Feature development resumes in `v2.4.0` (e.g., resumable transfers).
