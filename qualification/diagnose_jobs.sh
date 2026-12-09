#!/usr/bin/env bash
# Diagnóstico reprodutível dos jobs P1-C no HOST (não corre no sandbox do harness).
# Recolhe pré-requisitos e preserva os logs REAIS dos testes de jobs, que vivem em
# $TMPDIR/m512-job-*/state/logs (fora do --basetemp do pytest).
# Uso: diagnose_jobs.sh <worktree> <dir-de-saida-novo>
#
# Overrides (para testes/isolamento):
#   LUNA_DIAG_TMPDIR=<dir>          raiz onde os testes criam m512-job-*
#   LUNA_DIAG_PYTEST_BIN=<python>   interpretador do pytest (default: .venv)
#   LUNA_DIAG_COLLECTOR_PY=<python> interpretador do collector (default: .venv)
#   LUNA_DIAG_SKIP_PREFLIGHT=1      não sonda systemd/cgroup (testes)
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WT="$(realpath "${1:?worktree}")" || exit 2
OUT="$(realpath -m "${2:?dir de saida}")"
[ -e "$OUT" ] && [ -n "$(ls -A "$OUT" 2>/dev/null)" ] && { echo "saida nao vazia: $OUT" >&2; exit 2; }
mkdir -p "$OUT/basetemp" || exit 2
[ -x "$WT/.venv/bin/python" ] || { echo "sem $WT/.venv/bin/python" >&2; exit 2; }
TMPROOT="${LUNA_DIAG_TMPDIR:-${TMPDIR:-/tmp}}"
PYTEST_BIN="${LUNA_DIAG_PYTEST_BIN:-$WT/.venv/bin/python}"
COLLECTOR_PY="${LUNA_DIAG_COLLECTOR_PY:-$WT/.venv/bin/python}"
COLLECTOR="$HERE/collect_job_artifacts.py"
[ -f "$COLLECTOR" ] || { echo "collector em falta: $COLLECTOR" >&2; exit 2; }

if [ "${LUNA_DIAG_SKIP_PREFLIGHT:-0}" = 1 ]; then
  echo "preflight_skipped=1" > "$OUT/preflight.txt"
else
  {
    echo "date=$(date -Iseconds)"
    echo "head=$(git -C "$WT" rev-parse HEAD 2>&1)"
    echo "kernel=$(uname -r)"
    echo "cgroup_controllers=$(cat /sys/fs/cgroup/cgroup.controllers 2>&1)"
    echo "systemd_user=$(systemctl --user is-system-running 2>&1)"
    echo "bwrap=$(command -v bwrap) $([ -x "$(command -v bwrap)" ] && bwrap --version 2>&1)"
    echo "systemd_run=$(command -v systemd-run)"
    echo "xdg_runtime=${XDG_RUNTIME_DIR:-<unset>} exists=$([ -d "${XDG_RUNTIME_DIR:-/nonexistent}" ] && echo yes || echo no)"
    echo "dbus=${DBUS_SESSION_BUS_ADDRESS:-<unset>}"
    echo "python=$("$WT/.venv/bin/python" -V 2>&1)"
    # scope transiente descartável: prova que o user manager aceita systemd-run
    systemd-run --user --scope --quiet --collect --unit="luna-diag-$$" true 2>&1 \
      && echo "systemd_run_scope=ok" || echo "systemd_run_scope=FAIL rc=$?"
  } > "$OUT/preflight.txt" 2>&1
fi

# Snapshot ANTES do pytest: só os m512-job-* criados nesta execução contam.
find "$TMPROOT" -mindepth 1 -maxdepth 1 -type d -name 'm512-job-*' \
  -printf '%f\n' 2>/dev/null | LC_ALL=C sort > "$OUT/before.txt" || : > "$OUT/before.txt"
START="$(date +%s)"

cd "$WT" || exit 2
env -u AI_QDRANT_URL -u LUNA_REQUIRE_SERVICES -u PYTEST_ADDOPTS -u PYTEST_PLUGINS \
  "$PYTEST_BIN" -m pytest -q -rs -p no:cacheprovider --basetemp="$OUT/basetemp" \
  tests/test_p1c_job_egress_e2e.py > "$OUT/pytest.log" 2>&1
rc=$?

# A recolha nunca altera o exit do pytest (falha do collector é registada, não mascara rc).
collect_rc=0
"$COLLECTOR_PY" "$COLLECTOR" --tmp-root "$TMPROOT" --out "$OUT/jobs" \
  --before-file "$OUT/before.txt" --since "$START" > "$OUT/collect.log" 2>&1 || collect_rc=$?
cat "$OUT/collect.log" 2>/dev/null
COUNT="$(sed -n 's/^artefactos=//p' "$OUT/collect.log" 2>/dev/null | tail -1)"; COUNT="${COUNT:-0}"
if [ "$collect_rc" != 0 ]; then COUNT="unknown"; fi
{
  echo "pytest_rc=$rc"
  echo "collector_rc=$collect_rc"
  echo "artefactos=$COUNT"
  echo "resultado=$(grep -E ' in [0-9.]+s' "$OUT/pytest.log" | tail -1)"
} >> "$OUT/pytest.log"
echo "artefactos=$COUNT pytest_rc=$rc collector_rc=$collect_rc out=$OUT"
exit "$rc"
