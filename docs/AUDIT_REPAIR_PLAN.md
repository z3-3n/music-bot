# BLACK GUARD / ZEENA — Audit repair plan

Base: `main` at audit start. This work is isolated on `black-guard-audit-repair-2026-11-17`; the live SillyDev server and existing branches are not modified.

## Repair order
1. Runtime and configuration: load optional .env before importing config, keep secrets out of Git, and ignore local session artifacts.
2. Command locks: normalize Telegram slash commands with @botname suffixes and cover aliases/arguments consistently.
3. Role authorization: preserve the agreed custom hierarchy while allowing explicitly higher custom roles to take effect for Telegram administrators.
4. Settings UX: replace informational-only settings sections with actionable controls and validate pending panel input ownership/expiry.
5. Moderation and protection: fix permission restoration, warning lifecycle, robust Telegram error handling, and caption/link checks.
6. AI and engagement: validate sender/type, persistent global/group settings semantics, game expiry, poll validation, and consistent points/statistics.
7. Feature honesty/completeness: document music/voice integration as unavailable until a real voice backend exists; identify missing whispers, contests, giveaways, and web dashboard rather than presenting them as implemented.
8. Tests and release: expand unit/integration tests, run compile + unittest + CI, review the diff, and only then prepare a PR. No live deployment changes during repair.

## Verification boundary
GitHub source review and CI do not prove a live SillyDev deployment works. Live verification remains a separate final step after explicit deployment approval.
