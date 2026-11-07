# LUNA 2.0 — Extended Agentic & Operational Qualification

**Data:** 2026-11-07
**Base:** `9b4a916c39040b0ab29f7c72c87dacf391a14d55`
**Branch:** `evolution/luna2-extended-qualification`

## 1. Veredictos

| Dimensão | Veredicto |
|---|---|
| Agentic capability maturity | **PARTIALLY VERIFIED** |
| Local operational readiness | **READY_WITH_LIMITATIONS** |
| Production / multi-host readiness | **NOT_READY / BLOCKED** |

Não foi criada uma Phase 8. A Phase 7 continua fechada.

## 2. Causa raiz da ausência de delegação real

O fluxo real é:

`AgentRuntime.run` (não-team) → `_decompose` → `hierarchy.build` →
`delegation.decide` → `TeamCoordinator.run_delegated`.

Condições observadas:

- `_decompose` só tenta decompor com `planning.complexity` MODERATE/COMPLEX e
  plano com ≥3 linhas.
- O modelo real instalado propôs, para uma tarefa de três ficheiros
  independentes, uma hierarquia **serial**: `5 nós, 4 folhas, 1 subobjectivo,
  3 dependências`.
- `delegation.decide` exige pelo menos **dois ramos independentes e seguros**
  (`parallel_candidates`). Com uma cadeia de dependências, a decisão é não
  delegar.
- `AI_DELEGATION=1` ativa a capacidade; **não força** a decisão.
- `--team` percorre `TeamCoordinator.run`, não o caminho `run_delegated`; é
  team kernel, não delegação.

Tentativas live com `AI_DELEGATION=1` criaram `one.txt`, `two.txt` e
`three.txt`, com hierarquia instalada, mas **sem `context["delegation"]`**.
Não foi alterado nenhum threshold/prompt para fabricar uma delegação.

## 3. Fluxo de delegação demonstrado

**Não demonstrado end-to-end em live.** A lógica está demonstrada nos testes
scripted L5: decisão, subtarefas, relações PARALLEL/DEPENDENCY/SPECIALIST,
scope derivado, budget partilhado, placement, evidência, agregação e
verificação. A operação real com o modelo disponível não gerou uma hierarquia
com ramos independentes; a delegação live fica **NOT VERIFIED**.

## 4. Especialistas efetivamente utilizados

A tarefa `--team` usou o Team Kernel com PLANNER, SPECIALIST, CRITIC e
SYNTHESIZER e terminou COMPLETED; os ficheiros foram criados. Isto prova
**papéis de equipa**, não delegação de subtarefas. Nenhum especialista separado
recebeu um contrato de delegação.

## 5. Qualidade e comparação

Benchmark Phase 6 (determinístico, não LLM real):
- single/delegation/specialist/replanning com ground truth;
- `success` separado de `parent_completed` e `verified`;
- specialist atingiu artefactos e verificação, mas o pai não ficou COMPLETED
  por falta do entregável `app.py`;
- delegação só é benéfica em ramos independentes; single é mais barato em
  tarefas simples.

Tarefas live desta qualificação:
- `--team` COMPLETED, dois ficheiros; validação apenas de existência.
- Três ficheiros independentes: ficheiros criados; hierarquia serial; task
  FAILED por `KeyError: '_budget_exhausted'` após os efeitos — **falha
  operacional real** a registar. Não foi possível confirmar conclusão
  verificada.
- O conteúdo dos ficheiros não foi validado por um oráculo independente; a
  existência não é prova de qualidade.

## 6. Soak e concorrência

Medições GPU reais (modelo `qwen3.6:35b-a3b`, Q4_K_M):
- TTFT curto 12.11 s (load 11.913 s);
- 72–89 tokens/s;
- GPU busy 45–69%;
- `size_vram` ~21.96 GB;
- concorrência 2: 0.725 s, 87–98 tok/s, 0 erros;
- concorrência 3: 10.116 s, 61–88 tok/s, 0 erros.

**Soak prolongado não executado**: o `game-guard` externo parou o Ollama
durante a tentativa CPU-only e outra sessão AICO ocupou o modelo/VRAM. Não se
insistiu para não interferir. Por isso, throughput sustentado, temperaturas
sob carga, leaks e degradação permanecem **NOT VERIFIED**.

## 7. Recovery

- 270 testes de delegação, recovery, concorrência, L6, autorização e
  aprovação passaram (126 subtests).
- Crash real adicional nesta sessão: **não executado**.
- Full suite após a correção P1: **8852 passed, 0 failed, 1 skipped,
  3473 subtests, 959.88 s, exit 0** (`extended-full-suite.log`).
  Nota: 8851 do base + 1 regressão nova; não é uma alteração de cobertura
  que enfraqueça gates.
- Recuperação live: **PARTIALLY VERIFIED**.

## 8. Segurança

- Sem CRITICAL/HIGH/MEDIUM no âmbito testado.
- LOW: `args_sha`/fingerprint no snapshot; `--yes` é consentimento amplo;
  especialistas herdam autoridade do pai sem allowlist adicional.
- Nenhuma alteração de autorização, scope, mission ou ToolSpec para os testes.
- Nenhum resultado de especialista foi aceite como prova sem verificação.

## 9. CPU fallback e tool calling bruto

- CPU-only: **BLOCKED** pelo `game-guard` externo; a evidência literal está em
  `evidence/extended-qualification-20261107/game_guard_journal.txt`.
- Tool calling bruto do provider: **NOT VERIFIED**; a execução de ferramentas
  pelo runtime está coberta pelos testes L0–L4 e pela tarefa real.
- JSON estruturado: **VERIFIED** (resposta JSON válida).

## 10. Multi-host

**BLOCKED.** Não existe segundo host autorizado. Não foi usado UM790/AICO.

## 11. Correções

**P1 corrigido:** `KeyError: '_budget_exhausted'` após efeitos quando um
`LLMError(budget_exhausted)` chegava sem o detalhe preenchido. O runtime
assumia `task.context["_budget_exhausted"]` e levantava `KeyError`, marcando a
task FAILED. A correção mínima usa `.get()` e, sem detalhe, mantém a task
INCOMPLETE com a mensagem honesta `budget esgotado: detalhe de orçamento
indisponível`, sem inventar consumed/limit. Regressão:
`tests/test_extended_qualification_regressions.py`. Budget/replan/L6:
**170 passed, 125 subtests**. Full suite: **8852 passed, 1 skipped, exit 0**.

Não foi alterada autorização, scope, thresholds de delegação ou políticas.

## 12. Testes e Git

- `tests/test_l5_delegation.py test_m36_3b... test_m37... test_l6... test_l3...
  test_yes_human_only.py`: **270 passed, 126 subtests**, 241.85 s.
- Budget/replan/L6 + regressão P1: **170 passed, 125 subtests**, 126.19 s.
- Full suite após a correção: **8852 passed, 0 failed, 1 skipped, 3473
  subtests, exit 0, 959.88 s**.
- Branch: `evolution/luna2-extended-qualification`
- Base: `9b4a916c39040b0ab29f7c72c87dacf391a14d55`
- Sem push/merge/rebase/deploy.

## 13. Limitações

- **VERIFIED:** hardware real, inferência GPU, JSON, concorrência 2/3, testes
  de delegação/recovery/segurança, full suite final.
- **PARTIALLY VERIFIED:** recovery real, qualidade de artefactos, team kernel.
- **NOT VERIFIED:** delegação live, soak prolongado, CPU-only, tool calling
  bruto, custo/energia, multi-host.
- **BLOCKED:** CPU-only por `game-guard`; multi-host sem host autorizado.
- **FAILED:** nenhum finding de software após a correção P1; a tarefa live
  que expôs o `KeyError` falhou antes da correção e não foi reexecutada com o
  modelo (restrição de recursos/colisão externa).

## 14. Próxima ação

Obter uma hierarquia com ramos independentes para demonstrar delegação real;
depois executar soak e multi-host apenas em infraestrutura autorizada. A falha
P1 já está corrigida e coberta. Não criar Phase 8.
