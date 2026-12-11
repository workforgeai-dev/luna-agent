#!/usr/bin/env bash
# Gate de qualificação do LUNA 2.0 (infraestrutura de testes). Etapas, sempre ambas:
#   1. suite canónica (unitários e regressão), SEM Qdrant e SEM LUNA_REQUIRE_SERVICES;
#   2. gate Qdrant efémero (qualification/run_qdrant_gate.sh) com LUNA_REQUIRE_SERVICES=1.
# Depois verifica proveniência, ausência de resíduos e gera/verifica o manifest SHA-256.
# Uso: run_qualification.sh <worktree> <diretorio-de-evidencia-novo-ou-vazio>
#
# Exit: 0 QUALIFICADO | 1 suite canónica falhou | 2 configuração inválida | 3 bloqueado (árvore
#       suja, dependência) | 4 gate Qdrant não qualificou | 5 resíduo/deriva depois da corrida
#       | 6 manifest inválido | 7 correu bem mas NÃO qualificante (QDRANT_GATE_ALLOW_DIRTY=1)
# Só "QUALIFICATION: PASS" com exit 0 qualifica. Nenhum skip do âmbito Qdrant é aceitável.
set -uo pipefail

SELF="$(realpath "${BASH_SOURCE[0]}")"; HERE="$(dirname "$SELF")"
GATE="$HERE/run_qdrant_gate.sh"
WT="$(realpath "${1:?worktree}")" || exit 2
OUT="$(realpath -m "${2:?diretorio de evidencia}")"
[ -x "$WT/.venv/bin/python" ] || { echo "sem $WT/.venv/bin/python" >&2; exit 2; }
[[ "${QDRANT_GATE_PORT:-26333}" =~ ^[0-9]+$ ]] && QDRANT_GATE_PORT=$((10#${QDRANT_GATE_PORT:-26333}))
[ -f "$GATE" ] || { echo "gate Qdrant em falta: $GATE" >&2; exit 2; }
# O podman de verificação de resíduos tem de usar o MESMO store do gate; sem
# root isolado um --storage-driver tocaria no store global (recusado).
STORAGE_DRIVER="${LUNA_QDRANT_GATE_STORAGE_DRIVER:-}"
PODMAN_ROOT="${LUNA_QDRANT_GATE_PODMAN_ROOT:-}"
PODMAN=(podman)
if [ -n "$STORAGE_DRIVER" ] && [ -z "$PODMAN_ROOT" ]; then
  echo "storage driver exige LUNA_QDRANT_GATE_PODMAN_ROOT" >&2; exit 2
fi
if [ -n "$STORAGE_DRIVER" ]; then
  [[ "$STORAGE_DRIVER" =~ ^[a-z0-9-]+$ ]] || { echo "storage driver invalido" >&2; exit 2; }
  PODMAN+=(--storage-driver "$STORAGE_DRIVER")
fi
if [ -n "$PODMAN_ROOT" ]; then
  PODMAN_ROOT="$(realpath -m "$PODMAN_ROOT")"
  PODMAN+=(--root "$PODMAN_ROOT" --runroot "${PODMAN_ROOT}-run")
fi
if [ -e "$OUT" ] && [ -n "$(ls -A "$OUT" 2>/dev/null)" ]; then echo "evidencia ja existe e nao esta vazia: $OUT" >&2; exit 2; fi
mkdir -p "$OUT/provenance" || exit 2
SUM="$OUT/QUALIFICATION.txt"
say() { printf '%s\n' "$*" | tee -a "$SUM"; }
: > "$SUM"

HEAD="$(git -C "$WT" rev-parse HEAD)" || { say "nao e um repositorio git"; exit 3; }
DIRTY="$(git -C "$WT" status --porcelain --untracked-files=normal -- . ':!.claude/NOTAS.md' ':!evidence' || true)"
NONQ=0
say "qualificacao inicio=$(date -Iseconds) HEAD=$HEAD branch=$(git -C "$WT" branch --show-current)"
say "wt=$WT evidencia=$OUT"
say "podman_storage=${STORAGE_DRIVER:-default} root=${PODMAN_ROOT:-default}"
say "python=$("$WT/.venv/bin/python" -V 2>&1) pytest=$("$WT/.venv/bin/python" -m pytest --version 2>&1 | head -1)"
if [ -n "$DIRTY" ]; then
  say "ARVORE SUJA: $DIRTY"
  if [ "${QDRANT_GATE_ALLOW_DIRTY:-0}" = 1 ]; then NONQ=1; say "ALLOW_DIRTY: resultado NAO QUALIFICANTE"
  else say "QUALIFICATION: BLOCKED (faca commit antes de qualificar)"; exit 3; fi
fi
git -C "$WT" ls-files -s > "$OUT/provenance/git-index.txt"
git -C "$WT" rev-parse 'HEAD^{tree}' > "$OUT/provenance/head-tree.txt"
cp "$SELF" "$OUT/provenance/run_qualification.sh"; cp "$GATE" "$OUT/provenance/run_qdrant_gate.sh"
( cd "$WT" && sha256sum tests/_env.py tests/conftest.py tests/test_document_publication_5b5.py \
    tests/test_publication_5b5_task2_qdrant.py tests/test_publication_5b5_task3.py \
    tests/test_knowledge_plane_5b_reliability.py ) > "$OUT/provenance/tests.sha256"

RC=0
# --- etapa 1: suite canónica ---------------------------------------------------------------
say "ETAPA 1 suite canonica: .venv/bin/python -m pytest -q -rs -p no:cacheprovider (sem AI_QDRANT_URL/LUNA_REQUIRE_SERVICES)"
T0=$SECONDS
( cd "$WT" && env -u AI_QDRANT_URL -u LUNA_REQUIRE_SERVICES -u PYTEST_ADDOPTS -u PYTEST_PLUGINS -u PYTEST_DISABLE_PLUGIN_AUTOLOAD .venv/bin/python -m pytest -q -rs -p no:cacheprovider ) > "$OUT/stage1-suite.log" 2>&1
S1=$?
say "etapa1 exit=$S1 duracao_s=$((SECONDS-T0)) resumo: $(grep -E ' in [0-9.]+s' "$OUT/stage1-suite.log" | tail -1)"
[ "$S1" = 0 ] || RC=1

# --- etapa 2: gate Qdrant efémero ------------------------------------------------------------
say "ETAPA 2 gate Qdrant efemero: $GATE (LUNA_REQUIRE_SERVICES=1, AI_QDRANT_URL efemero)"
T0=$SECONDS
bash "$GATE" "$WT" "$OUT/stage2-qdrant-gate.log"
S2=$?
say "etapa2 exit=$S2 duracao_s=$((SECONDS-T0)) resultado: $(tr '\n' ' ' < "$OUT/stage2-qdrant-gate.log.result" 2>/dev/null)"
[ "$S2" = 0 ] || { [ "$S2" = 7 ] && NONQ=1 || { [ "$RC" = 0 ] && RC=4; }; }

# --- verificações posteriores ----------------------------------------------------------------
POST=0
R="$OUT/stage2-qdrant-gate.log.result"
GSHA="$(sha256sum "$GATE" | cut -d' ' -f1)"
{ [ -f "$R" ] && grep -qx "head=$HEAD" "$R" && grep -qx "script_sha256=$GSHA" "$R"; } \
  || { say "FALHA: proveniencia do gate Qdrant nao demonstrada (head/script_sha256)"; POST=1; }
[ "$(git -C "$WT" rev-parse HEAD)" = "$HEAD" ] || { say "FALHA: HEAD mudou durante a corrida"; POST=1; }
D2="$(git -C "$WT" status --porcelain --untracked-files=normal -- . ':!.claude/NOTAS.md' ':!evidence' || true)"
[ "$D2" = "$DIRTY" ] || { say "FALHA: ficheiros rastreados mudaram durante a corrida: $D2"; POST=1; }
LEFT="$("${PODMAN[@]}" ps -a --format '{{.Names}}' 2>/dev/null | grep '^luna-qdrant-gate-' || true)"
[ -z "$LEFT" ] || { say "FALHA: contentores residuais: $LEFT"; POST=1; }
PORTF="$(ss -H -ltn "sport = :${QDRANT_GATE_PORT:-26333}" 2>&1)" || { say "FALHA: nao foi possivel sondar o porto"; POST=1; }
[ -z "$PORTF" ] || { say "FALHA: porto ${QDRANT_GATE_PORT:-26333} ainda ocupado"; POST=1; }
[ "$POST" = 0 ] || { [ "$RC" = 0 ] && RC=5; }

# --- estado final e manifest -----------------------------------------------------------------
if [ "$RC" != 0 ]; then FINAL="FAIL"
elif [ "$NONQ" = 1 ]; then FINAL="NON-QUALIFYING"; RC=7
else FINAL="PASS"; fi
say "duracao_total_s=$SECONDS"
say "QUALIFICATION: $FINAL (exit=$RC; so vale com exit 0 e manifest verificavel)"
( cd "$OUT" && find . -type f ! -name MANIFEST.sha256 | LC_ALL=C sort | xargs sha256sum > MANIFEST.sha256 )
if ! ( cd "$OUT" && sha256sum --quiet -c MANIFEST.sha256 ); then
  echo "FALHA: manifest nao verifica" >&2; [ "$RC" = 0 ] && RC=6
fi
exit "$RC"
