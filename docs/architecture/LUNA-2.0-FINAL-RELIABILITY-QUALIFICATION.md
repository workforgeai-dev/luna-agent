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

## 11. Propriedade de escrita em delegação (2026-11-15, live-1)

**Defeito (live-1, run `b4844a3c…`):** `TeamCoordinator._subtask_scope_hint`
entregava à folha agregadora (`sub-t4`, summary.md) todas as frases do pedido
que nomeavam qualquer ficheiro do seu objetivo, incluindo "Cria report_a/b/c.md"
dos irmãos. O worker reescreveu os três relatórios (8 ações, 2 escritas por
relatório; oráculo estrito rejeitou). A única barreira era uma frase no prompt.
O planner estava correto: 3 folhas de relatório + 1 de resumo (as 4 folhas
pertencem ao pedido do harness); a premissa "quarta folha indevida" era imprecisa.

**Contrato imposto pelo coordenador (`agent/team.py`):**
- A folha agregadora só recebe as frases do seu próprio artefacto.
- `_foreign_writer`: em delegação cada ficheiro tem um único escritor (o
  primeiro). Verificado antes da policy e de novo, sob `self._lock`, imediatamente
  antes de registar o passo como RUNNING (fecha a corrida entre folhas
  paralelas). Tentativa recusada = step BLOCKED + evento
  `delegation.write_ownership_refused`; conta para o limite de ações da folha.
- Não toca em thresholds, budgets, oráculo nem autorização central.

**Limitações conhecidas (NOT VERIFIED / fora de cobertura):**
- Só tools com argumento `path`. Escritas por shell (`run`: `cat >`, `sed -i`,
  `mv`, `ln`) não são analisáveis e não são cobertas pelo portão.
- A regra aplica-se também a `edit_file`/`delete`: dentro de uma delegação, uma
  folha não edita ficheiro criado por outra (cadeias "A escreve, B edita" ficam
  bloqueadas e devem correr em single-agent).
- Steps sem `node_id` (não delegados) não reservam ficheiros.
- Após recarga do estado, `_raw_args` não existe: caminhos com forma de segredo
  redigido podem não coincidir.
- O hint escolhe o artefacto próprio com `_own_artifact` (1.º nome de agregação
  summary/resumo/agreg; 2.º alvo de "em/para/into"; 3.º primeiro nome). É
  heurística: um objetivo sem nenhum destes sinais cai no primeiro nome; a
  garantia é o `_foreign_writer`, não o hint.
- Dono = artefacto declarado no plano (`_declared_owner`, via `_own_artifact` do
  objetivo de cada folha TASK), não o primeiro a escrever: um pedido com várias
  ordens na mesma frase mostra todas a todas as folhas. Um passo FAILED mas
  tentado (`attempted`) continua a reservar o ficheiro. O hint casa nomes
  inteiros (não substring).
- Não coberto (BAIXO, aceite): `delete` de um diretório que contém o ficheiro de
  outra folha (a policy trata `delete` como DESTRUCTIVE e exige confirmação).
- Limites BAIXOS aceites (sec-review, todos fail-closed, sem bypass):
  `_declared_owner` compara por basename (dois diretórios com o mesmo nome de
  ficheiro podem bloquear-se); uma folha com vários ficheiros no objetivo só
  declara o de `_own_artifact`; não filtra nós TASK terminados/de delegações
  anteriores; aliases (symlink) não são resolvidos no ramo declarado.
- Código final sem prova live própria: as runs 2, 4 e 5 correram com a versão
  anterior a `_own_artifact`/`_declared_owner`.
- Suite canónica (isolada da rede, worktree correto): 19 falhas, as mesmas do
  HEAD limpo (sandbox/rede, Qdrant, modelos); NÃO verde, G5 não cumprido.
- Testes: `tests/test_l5_write_ownership.py` (15). Teste de mutação: sem o re-check
  sob lock, `test_recheck_sob_lock...` falha.
