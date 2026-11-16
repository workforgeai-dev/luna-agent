#!/usr/bin/env bash
# Gate Qdrant (local, efémero): provisiona Qdrant num porto alto, corre os testes que
# dependem SÓ de Qdrant com LUNA_REQUIRE_SERVICES=1 e remove o contentor.
# Não toca no 6333, sem volumes, só 127.0.0.1. Uso: run_qdrant_gate.sh <worktree> <log>
set -uo pipefail
WT="$(realpath "${1:?worktree}")"; LOG="$(realpath -m "${2:?log}")"; PORT="${QDRANT_GATE_PORT:-26333}"
NAME="luna-qdrant-gate-$$"
if ss -ltn | grep -q ":${PORT}\b"; then echo "porto ${PORT} ocupado: gate BLOQUEADO" | tee "$LOG"; exit 3; fi
cleanup() { podman stop "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT
podman run -d --rm --pull=never --name "$NAME" -p "127.0.0.1:${PORT}:6333" docker.io/qdrant/qdrant:latest >/dev/null || { echo "podman run falhou" | tee "$LOG"; exit 3; }
READY=0
for _ in $(seq 1 40); do curl -sf -m 2 "http://127.0.0.1:${PORT}/collections" >/dev/null && { READY=1; break; }; sleep 0.5; done
[ "$READY" = 1 ] || { echo "Qdrant efemero nao ficou pronto: gate BLOQUEADO" | tee "$LOG"; exit 3; }
{
  echo "inicio: $(date -Iseconds)  HEAD: $(git -C "$WT" rev-parse HEAD)  contentor: $NAME  porto: $PORT"
  echo "colecoes antes: $(curl -s -m 3 "http://127.0.0.1:${PORT}/collections")"
  cd "$WT" && AI_QDRANT_URL="http://127.0.0.1:${PORT}" LUNA_REQUIRE_SERVICES=1 \
    .venv/bin/python -m pytest -q -rs -p no:cacheprovider \
    tests/test_document_publication_5b5.py tests/test_publication_5b5_task2_qdrant.py \
    tests/test_publication_5b5_task3.py tests/test_knowledge_plane_5b_reliability.py
  RC=$?
  echo "colecoes depois: $(curl -s -m 3 "http://127.0.0.1:${PORT}/collections")"
  echo "exit=${RC}"
} > "$LOG" 2>&1
RC=$(grep -o 'exit=[0-9]*' "$LOG" | tail -1 | cut -d= -f2)
# um skip nunca é capacidade demonstrada: com skips o gate fica BLOQUEADO (exit 4)
if [ "${RC:-1}" = 0 ] && grep -qE '[0-9]+ skipped' "$LOG"; then echo "gate BLOQUEADO: existem skips" >> "$LOG"; RC=4; fi
cleanup
sleep 1
podman ps -a --format '{{.Names}}' | grep -q "$NAME" && echo "RESIDUAL: $NAME" >> "$LOG" || echo "contentor removido: $NAME" >> "$LOG"
exit "${RC:-1}"
