#!/usr/bin/env bash
# _repl.sh — sessão interactiva partilhada por ai/hack (unificação de
# entrypoints, 2026-09-30). Cada linha digitada corre por INTEIRO o mesmo
# caminho do modo one-shot (routing/broker/policy/tools/execução/verificação
# via agent.cli) — isto NÃO é um segundo agente, é só um loop de leitura que
# despacha uma linha de cada vez pelo backend real.
luna_repl() {
  local banner="$1" prompt="$2"
  shift 2
  echo "LUNA — ${banner}"
  echo "(Ctrl-D ou 'sair' para terminar)"
  echo
  local line rc=0
  while IFS= read -e -r -p "${prompt}> " line; do
    [[ -z "${line//[[:space:]]/}" ]] && continue
    case "$line" in
      sair|exit|quit|:q) break ;;
    esac
    rc=0
    python3 -m agent.cli "$@" "$line" || rc=$?
  done
  echo
  return "$rc"
}
