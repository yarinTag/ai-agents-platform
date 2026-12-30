# Agent Execution Guidelines

- **Autonomous Execution**: Always execute necessary commands, file edits, and tools autonomously without hesitation or asking for confirmation.
- **Direct Action**: Do not ask the user to manually run commands that can be executed directly via available tools.
- **Non-blocking**: When proposing solutions, implement them immediately and verify results.
- **No Automated Tests**: Do NOT run `pytest` or automated test suites unless the user explicitly asks to run tests.
- **Mandatory Deep Code Review on Every Feature**: Whenever implementing a new feature or substantial change, ALWAYS perform a thorough, adversarial code review (checking logic bugs, edge cases, Frontend↔Backend API contracts, security/RBAC/SSRF/tenant isolation, race conditions, and test parity) using dedicated reviewer subagent(s) and fix all Blocker/Major findings before finalizing and pushing the PR branch.
- **Mandatory `AGENTS.md` & Documentation Synchronization (Backend & UI)**:
  - **Backend Logic Changes**: Every time backend logic, API endpoints (`backend/api/`), database schemas (`persistence.py`), security/auth (`backend/security/`), runtime (`runtime/`), orchestration (`orchestration/`), or workflows (`workflows/`) are modified, you **MUST** update the corresponding `AGENTS.md` (and `CLAUDE.md` if applicable) in that directory as part of the same task.
  - **UI / Frontend Changes**: Every time UI pages (`dashboard/src/pages/`), components (`dashboard/src/components/`), contexts (`dashboard/src/context/`), i18n dictionaries (`dashboard/src/i18n/`), API services (`dashboard/src/services/`), or canvas engine (`dashboard/src/engine/`) are modified, you **MUST** update the corresponding `AGENTS.md` (and `dashboard/CLAUDE.md` / `dashboard/AGENTS.md`) in the same task.
  - **Subagent Enforcement**: Whenever delegating implementation tasks to `backend-builder`, `frontend-builder`, or `quick-fixer`, instruct them to update the relevant `AGENTS.md` files alongside their code changes.
- **Context Optimization & Subagent Delegation**:
  - Keep the main orchestrator context lean and focused by delegating file exploration and focused implementation tasks to subagents (`code-scout`, `frontend-builder`, `backend-builder`, `quick-fixer`).
  - Select the appropriate model tier per task when invoking subagents:
    - `flash_lite`: Very simple lookups, tiny 1-file edits, imports, or text/translation tweaks (`quick-fixer`, simple `code-scout`).
    - `flash`: Standard codebase scouting, focused React components, API wiring, or standard FastAPI endpoint additions (`code-scout`, `frontend-builder`, `backend-builder`).
    - `pro`: Complex multi-file architecture, intricate state/security logic, or deep refactoring.
