# LUNA 2.0 — Delegation contract hardening

**Data:** 2026-11-08
**Branch:** `evolution/luna2-final-reliability`
**Base:** `6cc409e170782364954003411824b9d89eb0849b`
**Commit de código/testes:** `70b2abef460d546d83e557034070c2002355488a`
**Âmbito:** corrigir fecho de `SUBGOAL`, isolamento de subtarefas e prova live.
Não foi criada Phase 8.

## 1. Veredicto

| Dimensão | Resultado |
|---|---|
| Fecho de SUBGOAL por conteúdo | **VERIFIED** em testes e live |
| Isolamento de subtarefa | **VERIFIED** no prompt e no fluxo live |
| Uma ação por folha | **VERIFIED** nas duas runs finais |
| Verificação individual | **VERIFIED** |
| Agregação parent | **PARTIALLY VERIFIED** |
| Parent `COMPLETED` | **NOT VERIFIED** no modo DOCS/STRICT |
| Oráculo independente | **VERIFIED** |
| Repetibilidade 3/3 | **NOT VERIFIED** |
| Suite integral | **BLOCKED por dependências externas** |

## 2. Causas raiz

### SUBGOAL bloqueado

`hierarchy.close_parents()` exigia que todos os critérios do contentor fossem
avaliados, mas critérios naturais como:

- `O ficheiro a.txt existe`
- `O conteúdo de a.txt é exatamente 'alpha=11'`

não tinham verificação determinística associada. Os filhos estavam DONE e
verificados, mas o contentor ficava BLOCKED e a folha dependente nunca ficava
READY.

### Folhas a executar trabalho dos irmãos

`_run_subtask()` enviava ao modelo o `task.request` global. O modelo via todos
os ficheiros e escrevia também os artefactos dos irmãos. A correção passou a
enviar o objetivo da folha e apenas a frase específica do pedido que nomeia o
seu artefacto.

### Múltiplas ações

A causa era a combinação dos dois problemas anteriores: contexto global e
critérios de contentor não verificáveis. As runs finais fizeram exatamente uma
ação de escrita por folha.

## 3. Correções

### `agent/validation.py`

- `deterministic_criterion_value()` reconhece, de forma estreita:
  - existência de um ou vários ficheiros;
  - conteúdo exato entre aspas;
  - conteúdo que inclui nomes de ficheiros.
- Lê apenas caminhos relativos dentro do `working_directory`, rejeitando
  caminhos absolutos, `..`, fuga por symlink e ficheiros inexistentes.
- `hierarchy` e `verification` continuam puros e stdlib-only; não fazem I/O.

### `agent/hierarchy.py`

- `_own_criteria_met()` chama a verificação determinística de `validation` e
  mantém `False` como bloqueio. Critérios ambíguos continuam a passar pelo
  verificador M29; nunca são declarados satisfeitos por existência.
- Um contentor só fecha quando todos os filhos estão DONE/verificados e os
  critérios são satisfeitos.

### `agent/team.py`

- `_subtask_scope_hint()` seleciona a primeira frase do pedido que nomeia o
  artefacto da folha.
- `_run_subtask()` envia ao `next_action` o objetivo da folha, o contexto
  específico e uma instrução explícita para não executar trabalho de outras
  subtarefas. O pedido global já não é passado.

### Testes

- `TestFechoDeSubgoalComConteudo`: conteúdo correto fecha; conteúdo incorreto e
  ficheiro ausente bloqueiam.
- `test_29j...`: o prompt da subtarefa não contém o pedido global.
- Os testes existentes de dependências herdadas continuam verdes.

## 4. Execuções live

Modelo: `qwen3.6:35b-a3b`, digest
`096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47`,
Q4_K_M. Workspaces temporários independentes. Interface normal `--agent`;
domínio DOCS, sem `--team`, sem `--yes`, sem `human_only`.

| Run | Task | Passos | Folhas | Subgoal | Parent | Oráculo |
|---|---|---:|---|---|---|---|
| 1 | `eff0841affc9` | 4 | 3+1, todas COMPLETED/verificadas | fechados por conteúdo | INCOMPLETE | OK |
| 2 | `c0cddd049758` | 4 | 3+1, todas COMPLETED/verificadas | fechados por conteúdo | INCOMPLETE | OK |

Cada folha executou uma única operação efetiva `write_file`:

- run 1: passos 1, 2, 3 e 4;
- run 2: passos 1, 2, 3 e 4.

Os quatro artefactos têm conteúdo exato. `summary.md` contém `total=66`,
`proof=independent` e as referências aos três relatórios.

O parent ficou **INCOMPLETE** porque o domínio DOCS ativa verificação STRICT:
os critérios de conteúdo são determinísticos, mas o gate exige um segundo
caminho independente (`4/8 critérios verificados; PARTIAL`). Não foi reduzida
a profundidade nem alterado o gate para obter `COMPLETED`.

## 5. Testes

- `test_l5_delegation.py`, `test_m28_hierarchy.py`, `test_team.py`,
  `test_ce5_team_verification_event.py` sem o teste real:
  **297 passed, 1 deselected, 4 subtests**.
- Autorização, human-only, confirmação, recovery, P1, hardening e doc summary:
  **168 passed, 157 subtests**.
- Regressões M28/M29 de pureza, fecho de conteúdo e prompt isolado:
  **26 passed**.
- O teste real de team continua dependente do modelo `cy4k:latest`, que não
  está instalado; não foi convertido em skip artificial.

## 6. Suite integral

Comando canónico no HEAD de código:

```bash
AI_KNOWLEDGE_PLANE=0 python3 -m pytest -q
```

Resultado: **8760 passed, 11 failed, 96 skipped, 3473 subtests, exit 1,
1101,18 s**.

Falhas classificadas de ambiente, não do diff:

- `test_embeddings_5b5_task4_live_metadata`: bge/Ollama;
- `test_knowledge_plane_5b_reliability`: Qdrant parado;
- `test_p1c_job_egress_e2e` (2): worker/job supervisor sob carga;
- `test_rag_services_contract` (3): cache fastembed/impressões digitais;
- `test_sqli_qa` (3): limites de tempo sob carga da suite;
- `TestRealMultiAgentEndToEnd`: slot SECURITY `cy4k:latest` ausente.

Não foi declarada PASS. O log completo e o SHA-256 estão na evidência.

## 7. Segurança e limites

- Operações apenas `SAFE_WRITE` em workspaces temporários.
- Sem shell, Python, `run`, `--yes`, `human_only`, rede ou operações externas.
- `AI_KNOWLEDGE_PLANE=0`; Qdrant parado; modelos externos não interrompidos.
- `scope_id` vazio porque não foi usado `--authorize`; não é autorização
  explícita.
- `ruff --select S` nos ficheiros alterados: 2 avisos S314 pré-existentes em
  `agent/validation.py` (uso de `xml.etree` para DOCX); não são do diff desta
  missão e não foram alterados.
- `trivy fs --scanners secret`: 0 segredos em `agent`.
- LOW conhecidos: `args_sha`/fingerprint, `--yes` amplo e herança de
  autoridade do especialista sem allowlist adicional.
- A revisão independente não foi executada nesta sessão; **NOT VERIFIED**.

## 8. Limitações e próximo passo

- Parent `COMPLETED`: **NOT VERIFIED** em DOCS/STRICT. Falta um segundo caminho
  independente para os checks de conteúdo, ou uma decisão arquitetural
  documentada para o domínio.
- 3/3 execuções: **NOT VERIFIED**; as duas runs executadas não satisfazem o
  parent.
- O `--cap content`/`general`/`coding` completou o parent, mas não ativou
  delegação; não é usado como prova.
- Próximo passo: adicionar uma verificação independente de conteúdo (origem
  distinta do check de validação), sem baixar a profundidade, e repetir três
  workspaces.
