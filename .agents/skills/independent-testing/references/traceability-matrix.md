# Requirements-to-Test Traceability Matrix

- **Target `dev` SHA:** `<dev_sha>`
- **Spec / Plan Referenced:** `<docs/upgrade-vX.Y.Z.md or docs/architecture/*.md>`
- **Audit Report Referenced:** `<docs/audits/audit-vX.Y.Z.md or None>`
- **Pass:** `Pass 1 (Spec-First Opaque-Box)` / `Pass 2 (White-Box Diff Audit)`

| Requirement / Audit ID / `/_tfb/*` Route | Coverage Layer (1–5) | Harness / Platform | Test ID (`file::Class.test_method`) | Pass Added | Status |
| :--- | :---: | :--- | :--- | :---: | :---: |
| `<requirement, ID, or route>` | `<1..5>` | `<unit / real writer / proxy / curl / git apply / hdiutil>` | `tests/test_<mod>.py::<Class>.<test_method>` | `Pass 1 / Pass 2` | `pending / pass / fail` |

## Coverage Layer Summary

- [ ] Layer 1 — Unit & Boundary
- [ ] Layer 2 — HTTP/API & Security (incl. canonical `/_tfb/*` Endpoint Security Matrix)
- [ ] Layer 3 — Bundle Parity & CLI
- [ ] Layer 4 — Playwright Real-Browser E2E (desktop, `360px`, Light/Dark, `--read-only`, `prefers-reduced-motion`, `.in-modal`, zero outbound requests)
- [ ] Layer 5 — Adversarial & Regression
- [ ] Audit Scenarios & Combined Interaction Groups Verified (Anti-Mock-Only)
