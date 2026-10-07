# Closeout operacional M36/M37 — checkpoint durável (2026-10-05)

Ficheiro de retoma. Se a sessão cair, ler isto ANTES de qualquer rerun.
Evidência bruta em `evidence/`. Nada aqui é push; commits só no fim, por ficheiro.

## Fase 0 — estado inicial (confirmado)

- repo `~/ai`, branch `evolution/agentic-master-2026-09-28`, HEAD `24b1f03`, sem push.
- working tree: 0 modificados rastreados; 29 entradas `??` (docs/, experiments/, patches/,
  remote_workers/, ok.txt, .claude/test-cmd, 10 `tests/luna-l44-*` visíveis; 18 no disco).
- supervisor: `~/.cache/luna/supervisor/supervisor.lock` LIVRE; última fase FINAL-CLOSEOUT DONE
  (2026-09-24); nenhuma sessão Claude activa em `~/ai`.
- serviços: Ollama 127.0.0.1:11434 UP (0 modelos residentes); `luna-qdrant` (podman) Exited 43h;
  túnel UM790 fechado (nenhuma porta 1xxxx/6333 em escuta). `ai doctor` = OPERACIONAL COM AVISOS
  (`evidence/g02-doctor-initial.txt`).
- definição de "fechado": `docs/LUNA-FINAL-CLOSEOUT.md` §1/§5/§10 (Qdrant e UM790 opcionais,
  degradação controlada; smokes sempre em scratch, nunca em `~/ai`).

## Fase 1 — scope dos gates

| # | Gate | Classificação | Fonte do critério |
|---|---|---|---|
| 1 | suite | NEEDS VALIDATION (re-medir independente em HEAD) | CLOSEOUT §6 |
| 2 | doctor | REQUIRED | CLOSEOUT §6 |
| 3 | `ai` | NEEDS VALIDATION | CLOSEOUT §6 smoke |
| 4 | `hack` | NEEDS VALIDATION | CLOSEOUT §6 smoke |
| 5 | routing real | NEEDS VALIDATION | CLOSEOUT §4 (rota/exec nos smokes) |
| 6 | ferramentas reais | NEEDS VALIDATION | E2E agêntico real em scratch |
| 7 | security/cy4k | NEEDS VALIDATION (rota cy4k); sandbox ALREADY VALIDATED f0b39bf | CLOSEOUT §6, NOTAS 2026-10-04 |
| 8 | RAG | OUT OF SCOPE (opcional §1/§10) — provar só degradação controlada | CLOSEOUT §1 |
| 9 | memory/documents | OUT OF SCOPE (idem) — provar degradação controlada | CLOSEOUT §1 |
| 10 | UM790 | OUT OF SCOPE (opcional + política protegida) — inspecção local só | CLOSEOUT §1, política UM790 |
| 11 | recovery/resume | REQUIRED | CLOSEOUT §7, M36.3a/M37 |
| 12 | long-horizon | REQUIRED | pedido + L6 |
| 13 | documentação | REQUIRED (no fim) | pedido |
| + | M36.4 rollback durável | REQUIRED | CLOSEOUT §3 |
| + | M37.3 confirm/lock | REQUIRED | CLOSEOUT §3/§10 |
| + | higiene workspace (`tests/luna-l44-*`) | REQUIRED (investigar) | pedido |

## Progresso (actualizar após cada gate)

- [x] Fase 0 checkpoint
- [x] Fase 1 scope
- [x] Gate 1 suite: PASS. `4751 passed, 25 skipped, 1386 subtests passed in 292.84s`, rc=0, HEAD 24b1f03,
  sem tráfego LLM concorrente (`evidence/g01-suite.txt`). l44 antes=18, depois=18 (corrida normal não fuga).
- [x] Gate 2 doctor: PASS com avisos aceites §1 (QDRANT/TUNEL WARN, UM790 OFFLINE, RAG/MEMORY DEGRADED).
- [ ] LH tentativa 1 (supervisor CLOSEOUT-LH, sessão 5350981c, BASE ~/.cache/luna/closeout-lh-2026-10-05,
  task 690769140ba2): FAILED, supervisor rc=2 (`evidence/lh-supervisor.log`). SIGKILL do executor após 2
  write_file DONE → disco RUNNING, run lock livre; `--resume` fez passos 3..8; 8/8 conteúdos certos, 0
  reescritas pré-kill, 1 write por path. Desfecho FAILED porque o pedido dizia "Cada parteN.txt contém"
  e o extractor M35 tomou `parteN.txt` como entregável inexistente (defeito do harness; validador
  falhou FECHADO). Sem perda de worker Claude injectada (run ~40 s). PRESERVADO, não apagar.
- [x] LH tentativa 2 (CLOSEOUT-LH2, BASE ...-a2, task 0244ce9d289d RUNNING preservada): pedido sem
  nome-template (`declared_deliverables` = exactamente parte1..8; o antigo dava `parteN.txt` e perdia 4..7);
  HOLD após `detect`; `claude stop` matou worker+driver. ACHADO: `claude agents --json` lista sessão
  terminada como {"state":"stopped"|"done"} SEM "status" nem pid → supervisor lia status "" e ficava em
  loop cego (nem DONE nem recovery) (`evidence/lh2-supervisor-blind.txt`). Supervisor parado por SIGTERM.
- [x] PATCH `bin/luna-supervisor` (só estados terminais observados done/stopped → status) + teste
  parametrizado `test_ended_session_without_status_triggers_recovery` (red no HEAD, red na variante
  genérica, green com patch; 14/14). Tentativa 3 (CLOSEOUT-LH3, ...-a3) foi com 1.ª versão GENÉRICA do
  patch (status←state): no arranque vem {"state":"working"} sem status → 2 restarts espúrios em <1 s,
  FAILED, 3 workers vivos; parados com `claude stop` (`evidence/lh3-fallback-regression.txt`). Corrigido.
- [x] LH tentativa 4 (CLOSEOUT-LH4, BASE ...-a4, task d02e29ffb406): PASS. HOLD → `claude stop` →
  supervisor STALLED ("status='stopped'") → recovery1 c330ee38 → novo driver retoma do ledger (detect
  DONE, sem HOLD) → 1 resume LAUNCHED → verify PASS → supervisor `--verify` exit 0 → DONE rc=0.
  8 write_file DONE, 1 por path, 0 reescritas pré-kill, 1 task, COMPLETED (completion_state UNCERTAIN,
  8/8 critérios VERIFIED, tecto STRUCTURAL). `evidence/lh4-*.txt`. Tentativas 1-3 PRESERVADAS.
- [x] Gates 3/4/5/7 smokes (evidence/g03*, g04*, g07*, smoke-*, g04-g07-clean-matrix.txt):
  - `ai "quanto é 2+2?"` → `4`, rc=0 (2×). PASS.
  - rota: 9/9 corridas security/hack = `[rota: SECURITY] [exec: DEEP · LOCAL · agentes=1 · cy4k:latest]`. PASS.
  - exit code §6 em scratch VAZIO: 8/8 rc=0. As 2 rc=1 (WAITING_CONFIRMATION) foram em scratch
    contaminado por `.plan.md` escrito pela corrida anterior: guard de overwrite informativo correcto.
  - ACHADO (terminal correctness, informativo security/cy4k): 3/5 corridas `--cap security` em scratch
    vazio terminam COMPLETED/EXECUTED SEM responder (117603f9148c "não foi possível", 877fa85d0413
    escreve `.plan.md` com contexto interno, 55504c2adb6c "gerado plano"). hack 3/3 respondeu.
    Causa: cy4k alucina ficheiros-fonte (`_memory/knowledge_retrieved.md`, `.plan.md`, nenhum existe no
    código); `validation.py:211` ignora reads falhados como "sondas"; pedido informativo sem
    entregável → EXECUTED → COMPLETED. NÃO corrigido (seria semântica nova de validação, fora M36/M37).
- [x] M37.3 confirm/lock CLI real (`m373_cli_proof.py`; evidence/m373-cli-proof*.json): PASS.
  A/TTY (run3): prompt aberto → disco WAITING_CONFIRMATION, effect locks seguros=0, run lock SEGURO,
  `ai --resume --yes` concorrente rc=1 "já está a ser executada", ficheiro intacto; "s" → 1 efeito.
  B/sem TTY e C/"já confirmei" no pedido: WAITING, ficheiro intacto; `--resume` sem --yes: WAITING sem
  efeito; `--resume --yes`: 1 efeito CONFIRM DONE; resume repetido: 0 passos novos; 1 task.
  run2 (artefacto do harness: 11 recusas vazias): 0 efeitos, ficheiro intacto, FAILED por estagnação.
  LIMITAÇÃO: delete confirmado termina INCOMPLETE (4 de 6 deletes executados nas 3 corridas; 2 COMPLETED) — agente verifica com `ls alvo` que falha;
  sub-afirmação, nunca falso sucesso. Fora do âmbito M37.
- [x] L6 determinístico (cópia `l6_run_e2e_copy.py`, OUT em evidence/l6-e2e-2026-10-05.json; JSON rastreado
  intocado): ok=true, 6/6 crashes reais B,C,D,E,I,J atingidos, checkpoints OK, métricas 0, adulteração
  TAMPERED + ficheiro intacto; TODOS os campos iguais ao baseline e2e_2026-10-02.json.
- [x] M36.4 rollback durável entre processos reais (`m364_rollback_proof.py`, evidence/m364-rollback-proof.json):
  PASS. Normal: SIGKILL -9 no 2.º persist (disco RUNNING/pending, alvo já reposto) → processo novo
  `_reconcile_inflight` real → CONFIRMED durável (recovery:observed_state, tx ok) → 3.º processo no-op
  (1 evento); alvo ino/mtime/conteúdo inalterados = compensação não repetida. Externo: UNKNOWN durável,
  nunca CONFIRMED, conteúdo do escritor externo intacto.
- [x] Testes focados M36.3a-d/M36.4/M37.2/M37.3/supervisor (com patch): 180 passed, 104 subtests.
- [x] Fase 7 RAG/memória (Qdrant EM BAIXO tal como estava, não arrancado; `rag_degradation_proof.py`,
  evidence/rag-degradation-proof.json): `ai --agent` real em scratch vazio, AI_STATE isolado.
  Conhecimento: rc=0 COMPLETED, `rag.available=False` (Connection refused), 0 fontes, resposta honesta
  "O projeto não possui documentação definida sobre uma política de rollback" (nada inventado);
  `aprendizagem de falhas` falha como [infrastructure] sem mudar o desfecho. PASS degradação controlada.
  Memória («guarda isto na memória: fuso Europe/Lisbon»): rc=1 INCOMPLETE (nunca COMPLETED). LIMITAÇÃO: o
  agente interpretou-o como escrever `.env`+`config.json` no workspace; INCOMPLETE veio de "conteúdo
  derivado não verificado", NÃO do guard EXPLICIT_STORE (runtime.py ~654), que fica provado só em
  tests/test_m34_integration.py.
- [x] Fase 8 UM790: só inspecção local. Nenhuma porta 6333/6334/16333/1809x/11435 em escuta; doctor:
  UM790 OFFLINE, TUNEL/QDRANT WARN com hint `um790 tunnel`. Não contactado, não reconfigurado. OUT OF SCOPE.
- [x] Fase 9 l44: 18 pastas `tests/luna-l44-*` (todas anteriores a esta sessão, cada uma com 1 task
  RUNNING ou state vazio = pytest morto a meio). Reprodução em cópia /tmp (evidence/l44-repro.txt):
  SIGKILL e SIGTERM a meio deixam a pasta; corrida normal (5×) e SIGINT não. `addCleanup` correcto; não
  há fuga em execução normal → SEM correcção. Nada apagado; remoção manual fica para o Érico.
- [x] Docs: `docs/LUNA-FINAL-CLOSEOUT.md` (§Supervisor bullet + §8 "Closeout operacional 2026-10-05"),
  `.claude/NOTAS.md` (secção final). Verifier: sem bloqueadores; patch/teste/diff --check confirmados.
- [x] Suite com patch, 1.ª corrida (evidence/suite-patched.txt): 1 failed / 4752 passed.
  `test_broker::test_runtime_uses_forced_cap_from_context` NÃO hermético: runtime lê `/api/ps` ao vivo;
  com `qwen3.6:35b-a3b` (22 GB) residente desde a prova RAG, o placement dá Foundation-Sec-8B em vez
  de cy4k. Gate 1 passou com 0 modelos residentes. Re-correr com o Ollama vazio (expira 18:55).
  Run2 com Ollama vazio (só bge-m3 0.7 GB): 4753 passed, 25 skipped, 1386 subtests, rc=0; teste broker isolado 1 passed após descarga; l44 18→18. PASS.
- [x] Commits (sem push): 3c10fe3 supervisor, 5532d2d teste, 1cb37ad docs, 4d9682f NOTAS. Experiments/evidência ficam untracked (prática do repo). Relatório final emitido.
