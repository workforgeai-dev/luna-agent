# LUNA Supervisor

`bin/luna-supervisor` is the durable control loop for Claude Code work on `~/ai`.

It runs Claude Code through its native background-session mode, stores phase state under `~/.cache/luna/supervisor/`, prevents two supervised Claude sessions from using the same repository at once, watches the process tree recursively, and recovers a frozen Claude process by stopping the session and starting a recovery session against the existing working tree.

A Claude phase must write a durable completion checkpoint:

```json
{
  "phase": "M36.x",
  "status": "DONE"
}
```

at `~/.cache/luna/supervisor/<phase>.done.json`. A failed phase uses the corresponding `.failed.json` checkpoint. This avoids treating terminal/UI text as authoritative completion evidence.

Typical invocation:

```bash
cd ~/ai
bin/luna-supervisor run M36.next /tmp/luna-next-prompt.txt
```

Useful state inspection:

```bash
bin/luna-supervisor status M36.next
claude agents --json --all --cwd ~/ai
```

Recovery is automatic up to the configured restart limit. The supervisor never performs `git clean`, never stages `git add -A`, and does not remove the working tree after a stall. The existing repository state is the recovery source of truth.

Verified on 2026-09-23:

- normal supervised phase completed with a durable `LUNA_PHASE_DONE` checkpoint;
- a Claude process deliberately frozen with `SIGSTOP` was detected as `frozen process`;
- the supervisor stopped the frozen session and launched recovery session `restart_count=1` with the same phase;
- `tests/test_luna_supervisor.py`: 5 passed.
