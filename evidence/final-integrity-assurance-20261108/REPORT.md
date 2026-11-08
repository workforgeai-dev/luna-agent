# Final integrity assurance — LUNA 2.0 delegation core

## A. Veredicto executivo

**PARTIALLY VERIFIED.**

A lacuna TOCTOU foi fechada no âmbito testado: o caminho B exige que o
workspace e a cópia selada continuem a corresponder ao SHA do caminho A, e
rejeita artefactos de outra task. A revisão independente encontrou e confirmou
a correção de um MEDIUM (alvos em subpasta). Não há findings CRITICAL, HIGH ou
MEDIUM abertos no diff revisto.

O resultado global não é PASS porque:

- a suite canónica terminou com exit code 1 (11 falhas; cinco ambientais,
  cinco transientes sob carga e uma E2E real não determinada);
- a prova live 3/3 histórica é do HEAD `8d7b6f5`, não foi repetida no HEAD
  final por o modelo estar ocupado por AICO;
- a revisão independente cobriu o diff e testes TOCTOU, não todos os
  subsistemas do núcleo.

## B. Resultados por dimensão

| Dimensão | Estado | Evidência |
|---|---|---|
| TOCTOU | VERIFIED no âmbito testado | 12 testes; `logs/toctou-adversarial2.log`; residual não atómico documentado |
| ArtifactStore | VERIFIED no âmbito testado | SHA dos bytes e do workspace; task_id; substituição de cópia rejeitada |
| Proveniência | VERIFIED (runtime); PARTIALLY (oráculo externo) | task_id + ref + SHA; oráculo externo sem vínculo formal ao Task ID |
| Identidade das execuções | PARTIALLY VERIFIED | 3/3 histórico com IDs distintos; sem nova prova live no HEAD final |
| Delegação STRICT | VERIFIED no histórico + testes | 3/3 em `8d7b6f5`; 2 caminhos; 12 testes STRICT/TOCTOU |
| Revisão independente | VERIFIED (diff); PARTIALLY (núcleo) | Subagente read-only; MEDIUM corrigido; LOW residual |
| Suite canónica | FAILED | Exit 1; ver secção E |
| Segurança | PARTIALLY VERIFIED | Sem segredos; gates não enfraquecidos; S314 herdado; autorização fora do diff |

## C. Causas raiz

### TOCTOU entre A e B

O caminho B confiava no `ref` produzido pelo caminho A e no SHA do índice do
`ArtifactStore`, mas não relia o workspace nem recalculava o SHA dos bytes da
cópia. Um ficheiro alterado depois do check A podia manter uma evidência B
válida sobre os bytes antigos.

Correção mínima em `agent/validation.py`:

- resolver o alvo com `_localizar_alvo`, a mesma resolução do caminho A;
- recalcular o SHA do workspace antes e depois da leitura da cópia;
- recalcular o SHA dos bytes lidos da cópia;
- rejeitar artefactos com `task_id` diferente.

### Regressão de subpasta

A primeira versão da correção lia apenas `working_directory/target`, enquanto o
caminho A procurava o basename em subpastas. A revisão independente demonstrou
que `out/report_a.md` perdia o caminho B. Corrigido no commit `8ef4c7e`; o teste
`TestStrictSubpasta` passou a falhar antes e passar depois.

### Suite

Cinco falhas têm causa ambiental demonstrada: `bge-m3` ausente, Qdrant parado e
cache fastembed BM25 incompleta. Duas falhas P1C e três de `test_sqli_qa`
passaram isoladamente e são transientes de carga, mas continuam a contar como
falhas da suite. A última é o E2E real de equipa: a equipa correu, mas
`messages` veio vazio; a causa não foi determinada sem modelo livre. Ver
`SUITE_DIAGNOSIS.md`.

## D. Git

- Branch: `evolution/luna2-final-reliability`
- Base: `6cc409e170782364954003411824b9d89eb0849b`
- HEAD inicial: `8d7b6f5b8a4f0cb9e1afcce66383d9ad2230fef5`
- HEAD após correções de código: `8ef4c7e6925349fc3c3e1fb4c003903c5e66be5b`
- HEAD após testes adversariais: `7009e425d08969f462ea4e03a6189beffd9de7ea`
- Commits:
  - `3adeb2b` fix(luna2): reject stale strict content evidence
  - `8ef4c7e` fix(luna2): preserve strict evidence for nested targets
  - `05f18dc` test(luna2): cover strict TOCTOU adversarial cases
  - `7009e42` test(luna2): cover symlink retarget in strict evidence
- Ficheiros de código/teste alterados: `agent/validation.py`,
  `tests/test_strict_independent_evidence.py`.
- Worktree antes do commit de evidências: apenas a nova pasta de evidência
  untracked; sem alterações preexistentes de outros trabalhos.
- Sem push, merge, rebase, cherry-pick ou deploy.

## E. Testes

### Suite canónica

Comando:

```
AI_KNOWLEDGE_PLANE=0 python3 -m pytest -q
```

Resultado final: **FAILED**, exit code 1:
`11 failed, 8768 passed, 96 skipped, 3473 subtests passed`, 1106.44 s
(0:18:26), com AICO ativo. Ver `SUITE-DIAGNOSIS.md`.

### Focada

```
python -m pytest -q tests/test_l5_delegation.py tests/test_m28_hierarchy.py \
  tests/test_doc_summary.py tests/test_m29_verification.py \
  tests/test_strict_independent_evidence.py tests/test_team.py \
  -k 'not test_real_user_task_runs_through_full_team_pipeline'
```

`449 passed, 1 deselected, 145 subtests passed`, exit 0, 12.78 s.

### Segurança/recovery/P1

`116 passed, 16 subtests passed`, exit 0, 14.02 s.

### TOCTOU

`12 passed`, exit 0, 0.55 s; `logs/toctou-adversarial2.log`.

## F. Segurança

Findings:

- MEDIUM (revisão independente): alvo em subpasta perdia o caminho B —
  **corrigido e re-testado**.
- LOW: `ref` é prefixo SHA-256 de 64 bits; adequado a corrupção acidental,
  não a colisão adversarial deliberada. Herdado.
- LOW: guard de `task_id` é ignorado se o campo estiver vazio; o fluxo real
  fornece sempre `task_id`. Índices legados são limitação.
- LOW: `_workspace_text` pode expandir metacaracteres glob para nomes exóticos;
  confinado ao workspace, sem impacto de segurança demonstrável. Não foi
  alterado para evitar reabrir o contrato de `_localizar_alvo` nesta missão.
- INFORMATIONAL: regras de conteúdo dependentes de fonte podem não ter caminho
  B; ficam PARTIAL, não falso VERIFIED.

Gates:

- `git diff --check`: sem erros.
- `ruff --select S`: 2 avisos S314 preexistentes em `agent/validation.py`
  (DOCX/XML); não introduzidos por esta missão.
- `trivy fs --scanners secret`: sem segredos nos ficheiros alterados e na
  evidência.
- Autorização, deny-by-default, isolamento e `AI_KNOWLEDGE_PLANE=0` não foram
  enfraquecidos.
- AICO, D17, `/mnt/cofre`, Qdrant e coleções persistentes não foram tocados.
- Nenhum modelo foi descarregado, substituído ou carregado para estes testes.

## G. Evidências

Diretoria: `evidence/final-integrity-assurance-20261108/`.

- `BASELINE.md`
- `TOCTOU-TESTS.md`
- `PROVENANCE-AUDIT.md`
- `INDEPENDENT-REVIEW.md`
- `SUITE-DIAGNOSIS.md`
- `logs/` (suite, focada, segurança, TOCTOU, trivy, ruff)
- `SHA256SUMS`

Artefactos históricos não foram reescritos. Hash do oráculo positivo
`7585abf...` é o hash do output JSON determinístico, não do código; os três
runs têm Task IDs distintos e o oráculo externo não está vinculado ao Task ID.

## H. Limitações

- Sem prova live 3/3 nova no HEAD final; a prova histórica é de `8d7b6f5`.
- Suite canónica em exit 1; não é PASS.
- E2E de equipa não reproduzido isoladamente; causa não determinada.
- P1C e SQLi falharam sob carga e passaram isoladamente; a suite não foi
  repetida sem AICO, pelo que não há uma execução canónica limpa.
- Atomicidade TOCTOU não é universal; writers externos após o último recheck
  não são bloqueados, apenas uma alteração posterior é detetável na leitura
  seguinte.
- Revisão independente do diff não equivale a auditoria completa de todo o
  núcleo de delegação.
- `ref` de 64 bits, `args_sha`/fingerprint, amplitude de `--yes` e herança de
  autoridade dos especialistas continuam riscos LOW pré-existentes.

## I. Próximo passo prioritário

Repetir a prova live 3/3 no HEAD final e o E2E de equipa num Ollama sem sessão
AICO concorrente; se o E2E continuar com `messages=[]`, tratar como defeito de
integração, não como ambiente. Só depois voltar a classificar a suite e a
maturidade operacional.
