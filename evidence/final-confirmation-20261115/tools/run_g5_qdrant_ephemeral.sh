#!/usr/bin/env bash
# G5: corre o teste de Qdrant real contra uma instância EFÉMERA (imagem local,
# sem volume, --rm, só 127.0.0.1:6333), nunca contra o luna-qdrant persistente.
# O teste cria e apaga uma coleção de nome único; o embed é monkeypatched
# (não usa o Ollama). A instância é removida no fim (trap).
# Uso: run_g5_qdrant_ephemeral.sh <worktree> <log>
set -u
WT="${1:?worktree}"; LOG="${2:?log}"
NAME="luna-g5-qdrant-tmp"
IMG="docker.io/qdrant/qdrant:latest"
cd "$WT" || exit 9
if ss -ltn | grep -q ':6333 '; then echo "REFUSE: :6333 ocupado" | tee "$LOG"; exit 7; fi
if podman ps -a --format '{{.Names}}' | grep -qx "$NAME"; then echo "REFUSE: $NAME ja existe" | tee "$LOG"; exit 8; fi
cleanup() { podman rm -f "$NAME" >/dev/null 2>&1; }
trap cleanup EXIT
{
  echo "head=$(git rev-parse HEAD)"; echo "start=$(date -u +%FT%TZ)"
  echo "image=$(podman image inspect "$IMG" --format '{{.Id}} {{.Digest}}' 2>&1)"
  podman run -d --rm --pull=never --name "$NAME" -p 127.0.0.1:6333:6333 "$IMG" >/dev/null || { echo "REFUSE: nao arrancou"; exit 6; }
  for _ in $(seq 1 30); do curl -fsS -m 2 http://127.0.0.1:6333/readyz >/dev/null 2>&1 && break; sleep 1; done
  echo "colecoes_antes=$(curl -fsS -m 3 http://127.0.0.1:6333/collections | head -c 200)"
  .venv/bin/python -m pytest -q -p no:cacheprovider --tb=short \
    "tests/test_knowledge_plane_5b_reliability.py::test_legacy_ingest_verifies_real_qdrant_count_and_ids"
  echo "pytest_exit=$?"
  echo "colecoes_depois=$(curl -fsS -m 3 http://127.0.0.1:6333/collections | head -c 200)"
} > "$LOG" 2>&1
cleanup
{ echo "container_removido=$(podman ps -a --format '{{.Names}}' | grep -cx "$NAME")"; echo "end=$(date -u +%FT%TZ)"; } >> "$LOG"
