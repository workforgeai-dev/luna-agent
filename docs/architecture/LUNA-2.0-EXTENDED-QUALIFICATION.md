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

## 2. Causa da ausência de delegação real

O fluxo de código é:

`AgentRuntime.run` (não-team) → `_decompose` → `hierarchy.build` →
`delegation.decide` → `TeamCoordinator.run_delegated`.

Factos verificados no código:

- `_decompose` só tenta decompor com `planning.complexity` MODERATE/COMPLEX e
  plano com ≥3 linhas.
- `delegation.decide` exige pelo menos **dois ramos independentes e seguros**
  (`parallel_candidates`); uma cadeia de dependências leva a não delegar.
- `AI_DELEGATION=1` ativa a capacidade; **não força** a decisão.
- `--team` percorre `TeamCoordinator.run`, não o caminho `run_delegated`; é
  team kernel, não delegação.

Na tentativa live com o pedido de três ficheiros, o stdout mostra um plano
resumido de **dois** passos (`one.txt`, `two.txt`), embora o runtime tenha
criado também `three.txt`. O estado da task, o evento `delegation.decided` e a
hierarquia interna **não foram conservados** (o diretório temporário foi
removido); por isso, a contagem de nós/folhas/dependências e a razão exata da
não-delegação ficam **NOT VERIFIED**. A hipótese principal é a ausência de
ramos independentes na hierarquia proposta, mas não está provada por
artefacto. Não foi alterado nenhum threshold/prompt para fabricar uma
delegação.

**Classificação:** causa imediata observada = nenhuma decisão de delegação
capturada; causa estrutural = o caminho live não produziu/persistiu uma
hierarquia delegável. A causa raiz completa permanece **NOT VERIFIED**.

## 3. Fluxo de delegação demonstrado

**Não demonstrado end-to-end em live.** A lógica está demonstrada nos testes
scripted L5: decisão, subtarefas, relações PARALLEL/DEPENDENCY/SPECIALIST,
scope derivado, budget partilhado, placement, evidência, agregação e
verificação. A operação real com o modelo disponível não deixou evidência de
uma hierarquia com ramos independentes; a delegação live fica
**NOT VERIFIED**.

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
  (`parent_completed=false`), apesar de `success_rate=1.0` nas subtarefas;
- delegação só é benéfica em ramos independentes; single é mais barato em
  tarefas simples.

Tarefas live desta qualificação:
- `--team` COMPLETED, dois ficheiros; validação apenas de existência.
- Pedido de três ficheiros independentes: `one.txt`, `two.txt` e `three.txt`
  foram criados; o planner resumiu apenas dois passos. A task terminou FAILED
  por `KeyError: '_budget_exhausted'` após os efeitos — **falha operacional
  real** antes da correção P1. Não foi possível confirmar conclusão
  verificada nem a estrutura da hierarquia.
- O conteúdo dos ficheiros não foi validado por um oráculo independente; a
  existência não é prova de qualidade.

## 6. Soak e concorrência

Medições GPU reais (modelo `qwen3.6:35b-a3b`, Q4_K_M, digest
`096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47`):
- TTFT curto 12.11 s (load 11.913 s) em medição anterior;
- ≈70–89 tokens/s nos testes anteriores;
- GPU busy 45–69% nos testes anteriores;
- `size_vram` ~21.96 GB nos testes anteriores;
- concorrência 2: 0.725 s, 87–98 tok/s, 0 erros;
- concorrência 3: 10.116 s, 61–88 tok/s, 0 erros.

**Soak curto executado (2026-11-07):** 361.04 s, 290 pedidos, **290 ok / 0
falhas / 0 timeouts**, via API Ollama direta (não é uma campanha agentic
completa):
- warmup 14.868 s; baseline 98.0 tok/s; light 98.6; moderate 88.8;
  concorrência 2 89.0; concorrência 3 83.5; sustentado 86.3 tok/s
  (275 pedidos, min 59.2, max 97.3);
- latência global p50 1.178 s / p95 1.385 s; throughput p50 87.93 tok/s /
  p95 94.38 tok/s; no sustentado, wall p50 1.179 s / p95 1.350 s;
- Tctl máximo 82.1 °C; edge máximo 77.0 °C (63 amostras, ~5 s); uma leitura
  imediata pós-soak marcou 88.0 °C Tctl, sem erro; não foi recolhida
  telemetria explícita de throttling;
- `size_vram` 22.06 GB; GPU busy 79–85% durante a carga;
- MemAvailable mínimo 17.72 GiB; swap/zram usado subiu ~4.36 GiB durante a
  janela, sem OOM nem falhas;
- `/api/ps` ficou vazio após o unload do modelo; nenhum evento de game-guard
  foi observado durante a janela.

**Soak prolongado de até 4 h continua NOT VERIFIED.** O soak curto não
substitui a campanha longa nem prova ausência de leaks, degradação térmica ou
throttling sustentado.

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

- Os 270 testes de delegação, recovery, autorização, aprovação e L6 passaram.
  Isto cobre invariantes testados; **não é um scan de segurança nem uma
  auditoria adversarial completa**. Não foi executado semgrep/bandit nem
  exploração live de specialist.
- Não foi demonstrado nenhum P0/P1 pelos testes; conclusões sobre
  CRITICAL/HIGH/MEDIUM ficam **NOT VERIFIED** por falta de scan dedicado.
- LOW conhecidos de fases anteriores: `args_sha`/fingerprint no snapshot;
  `--yes` é consentimento amplo; especialistas herdam autoridade do pai sem
  allowlist adicional. Foram reavaliados por leitura/testes, não por ataque
  live; mitigação permanece parcial.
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

- **VERIFIED:** hardware real, inferência GPU, JSON, concorrência 2/3, soak
  curto de 6 min, testes de delegação/recovery/autorização, full suite final.
- **PARTIALLY VERIFIED:** recovery real, qualidade de artefactos, team kernel,
  security (apenas invariantes testados), estabilidade de curto prazo.
- **NOT VERIFIED:** delegação live, causa raiz da hierarquia, soak prolongado
  de até 4 h, CPU-only, tool calling bruto, custo/energia, multi-host, scan de
  segurança.
- **BLOCKED:** CPU-only por `game-guard`; multi-host sem host autorizado.
- **FAILED:** nenhum finding de software após a correção P1; a tarefa live
  que expôs o `KeyError` falhou antes da correção e não foi reexecutada com o
  modelo (restrição de recursos/colisão externa).

## 14. Próxima ação

Obter uma hierarquia com ramos independentes para demonstrar delegação real;
depois executar soak e multi-host apenas em infraestrutura autorizada. A falha
P1 já está corrigida e coberta. Não criar Phase 8.
