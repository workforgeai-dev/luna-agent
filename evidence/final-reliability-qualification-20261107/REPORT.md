# LUNA 2.0 — Final Reliability Qualification

**Data:** 2026-11-08
**Base:** `cb1c2359a8b9bb4030f92542b7328ab2c637b096`
**Branch:** `evolution/luna2-final-reliability`
**Âmbito:** observabilidade, delegação live, P1, soak, segurança e recovery.
Não foi criada uma Phase 8.

## 1. Veredictos

| Dimensão | Resultado |
|---|---|
| Delegação observável | **VERIFIED** no código e nos testes |
| Delegação live end-to-end | **PARTIALLY VERIFIED** |
| P1 regression | **VERIFIED** |
| Soak | **NOT VERIFIED** para 4 h; 6 min herdado |
| Segurança | **PARTIALLY VERIFIED** |
| Recovery | **PARTIALLY VERIFIED** |
| Software regression (suite integral) | **FAILED por ambiente externo** |
| Produção | **NOT_READY** |
| Multi-host | **BLOCKED** |

## 2. Observabilidade

Foram adicionados eventos sem alterar decisão, thresholds, scope, budget ou
efeitos:

- `delegation.decided` (positiva e negativa, com razão e ramos);
- `hierarchy.skipped`, `hierarchy.proposal_empty`, `hierarchy.proposal_failed`;
- `hierarchy.proposed`, `hierarchy.decided`, `hierarchy.installed`;
- campos de correlação e contrato em `delegation.created/started/completed`;
- `task_id` e `parent_task_id` nos eventos relevantes.

Objectivos são truncados e passam por `redact_secrets`; não são registados
prompts, respostas, argumentos de ferramentas ou conteúdo de ficheiros.
Detalhe em `LUNA-2.0-DELEGATION-OBSERVABILITY.md`.

## 3. Delegação live

Modelo: `qwen3.6:35b-a3b`, digest
`096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47`,
Q4_K_M, 22.16 GB VRAM, contexto 32768.

Foram preservadas três tentativas:

| Run | Decisão | Hierarquia | Execução | Estado final |
|---|---|---|---|---|
| 1 | delegar (`independent_branches`) | 5 nós, 4 folhas | 4 t1–t4 | INCOMPLETE×4, FAILED |
| 2 | não delegar (`no_hierarchy`) | proposta rejeitada (`nodes=0`) | single-agent | INCOMPLETE; summary ausente |
| 3 | delegar (`independent_branches`) | 5 nós, 4 folhas | t1–t3 paralelas, t4 dependência | 1 COMPLETED verificada, 1 WAITING_CONFIRMATION, 2 PENDING |

A run 1 expôs um bug real: a folha `t4`, filha de um `SUBGOAL` com dependências,
era classificada como READY e executada em paralelo antes de `t1..t3`. A
prontidão passou a herdar as dependências dos contentores e o contrato da
subtarefa expande dependências de `SUBGOAL` para as folhas reais. Regressões:
`test_dependencia_do_subgoal_bloqueia_folha_filha`,
`test_29h...` e `test_29i...`.

A run 3 provou decisão, criação de 3 subtarefas independentes, scope/budget
partilhados, execução real e agregação; não provou conclusão agregada porque
uma subtarefa pediu confirmação humana e as restantes ficaram suspensas.

As tentativas posteriores (4–6) mostraram o mesmo padrão de orçamento de
acções; os respetivos diretórios temporários foram perdidos no reinício do
host e **não são usados como prova**. Não foram feitos overrides de threshold
para converter isso em sucesso.

**Conclusão:** a decisão e a execução estão demonstradas; o critério completo
de `LIVE DELEGATION = VERIFIED` não foi atingido.

## 4. P1 regression

- `tests/test_extended_qualification_regressions.py`: **1 passed**.
- A revisão independente confirmou que o teste falha na versão pré-correção
  (task FAILED com `KeyError`) e passa na versão atual (INCOMPLETE).
- A tarefa live original (`KeyError: '_budget_exhausted'` após efeitos) foi
  substituída por tentativas live isoladas, mas não foi possível repetir a
  execução original com conclusão válida; o estado final está documentado, não
  inventado.

## 5. Soak

Não foi executada uma nova campanha de 4 h. A evidência de 6 min da campanha
anterior é herdada, não reutilizada como prova de estabilidade prolongada:

- 290/290 pedidos, 0 falhas, 0 timeouts;
- 86,56 tok/s médio, p50 de latência 1,178 s, p95 1,385 s;
- Tctl máximo 82,1 °C, VRAM 22,06 GB;
- MemAvailable mínimo 17,72 GiB, zram/swap +4,36 GiB.

**Soak de 4 h: NOT VERIFIED.** O host voltou a ter uma sessão AICO a usar
modelos durante a missão; não se carregou outro modelo em paralelo.

## 6. Segurança

- `ruff check --select S` nos ficheiros alterados: **All checks passed**.
- `trivy fs --scanners secret --skip-db-update agent`: **0 secrets**.
- Testes direcionados de autorização, aprovação, scope, confirmação, human-only,
  recovery, team e delegação: **115 passed, 16 subtests**.
- Semgrep estava instalado, mas não havia regras locais e não se usou registry
  externo; auditoria Semgrep: **NOT VERIFIED**.
- Não foram executadas explorações adversariais live de especialistas.
- LOW conhecidos mantêm-se: `args_sha`/fingerprint, `--yes` amplo e herança de
  autoridade do pai sem allowlist adicional.

## 7. Recovery

- 115 testes de recovery/autorização/hardening passaram.
- Crash real adicional: **não executado**.
- RPO/RTO: **não definidos nem medidos**.
- Recovery: **PARTIALLY VERIFIED**.

## 8. Suite integral

Comando canónico, no HEAD final, Qdrant parado:

```
AI_KNOWLEDGE_PLANE=0 python3 -m pytest -q
```

Resultado: **8764 passed, 3 failed, 96 skipped, 3473 subtests, exit 1,
571.43 s**. Falhas externas:

1. `test_embeddings_5b5_task4_live_metadata` (bge/Ollama endpoint);
2. `test_knowledge_plane_5b_reliability` (Qdrant parado);
3. `TestRealMultiAgentEndToEnd` (slot SECURITY `cy4k:latest` não instalado).

A suite relevante ao diff, sem os testes externos:
**293 passed, 1 deselected, 4 subtests**. Segurança/recovery:
**115 passed, 16 subtests**. Observabilidade:
**9 passed**. P1: **1 passed**.

Com Qdrant ligado, a suite executou testes de knowledge plane dependentes de
bge-m3 e de colecções de corpus; o resultado não foi preservado e **não é
usado como prova**. Qdrant foi parado no fim.

## 9. Git

- Branch: `evolution/luna2-final-reliability`
- Base: `cb1c2359a8b9bb4030f92542b7328ab2c637b096`
- HEAD de código/testes: `c15f7ccf8856b5161836a1da7a76b0a9a78cc2d2`
- HEAD final: consultar `git rev-parse HEAD` na branch (muda com commits de documentação)
- Sem push/merge/rebase/deploy.

## 10. Limitações e próxima ação

- **VERIFIED:** observabilidade, decisão positiva/negativa, razões, redação,
  P1, dependência de subgoal, scope/budget, regressões herméticas.
- **PARTIALLY VERIFIED:** delegação executada, recovery, segurança, qualidade.
- **NOT VERIFIED:** conclusão live de todas as subtarefas, soak 4 h, Semgrep,
  tool calling bruto, multi-host.
- **BLOCKED:** CPU-only por game-guard; multi-host sem host autorizado;
  suite integral por dependências externas.
- **FAILED:** suite integral canónica, por 3 falhas externas.

Próxima ação prioritária: capturar uma execução live em que o planner produza
três folhas de uma acção e conclua as três antes do orçamento de 6 acções;
só depois repetir 3 vezes e aumentar o soak. Não elevar thresholds nem
converter testes externos em sucesso artificial.
