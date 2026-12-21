# Security Policy

## Supported Versions

| Version | Supported |
| ------- | --------- |
| latest on main | ✅ |
| older | ❌ |

## Reporting a Vulnerability

Report privately via GitHub Security Advisories or email to the maintainer.
Do not open public issues for security reports.

## Security Model (summary)

LUNA is fail-closed by design:

- No capability is active without policy approval (ALLOW/CONFIRM/DENY).
- Missions authorize external tools (sectools EXTERNAL, research web fetch).
- The single authority for task completion is the verifier; no code may
  set COMPLETED arbitrarily.
- Every promotion (model slot, skill, evolution step) is gated by tests
  and host benchmarks (catalog rule: PRIMARY requires BENCH).
- Sandbox (bwrap) confines all background execution.
