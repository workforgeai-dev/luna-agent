# Progresso e estado (2026-11-15) — para retomar sem repetir trabalho

## Git (VERIFIED)
- Worktree /home/elromeu/ai-worktrees/luna2-master-completion-20261114, branch evolution/luna2-master-completion-20261114.
- e9ebd567c1fa73f9344ce0b6747210886b593454 (inicial) -> 2becc61b7c54dc197dbca28df08b736b7f58699e (fix) -> 97d30335905ed998078d85af2faf6ec4d0ff554a (evidencia, HEAD).
- Commit 1: agent/team.py (5f28c2cb…), tests/test_l5_write_ownership.py (92584e75…), docs §11, .claude/NOTAS.md (so a seccao de 2026-11-15, 7 linhas).
- Commit 2: evidence/final-qualification-closure-20261111/ + evidence/master-project-completion-20261114/ (92 ficheiros, sem .pyc).
- A "Diretiva estrategica LUNA" em .claude/NOTAS.md ficou FORA dos commits (modificacao nao commitada).
- Nenhuma operacao remota (sem remotos configurados).

## G5 (PARTIALLY VERIFIED) [SUPERADA em parte pela "Atualizacao" abaixo e por G5-classification.md: ja houve suite completa sem isolamento (11 failed venv / 1 failed python do sistema)]
- Ver G5-classification.md. Das 19: 9 ENVIRONMENTAL_CONFIRMED (5 so falham sob `unshare -rn`; 4 por servico/modelo ausente) e 10 INFRASTRUCTURE_FAILURE (.venv/bin/python nao visivel na sandbox do teste; passam com /usr/bin/python3).
- Sem isolamento e com /usr/bin/python3: 15 passam, 4 falham (rag_services x3: falta cache fastembed bm25; knowledge_plane x1: Qdrant parado), as mesmas 4 no HEAD limpo e9ebd567.
- Suite canonica completa NAO foi corrida sem isolamento: contem testes que carregariam modelos no Ollama (nao autorizado). Evidencia da suite: isolada, 19 failed / 8762 passed / 120 skipped (commit 97d30335 contem o log).
- Implicacao: `.claude/test-cmd` = `.venv/bin/python -m pytest -q` falha 10 testes de sandbox por causa do .venv; com python3 do sistema passam. Nao alterei test-cmd (configuracao do hook).

## Prova live final (BLOCKED)
- 2026-11-15 ~16:5x: preflight de contexto: ollama.service inativo desde 16:41:51 (parado pelo game-guard); jogo Steam AppId=2749950 ativo (reaper SteamLaunch). RAM disponivel ~42 GiB, GTT 4.7/62 GiB, Tctl ~60 C, Qdrant parado, AICO sem processos.
- Carregar qwen3.6:35b-a3b (22 GB) e reiniciar o servico durante um jogo contraria o game-guard e arrisca reset amdgpu/MES; reiniciar o servico nao esta autorizado. Run NAO tentada.
- Para retomar (apos o jogo terminar e o game-guard reiniciar o Ollama): `bash evidence/final-qualification-closure-20261111/tools/run_live_strict.sh "$(mktemp -d /tmp/luna-live-XXXXXX)" 6 evidence/final-confirmation-20261115/live-6` a partir do worktree em HEAD 97d30335 (o preflight recusa se houver AICO, outro modelo carregado, digest diferente ou <30 GB RAM).
- Runs 2, 4 e 5 (anteriores) continuam a ser evidencia da versao anterior, NAO do codigo final.


## Atualizacao 2026-11-15 ~18:10
- Jogo terminou; ollama.service reativado pelo game-guard as 17:57:29 (nenhum modelo carregado).
- NOVO bloqueio: processo AICO ativo (postgres de pytest do aico-mission-36, PID 1381275, ~1h+; nao e meu). preflight.sh recusa (rc=3, aico=1). NAO o contorno nem lhe toco. tools/wait_for_live_window.sh espera (so leitura) por jogo=0, Ollama ativo e preflight rc=0.
- G5: ver G5-classification.md (atualizacao). Dependencias disponibilizadas: modelos fastembed copiados para ~/.cache/fastembed (reversivel); Qdrant efemero removido.
- Limites de scripts: capture_live_blocker.sh tem `--since` fixo e assume card1; run_g5_plain.sh nao bloqueia rede (cabecalho corrigido); run_canonical_plain.sh aceita 3.o argumento (python).

## Atualizacao 2026-11-15 (verifier + diagnostico)
- Verifier sobre os 4 scripts: sem bloqueadores. Semgrep T3 sobre .sh: exit 3 (NOT VERIFIED); bash -n e shellcheck -S warning limpos.
- Diagnostico individual das 13 falhas em G5-classification.md (final).
- Live: preflight rc=3 (4 processos AICO, PostgreSQL de aico-mission-36, fora do ambito). Ollama ativo, sem jogo. Mantem-se BLOCKED.
