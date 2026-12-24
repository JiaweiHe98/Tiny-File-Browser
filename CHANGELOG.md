# Changelog

All notable changes to **Tiny File Browser** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-12-24

### Added
- Baseline versioned release of the single-file, zero-dependency Python standard library web file manager (`file_browser.py`).
- Semantic Versioning tracking via `VERSION`, `__version__`, `--version` / `-V` CLI flag, and `CHANGELOG.md`.
- Core capabilities:
  - Directory browsing with breadcrumb navigation and back button.
  - File downloads and streaming multipart uploads (files and nested folders via drag-and-drop or file picker) with progress bar and transfer speed.
  - Rename and recursive delete for files and folders confined to `--root`.
  - Live tab refresh via built-in RFC 6455 WebSocket endpoint (`/__ws`).
  - Responsive light/dark UI with resizable table columns.
  - Standard-library `unittest` test suite (`test_file_browser.py`).
- Initial architecture design document (`docs/design.md`) and v2.0.0 roadmap (`docs/improvement-plan.md`).
