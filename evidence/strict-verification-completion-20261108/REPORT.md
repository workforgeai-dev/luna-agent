# LUNA 2.0 — Strict verification completion

**Data:** 2026-11-08
**Branch:** `evolution/luna2-final-reliability`
**Base:** `6cc409e170782364954003411824b9d89eb0849b`
**Commit de código/testes:** `8e9303b5855cfc9e45d43221b7601a58654707a7`
**Âmbito:** segundo caminho independente para STRICT, evidência de conteúdo e prova live.

## 1. Veredicto

| Dimensão | Resultado |
|---|---|
| Semântica STRICT | **VERIFIED** |
| Dois caminhos independentes | **VERIFIED** |
| Proveniência e integridade | **PARTIALLY VERIFIED** |
| Fecho de SUBGOAL | **VERIFIED** |
| Agregação parent | **PARTIALLY VERIFIED** |
| Parent COMPLETED | **PARTIALLY VERIFIED** (2 runs de 3) |
| Oráculo independente | **PARTIALLY VERIFIED** (2/3) |
| Repetibilidade 3/3 | **NOT VERIFIED** |
| Suite integral | **FAILED por ambiente externo** |
| Revisão independente | **NOT VERIFIED** |

A missão não foi declarada concluída: a terceira execução ficou COMPLETED no
runtime, mas falhou o oráculo por referências ausentes no `summary.md`.

## 2. Semântica STRICT identificada

`verification.verify_criterion()` exige, em profundidade HIGH:

- um caminho directo de evidência para o critério;
- `independent_paths >= 2` (raízes de origem distintas), salvo uma comparação
  específica de fonte já existente.

O critério `conteúdo de X satisfaz [regra]` tinha apenas
`check:conteudo:X#regra`; o check de `validation` lê o workspace e produz uma
única raiz. O segundo caminho não existia. O resultado era `PARTIAL`, e o
parent ficava `INCOMPLETE`.

## 3. Arquitetura dos dois caminhos

### Caminho A — check de validação

`validation.content_checks` lê o ficheiro do workspace, aplica
`content_rule_result` e emite `check:conteudo:<target>#<rule>`, com `ref` do
SHA observado.

### Caminho B — cópia registada no ArtifactStore

`validation.artifact_content_evidence()`:

1. obtém a obrigação de `executive.content_obligations()`;
2. exige um check A aprovado com `ref`;
3. localiza o artefacto da task pelo nome;
4. exige que o SHA do ArtifactStore comece pelo `ref` (mesma versão);
5. lê a cópia selada pelo `ArtifactStore.path_of()`;
6. aplica a mesma regra determinística;
7. emite `artifact-conteudo:<target>#<rule>` com `independence=SEPARATE`.

`verification._classify_criterion` aceita essa origem como segundo caminho
directo. `verification.gather_evidence` chama o produtor de validation; não faz
I/O nem importa `pathlib`/`os`.

### Fail-closed

O segundo caminho não é criado se faltar o check A, o `ref`, o artefacto, a
cópia ou se o SHA divergir. Uma versão diferente, artefacto ausente ou
resultado `None` mantém o critério não verificado.

## 4. Causa raiz das runs anteriores

As runs `eff0841affc9` e `c0cddd049758` tinham apenas `check:conteudo`, com
`independent_paths=1`, e por isso `PARTIAL`/HIGH. A correção acrescenta o
caminho B; a run live seguinte mostrou
`independent_paths=2` e passou a `VERIFIED`.

## 5. Execuções live

Modelo `qwen3.6:35b-a3b`, digest
`096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47`,
Q4_K_M. Domínio DOCS, STRICT, três folhas independentes, `summary` dependente.

| Run | Task | Parent | Oráculo | Resultado |
|---|---|---|---|---|
| 1 | `12e80a8c2db4` | COMPLETED | OK | aprovada |
| 2 | `518b9f0c9b8b` | COMPLETED | OK | aprovada |
| 3 | `13766bdaec1d` | COMPLETED | FALHOU refs | rejeitada |

Cada execução fez 4 passos, uma escrita por folha. As runs 1 e 2 têm as três
folhas e a agregadora COMPLETED/verificadas, contentores fechados e os dois
caminhos STRICT (`independent_paths=2`) para todos os critérios de conteúdo.

A run 3 teve `summary.md` sem `report_a.md`, `report_b.md` e `report_c.md`.
O runtime ainda não exigia as referências; o parser foi corrigido depois, mas
a run 3 não foi repetida no HEAD final porque a sessão AICO ocupou o modelo.

## 6. Referências e parser

`executive.reference_requirements()` reconhece:

`<ficheiro> deve conter literalmente os nomes a.md, b.md e c.md`

e produz uma obrigação composta
`has_text:a_md+has_text:b_md+has_text:c_md`. O teste
`TestReferenceObligation` verifica a regra. Isto impede que um `summary.md`
sem referências passe apenas por conter `total=66 proof=independent`.

## 7. Testes

- foco delegação/hierarquia/team/documentos/M29/strict: **441 passed, 1
  deselected, 145 subtests**;
- segurança/recovery/P1: **116 passed, 16 subtests**;
- regressões strict específicas: **3 passed**.

## 8. Suite integral

```bash
AI_KNOWLEDGE_PLANE=0 python3 -m pytest -q
```

Resultado: **8764 passed, 10 failed, 96 skipped, 3473 subtests, exit 1,
1078,97 s**.

Falhas externas/ambiente:

- embeddings live BGE/Ollama;
- knowledge plane Qdrant parado;
- P1-C job egress (2, supervisor/carga);
- RAG services contract (3, cache fastembed);
- SQLi QA (2, limites de tempo);
- team real com `cy4k:latest` ausente.

Não foi declarado PASS.

## 9. Git

- Base: `6cc409e170782364954003411824b9d89eb0849b`
- Código/testes: `8e9303b5855cfc9e45d43221b7601a58654707a7`
- HEAD final: consultar `git rev-parse HEAD` (documentação posterior)
- Sem push/merge/rebase/deploy.

## 10. Ficheiros alterados

- `agent/executive.py`
- `agent/team.py`
- `agent/validation.py`
- `agent/verification.py`
- `tests/test_strict_independent_evidence.py`
- documentação e evidência.

## 11. Segurança e riscos

- Sem shell/Python/`run`/`--yes`/`human_only` nas runs.
- Caminhos relativos confinados; o ArtifactStore usa o seu `_confine`.
- SHA do artefacto comparado com o `ref` do check; divergência não conta.
- `hierarchy` e `verification` continuam sem I/O.
- `scope_id` vazio (sem `--authorize`); não é autorização explícita.
- LOW conhecidos mantêm-se.
- Revisão independente: **NOT VERIFIED** por indisponibilidade do provider.

## 12. Limitações

- 3/3: **NOT VERIFIED**; 2/3 aprovadas e 1 rejeitada pelo oráculo.
- Parent COMPLETED na run 3 era falso para o critério de referências; o parser
  agora o impede, mas não houve nova run no HEAD final.
- Suite integral não verde por ambiente.
- TOCTOU: o segundo caminho compara o SHA do ArtifactStore com o `ref` do
  check, mas não foi feito um teste de substituição entre a leitura A e B.

## 13. Próximo passo

Repetir três execuções no HEAD final com o parser de referências e o segundo
caminho, aceitando apenas parent COMPLETED + oráculo aprovado. Não reduzir
STRICT nem aumentar budget.
