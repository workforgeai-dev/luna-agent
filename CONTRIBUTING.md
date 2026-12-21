# Contributing

## Code of conduct

Be respectful. This is a security-sensitive local tool.

## How to contribute

1. Fork/clone the repo.
2. Run the non-live suite: `python3 -m pytest tests/ -q` (some tests need
   local models/services and are skipped by design).
3. Add tests for any behavior change.
4. Keep the core fail-closed: no capability active without policy.
5. Follow existing style (PT-PT doc comments, English code identifiers).

## Security

Do not open public issues for vulnerabilities; see SECURITY.md.
