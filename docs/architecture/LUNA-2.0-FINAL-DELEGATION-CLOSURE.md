# LUNA 2.0 — Final delegation closure

**Data:** 2026-11-08
**Branch:** `evolution/luna2-final-reliability`
**Base:** `6cc409e170782364954003411824b9d89eb0849b`
**HEAD de código/testes:** `715db75f60f5114a753024b5c65e949e8755e589`
**Modelo:** `qwen3.6:35b-a3b`, digest
`096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47`,
Q4_K_M.

## 1. Veredicto

**Gate de delegação: VERIFIED em 3/3 execuções.**
**Gate STRICT: VERIFIED.**
**Gate ArtifactStore/integridade: PARTIALLY VERIFIED** (TOCTOU adversarial não coberto).
**Gate de revisão independente: NOT VERIFIED.**
**Suite integral: FAILED por ambiente externo, exit 1.**

Resultado global: **PARTIALLY VERIFIED**. Não é declarado PASS integral porque
a suíte canónica não terminou com exit 0 e não houve revisão independente.

## 2. STRICT

O contrato em `verification.verify_criterion()` exige, em HIGH:

- um caminho directo de evidência;
- `independent_paths >= 2`, com raízes de origem distintas.

Foram implementados:

### Caminho A

`validation.content_checks` lê o workspace e produz
`check:conteudo:<target>#<rule>`, com SHA observado.

### Caminho B

`validation.artifact_content_evidence()` lê a cópia selada no ArtifactStore,
exige que o SHA do artefacto corresponda ao `ref` do check A e produz
`artifact-conteudo:<target>#<rule>`.

Nas três execuções positivas, todos os critérios de conteúdo ficaram
`VERIFIED` com `independent_paths=2`.

## 3. Parser de referências

`executive.reference_requirements()` reconhece a obrigação
«summary.md deve conter literalmente os nomes ...» e gera
`has_text:report_a_md+has_text:report_b_md+has_text:report_c_md`.

O runtime agora fica FAILED/INCOMPLETE se o summary não contiver as três
referências. O teste `TestReferenceObligation` cobre o parser.

## 4. Prova negativa

Foi executada uma tarefa com a mesma estrutura, mas o modelo escreveu
`summary.md` sem as referências. Resultado:

- parent `FAILED` (validação de conteúdo);
- oráculo `ok: false`;
- subtarefas executadas e verificadas, mas agregação global rejeitada;
- nenhum falso COMPLETED.

Ficheiro de evidência: `negative/`.

## 5. Provas positivas 3/3

Todas no HEAD final, workspaces independentes, mesma configuração:

| Run | Task ID | Passos | Parent | Oráculo |
|---|---|---:|---|---|
| 1 | `f2225179cfa7` | 4 | COMPLETED | OK |
| 2 | `2ff873a3022d` | 4 | COMPLETED | OK |
| 3 | `f5a0c1cb45a9` | 4 | COMPLETED | OK |

Cada execução:

- decidiu delegar (`independent_branches`);
- criou três folhas independentes e uma agregadora;
- executou uma escrita por folha;
- fechou os contentores por conteúdo;
- produziu `summary.md` com `total=66`, `proof=independent` e as três
  referências;
- manteve `independent_paths=2` em todos os critérios de conteúdo;
- passou o oráculo externo.

## 6. Testes

- delegação, hierarquia, DOCS, M29, strict, team (sem teste real):
  **441 passed, 1 deselected, 145 subtests**;
- autorização, recovery, human-only, P1:
  **116 passed, 16 subtests**;
- strict específico: **3 passed**.

## 7. Suite integral

```bash
AI_KNOWLEDGE_PLANE=0 python3 -m pytest -q
```

Resultado: **8768 passed, 6 failed, 96 skipped, 3473 subtests, exit 1,
593,18 s**.

Falhas:

- `test_embeddings_5b5_task4_live_metadata` (BGE/Ollama);
- `test_knowledge_plane_5b_reliability` (Qdrant parado);
- `test_rag_services_contract` (3, cache/impressões fastembed);
- `TestRealMultiAgentEndToEnd` (`cy4k:latest` ausente).

A suite não foi declarada PASS.

## 8. Git

- Base: `6cc409e170782364954003411824b9d89eb0849b`
- `8e9303b`: segundo caminho STRICT;
- `715db75`: contexto da agregadora restrito a summary/referências;
- documentação/evidência no HEAD final posterior.

Sem push, merge, rebase, cherry-pick ou deploy.

## 9. Segurança e limites

- Apenas `SAFE_WRITE` em workspaces temporários.
- `AI_KNOWLEDGE_PLANE=0`; Qdrant parado.
- `hierarchy`/`verification` sem I/O; leitura confinada em validation/store.
- SHA do ArtifactStore comparado com o `ref` do check A.
- TOCTOU entre as duas leituras não foi demonstrado adversarialmente.
- `scope_id` vazio por ausência de `--authorize`.
- Revisão independente: **NOT VERIFIED** (provider indisponível).
- LOW conhecidos mantêm-se.

## 10. Conclusão

A delegação real, o contrato STRICT, a agregação parent e a rejeição do
summary incompleto estão demonstrados em 3/3 execuções no HEAD final.
A qualificação global fica **PARTIALLY VERIFIED** por:

1. suíte canónica com exit 1 por dependências externas;
2. ausência de revisão independente;
3. TOCTOU adversarial não testado.

Não criar Phase 8.
