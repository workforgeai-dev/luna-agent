# Final live delegation & clean-system qualification

## A. Veredicto executivo

**BLOCKED.**

A qualificação live não pode ser executada no ambiente atual. AICO está ativa e
o Ollama tem residente `qwen3.8:27b-opencode`; o harness live recusou
corretamente a execução com exit 2. Não foi descarregado o modelo de AICO, não
se reiniciou Ollama e não se tocou em AICO, D17, `/mnt/cofre` ou Qdrant.

O E2E de equipa e a suite canónica limpa não foram executados. A análise
read-only identificou um defeito MEDIUM no próprio teste E2E: aceita
`FAILED`/`INCOMPLETE` e depois exige mensagens que só existem se o planner
chegou a publicar.

## B. Resultados por dimensão

| Dimensão | Estado | Evidência |
|---|---|---|
| Delegação live 3/3 | **BLOCKED** | `logs/live-harness-refusal.log`; nenhuma task nova |
| STRICT live | **BLOCKED** | sem execução real no HEAD atual |
| Identidade das execuções | **NOT VERIFIED** | não há Task IDs novos |
| Proveniência live | **NOT VERIFIED** | não há artefactos/hashes novos |
| Team E2E | **NOT VERIFIED** | teste não executado; análise estática apenas |
| Diagnóstico `messages=[]` | **PARTIALLY VERIFIED (estático)** | falha do planner antes do primeiro `_publish` é o único caminho compatível |
| Suite canónica limpa | **BLOCKED** | ambiente ocupado; resultado histórico separado |
| Revisão independente | **VERIFIED para a análise estática** | subagente separado, sem live |
| Segurança | **VERIFIED no estado observado** | gate não contornado; sem alterações de código |
| Git/evidências | **VERIFIED após commit** | ver secção D/G |

## C. Causa raiz

### Gate live

`qwen3.8:27b-opencode` estava residente e AICO estava ativa. O harness verifica
o modelo residente antes de qualquer execução e recusou:

```
REFUSE: outro modelo carregado: "name":"qwen3.8:27b-opencode"
exit=2
```

Não é um defeito do LUNA; é o gate a funcionar como previsto.

### Team E2E `messages=[]`

Por leitura de `agent/team.py::_round_planner`:

- `state["agents"] = team` acontece antes da chamada ao planeador;
- `self.rt._plan(...)` corre antes do primeiro `_publish`;
- uma exceção em `_plan` deixa `agents` preenchido e `messages` vazio;
- os handlers de `AgentRuntime.run` convertem a exceção em `FAILED`/
  `INCOMPLETE`.

O teste aceita esses terminais e depois exige mensagens, criando uma
contradição. A causa concreta da exceção (timeout, modelo ocupado ou output
inválido) não foi confirmada porque o teste apaga o `TemporaryDirectory` e o log
histórico não contém `done.errors`.

### Suite

Não foi executada uma suite nova porque o ambiente não está limpo. O resultado
histórico `11 failed, 8768 passed, 96 skipped, 3473 subtests, exit 1` é
referência, não prova desta missão.

## D. Git

- Branch: `evolution/luna2-final-reliability`
- Base: `6cc409e170782364954003411824b9d89eb0849b`
- HEAD inicial: `3d981d126465ec384c9f6e45b21e1cf8b0cddc00`
- HEAD final: commit de evidência desta missão, indicado na resposta final.
- Nenhuma alteração de código ou de testes nesta missão.
- Novo diretório: `evidence/final-live-delegation-qualification-20261108/`
- Sem push, merge, rebase, cherry-pick ou deploy.
- Worktree final limpo após o commit de evidência.

## E. Testes

Não foram corridos testes live ou a suite canónica. O único comando de
qualificação foi o harness, que recusou antes de carregar qualquer modelo.

Comandos read-only executados:

```
git status --short --branch
git rev-parse HEAD
(cd evidence/final-integrity-assurance-20261108 && sha256sum -c SHA256SUMS)
bash evidence/final-delegation-closure-20261108/tools/run_live_proof.sh \
  /tmp/opencode/luna-live-probe 1
curl http://127.0.0.1:11434/api/tags
curl http://127.0.0.1:11434/api/ps
curl http://127.0.0.1:6333/collections
```

Resultado do harness: exit 2, recusa por modelo residente. A suite fica
**BLOCKED**, não aprovada.

## F. Segurança

- Gate de ambiente respeitado; não foi contornado.
- AICO não foi interrompida.
- Nenhum modelo foi descarregado, carregado ou substituído.
- Qdrant, D17, `/mnt/cofre` e coleções persistentes não foram tocados.
- Nenhuma alteração de autorização, policy, scope, budgets, STRICT ou gates.
- Finding MEDIUM no teste E2E, documentado; não corrigido sem reprodução live.
- Não há CRITICAL/HIGH abertos.
- A revisão independente foi read-only e não validou o E2E real.

## G. Evidências

Diretoria:

`/home/elromeu/ai-worktrees/luna2-final-reliability/evidence/final-live-delegation-qualification-20261108/`

- `REPORT.md`
- `ENVIRONMENT.md`
- `LIVE-DELEGATION.md`
- `TEAM-E2E-DIAGNOSIS.md`
- `PROVENANCE.md`
- `SUITE-RESULTS.md`
- `INDEPENDENT-REVIEW.md`
- `logs/live-harness-refusal.log`
- `SHA256SUMS`

O manifesto SHA256 é gerado e verificado após a escrita dos documentos. Nenhum
resultado histórico foi copiado como evidência nova.

## H. Limitações

- 3/3 live não executado no HEAD atual.
- E2E de equipa não executado; apenas diagnóstico estático.
- Suite canónica limpa não executada.
- Nenhum novo Task ID, artefacto, hash ou oráculo live.
- A causa concreta da falha do planner não foi confirmada.
- A revisão independente não substitui uma execução real.

## I. Próximo passo prioritário

Desbloquear um Ollama sem AICO e sem `qwen3.8` residente, com
`qwen3.6:35b-a3b` disponível; executar o E2E com captura de `done.errors` e
event log, depois a prova 3/3 e só então a suite canónica limpa.
