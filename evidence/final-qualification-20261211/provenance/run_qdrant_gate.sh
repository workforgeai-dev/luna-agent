#!/usr/bin/env bash
# Gate Qdrant (local, efémero): provisiona um Qdrant novo num porto alto, corre os testes que
# dependem SÓ de Qdrant com LUNA_REQUIRE_SERVICES=1 e remove o contentor, confirmando o cleanup.
# Sem volumes, só 127.0.0.1, nunca 6333/6334, sem pull (--pull=never), telemetria desligada.
# Uso: run_qdrant_gate.sh <worktree> <log>   (também escreve <log>.result)
#
# Exit: 0 qualificado | 1 pytest falhou | 2 configuração inválida | 3 bloqueado (porto ocupado,
#       podman/imagem/serviço indisponível, não pronto, instância não vazia, árvore suja sem
#       proveniência) | 4 skips ou contagem != coletados | 5 serviço morreu/inconsistente durante
#       a corrida | 6 cleanup não confirmado | 7 correu bem mas NÃO qualificante (QDRANT_GATE_ALLOW_DIRTY)
set -uo pipefail

SELF="$(realpath "${BASH_SOURCE[0]}")"
[ $# -eq 2 ] || { echo "uso: $0 <worktree> <log>" >&2; exit 2; }
WT="$(realpath "$1")" || exit 2
LOG="$(realpath -m "$2")"
PORT="${QDRANT_GATE_PORT:-26333}"
[[ "$PORT" =~ ^[0-9]+$ ]] && PORT=$((10#$PORT))
IMAGE="${QDRANT_GATE_IMAGE:-docker.io/qdrant/qdrant:latest}"
NAME="luna-qdrant-gate-$$-$(date +%s)"
# Storage isolado (opcional): usa um store proprio (ex.: vfs) sem tocar na
# configuracao global do Podman. Sem estas variaveis o comportamento e o de antes.
STORAGE_DRIVER="${LUNA_QDRANT_GATE_STORAGE_DRIVER:-}"
PODMAN_ROOT="${LUNA_QDRANT_GATE_PODMAN_ROOT:-}"
PODMAN_CFG=()
if [ -n "$STORAGE_DRIVER" ] && [ -z "$PODMAN_ROOT" ]; then
  echo "storage driver exige LUNA_QDRANT_GATE_PODMAN_ROOT (nao alterar o store global)" >&2
  exit 2
fi
if [ -n "$STORAGE_DRIVER" ]; then
  [[ "$STORAGE_DRIVER" =~ ^[a-z0-9-]+$ ]] \
    || { echo "storage driver invalido: $STORAGE_DRIVER" >&2; exit 2; }
  PODMAN_CFG+=(--storage-driver "$STORAGE_DRIVER")
fi
if [ -n "$PODMAN_ROOT" ]; then
  PODMAN_ROOT="$(realpath -m "$PODMAN_ROOT")"
  PODMAN_CFG+=(--root "$PODMAN_ROOT" --runroot "${PODMAN_ROOT}-run")
fi
PODMAN=(podman "${PODMAN_CFG[@]}")
# Âmbito: só os testes que exigem Qdrant real (o resto do ficheiro 5b corre na suite canónica).
TESTS=(tests/test_document_publication_5b5.py tests/test_publication_5b5_task2_qdrant.py
       tests/test_publication_5b5_task3.py
       tests/test_knowledge_plane_5b_reliability.py::test_legacy_ingest_verifies_real_qdrant_count_and_ids)
STARTED=0; CLEAN_FAIL=0; PYOUT=""; PASSED="?"; COLLECTED="?"; STATUS="BLOQUEADO"

mkdir -p "$(dirname "$LOG")" && : > "$LOG" || { echo "log inacessivel: $LOG" >&2; exit 2; }
say() { printf '%s\n' "$*" >> "$LOG"; }
block() { local code="$1"; shift; say "$*"; exit "$code"; }

port_busy() {   # 0 ocupado, 1 livre, 2 erro a sondar
  local out; out="$(ss -H -ltn "sport = :${PORT}" 2>&1)" || return 2
  [ -n "$out" ]
}
alive() { [ "$("${PODMAN[@]}" inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" = "true" ]; }

cleanup() {     # idempotente; CLEAN_FAIL=1 se o contentor ou o porto não ficaram libertados
  [ "$STARTED" = 1 ] || return 0
  local rc
  "${PODMAN[@]}" rm -f "$NAME" >/dev/null 2>&1
  for _ in $(seq 1 20); do
    "${PODMAN[@]}" container exists "$NAME" 2>/dev/null; rc=$?
    [ "$rc" = 1 ] && break
    sleep 0.5; "${PODMAN[@]}" rm -f "$NAME" >/dev/null 2>&1
  done
  [ "${rc:-0}" = 1 ] || { CLEAN_FAIL=1; return 1; }
  for _ in $(seq 1 20); do port_busy; rc=$?; [ "$rc" = 1 ] && break; sleep 0.5; done
  [ "${rc:-0}" = 1 ] || { CLEAN_FAIL=1; return 1; }
  STARTED=0
}

on_exit() {
  local rc=$?
  cleanup
  if [ "$CLEAN_FAIL" = 1 ]; then
    say "RESIDUAL: contentor $NAME ou porto $PORT nao libertados (cleanup NAO confirmado)"
    { [ "$rc" = 0 ] || [ "$rc" = 7 ]; } && rc=6
    STATUS="CLEANUP_FALHOU"
  elif [ -n "${NAME:-}" ] && [ "${STARTED_ONCE:-0}" = 1 ]; then
    say "contentor removido: $NAME; porto $PORT livre"
  fi
  [ "$rc" = 0 ] && STATUS="QUALIFICADO"
  [ "$rc" = 7 ] && STATUS="NAO_QUALIFICANTE"
  say "duracao_s=$SECONDS"
  say "exit=$rc"
  { echo "status=$STATUS"; echo "exit=$rc"; echo "head=${HEAD:-?}"; echo "script_sha256=${SCRIPT_SHA:-?}"
    echo "collected=$COLLECTED"; echo "passed=$PASSED"; echo "container=$NAME"; echo "image_id=${IMGID:-?}"; echo "port=$PORT"
    echo "storage_driver=${STORAGE_DRIVER:-default}"; echo "podman_root=${PODMAN_ROOT:-default}"
    echo "duration_s=$SECONDS"; } > "${LOG}.result" 2>/dev/null
  [ -n "$PYOUT" ] && rm -f "$PYOUT"
  exit "$rc"
}
trap on_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# --- configuração -------------------------------------------------------------------------
[[ "$PORT" =~ ^[0-9]+$ ]] && [ "$PORT" -ge 1024 ] && [ "$PORT" -le 65535 ] \
  || block 2 "QDRANT_GATE_PORT invalido: $PORT"
{ [ "$PORT" = 6333 ] || [ "$PORT" = 6334 ]; } && block 2 "porto $PORT e o do Qdrant persistente: recusado"
for b in podman ss curl sha256sum git flock; do
  command -v "$b" >/dev/null 2>&1 || block 3 "dependencia em falta: $b"
done
[ -x "$WT/.venv/bin/python" ] || block 3 "sem $WT/.venv/bin/python"
LOCKDIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
[ -d "$LOCKDIR" ] && [ -w "$LOCKDIR" ] || block 3 "diretorio de lock indisponivel: $LOCKDIR"
exec 9>"$LOCKDIR/luna-qdrant-gate-${PORT}.lock"
flock -n 9 || block 3 "outra execucao do gate usa o porto $PORT"

# --- proveniência -------------------------------------------------------------------------
HEAD="$(git -C "$WT" rev-parse HEAD 2>/dev/null)" || block 3 "$WT nao e um repositorio git"
SCRIPT_SHA="$(sha256sum "$SELF" | cut -d' ' -f1)"
# inclui ficheiros NOVOS (um conftest/plugin nao rastreado executaria sem sujar a arvore)
DIRTY="$(git -C "$WT" status --porcelain --untracked-files=normal -- . ':!.claude/NOTAS.md' ':!evidence' || true)"
{
  echo "gate_qdrant inicio=$(date -Iseconds) run=$NAME"
  echo "HEAD=$HEAD branch=$(git -C "$WT" branch --show-current)"
  echo "script=$SELF sha256=$SCRIPT_SHA"
  for f in tests/_env.py tests/conftest.py "${TESTS[@]%%::*}"; do echo "sha256 $f=$(sha256sum "$WT/$f" | cut -d' ' -f1)"; done
  echo "python=$("$WT/.venv/bin/python" -V 2>&1) pytest=$("$WT/.venv/bin/python" -m pytest --version 2>&1 | head -1)"
  echo "podman=$("${PODMAN[@]}" --version 2>&1) imagem=$IMAGE storage_driver=${STORAGE_DRIVER:-default} root=${PODMAN_ROOT:-default}"
  echo "wt=$WT porto=$PORT AI_QDRANT_URL=http://127.0.0.1:${PORT} LUNA_REQUIRE_SERVICES=1"
} >> "$LOG"
if [ -n "$DIRTY" ]; then
  say "ARVORE SUJA (alem de .claude/NOTAS.md): proveniencia nao demonstravel"; say "$DIRTY"
  if [ "${QDRANT_GATE_ALLOW_DIRTY:-0}" = 1 ]; then say "QDRANT_GATE_ALLOW_DIRTY=1: resultado NAO QUALIFICANTE"
  else block 3 "gate BLOQUEADO: faca commit antes de qualificar"; fi
fi

# --- porto, imagem, contentor -------------------------------------------------------------
port_busy; case $? in
  0) block 3 "porto ${PORT} ocupado: gate BLOQUEADO" ;;
  2) block 3 "nao foi possivel sondar o porto ${PORT}: gate BLOQUEADO" ;;
esac
if IMGID="$("${PODMAN[@]}" image inspect --format '{{.Id}}' "$IMAGE" 2>&1)"; then
  IMGID="$(printf '%s\n' "$IMGID" | tail -1)"
else
  say "podman image inspect: $IMGID"
  IMGID="?"
  block 3 "storage do podman indisponivel ou imagem $IMAGE ausente (--pull=never): gate BLOQUEADO"
fi
[ -n "$IMGID" ] || block 3 "podman image inspect nao devolveu id (--pull=never): gate BLOQUEADO"
say "imagem_id=$IMGID"
STARTED=1; STARTED_ONCE=1
"${PODMAN[@]}" run -d --rm --pull=never --name "$NAME" -p "127.0.0.1:${PORT}:6333" \
  --cap-drop=ALL --security-opt no-new-privileges --memory=2g --pids-limit=512 --tmpfs /qdrant/storage \
  -e QDRANT__TELEMETRY_DISABLED=true "$IMGID" >/dev/null 2>>"$LOG" \
  || block 3 "podman run falhou: gate BLOQUEADO"
[ "$("${PODMAN[@]}" port "$NAME" 6333/tcp 2>/dev/null)" = "127.0.0.1:${PORT}" ] \
  || block 3 "porto publicado nao e 127.0.0.1:${PORT}: gate BLOQUEADO"
URL="http://127.0.0.1:${PORT}"
READY=0
for _ in $(seq 1 60); do
  alive || block 3 "contentor terminou antes de ficar pronto: gate BLOQUEADO"
  if curl -sf -m 2 "$URL/readyz" >/dev/null 2>&1 && C0="$(curl -sf -m 3 "$URL/collections")"; then READY=1; break; fi
  sleep 0.5
done
[ "$READY" = 1 ] || block 3 "Qdrant efemero nao ficou pronto: gate BLOQUEADO"
[[ "$C0" =~ \"collections\"[[:space:]]*:[[:space:]]*\[\] ]] \
  || block 3 "instancia nao esta vazia (nao e efemera?): $C0"
say "colecoes antes: $C0"

# --- testes -------------------------------------------------------------------------------
cd "$WT" || block 3 "cd $WT falhou"
GATE_ENV=(AI_QDRANT_URL="$URL" LUNA_REQUIRE_SERVICES=1 LUNA_QDRANT_GATE_CONTAINER="$NAME" LUNA_QDRANT_GATE_URL="$URL")
CLEAN_ENV=(-u PYTEST_ADDOPTS -u PYTEST_PLUGINS -u PYTEST_DISABLE_PLUGIN_AUTOLOAD -u PYTHONSTARTUP -u PYTHONPATH -u PYTEST_CURRENT_TEST)
COLL_OUT="$(env "${CLEAN_ENV[@]}" "${GATE_ENV[@]}" .venv/bin/python -m pytest --collect-only -q -p no:cacheprovider "${TESTS[@]}" 2>&1)"
COLL_RC=$?
COLLECTED="$(grep -c '::' <<<"$COLL_OUT")"
say "coletados=$COLLECTED (rc=$COLL_RC)"
{ [ "$COLL_RC" = 0 ] && [ "$COLLECTED" -gt 0 ]; } || { say "$COLL_OUT"; block 4 "coleta falhou ou vazia: gate BLOQUEADO"; }
PYOUT="$(mktemp)"
env "${CLEAN_ENV[@]}" "${GATE_ENV[@]}" .venv/bin/python -m pytest -q -rs -p no:cacheprovider "${TESTS[@]}" > "$PYOUT" 2>&1
PRC=$?
cat "$PYOUT" >> "$LOG"
say "pytest_rc=$PRC"
[ "$PRC" = 0 ] || { STATUS=FALHOU; exit 1; }

SUMMARY="$(grep -E ' in [0-9.]+s' "$PYOUT" | tail -1)"
PASSED="$(sed -nE 's/^([0-9]+) passed.*/\1/p' <<<"$SUMMARY")"; PASSED="${PASSED:-0}"
say "resumo: $SUMMARY"
if [[ "$SUMMARY" =~ (skipped|failed|error|xfailed|xpassed|deselected|rerun) ]] || grep -q '^SKIPPED' "$PYOUT"; then
  STATUS=SKIPS; block 4 "gate BLOQUEADO: existem skips/erros/deselecionados"
fi
[ "$PASSED" = "$COLLECTED" ] || { STATUS=CONTAGEM; block 4 "gate BLOQUEADO: passed=$PASSED != coletados=$COLLECTED"; }

# serviço ainda vivo e coerente depois da corrida
alive && C1="$(curl -sf -m 3 "$URL/collections")" || block 5 "Qdrant efemero indisponivel apos a corrida: gate BLOQUEADO"
say "colecoes depois: $C1"
[[ "$C1" =~ \"collections\"[[:space:]]*:[[:space:]]*\[\] ]] || say "AVISO: colecoes residuais no efemero (removidas com o contentor)"
[ -n "$DIRTY" ] && exit 7
exit 0
