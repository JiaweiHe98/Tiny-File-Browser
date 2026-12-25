# Agent Guidelines

## Git Commit Identity (Mandatory)

Never create commits using a container or system default Git identity such as `Antigravity <noreply@github.com>` or any generic `noreply@github.com` address. On GitHub, `noreply@github.com` resolves to GitHub's `web-flow` account, making it difficult to track owner-authorized commits.

Before running `git commit` in a fresh environment or session:

1. Sync Git identity from the connected GitHub CLI account if available:
   ```bash
   gh auth status
   ```
2. Check the effective Git identity:
   ```bash
   git config user.name
   git config user.email
   ```
3. Confirm that `user.email` is **not** `noreply@github.com` and `user.name` is **not** `Antigravity`. Commits authorized by the repository owner should use:
   - `user.name`: `Jiawei He`
   - `user.email`: `45532786+JiaweiHe98@users.noreply.github.com`

   If `git config` still falls back to `/etc/gitconfig`, explicitly set `git config user.name` and `git config user.email` before committing.
4. After committing, verify the latest commit identity before pushing:
   ```bash
   git log -1 --format="%an <%ae> | %cn <%ce>"
   ```

## Branch & PR Workflow

- Push changes to the `dev` branch (or a feature branch) and open a Pull Request into `main` rather than pushing directly to `main`, unless the user explicitly asks otherwise.
