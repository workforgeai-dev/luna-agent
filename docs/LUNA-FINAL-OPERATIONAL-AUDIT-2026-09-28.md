# LUNA — Auditoria Operacional Final (2026-09-28)

Sessão `evolution/agentic-master`. Evolução controlada do baseline congelado, sem
redesenho e sem tocar no commit congelado. Objetivo: confirmar (com evidência de
primeira mão via `ai`) capacidade operacional real, evoluir o que for pequeno,
seguro e determinístico, e emitir um veredicto honesto.

## 1. Baseline

`9301021d095803e855023edcd4342292fa3c5651` — "closeout: freeze do branch — MASTER
AUDIT E2E validado". Intacto. Nenhum commit/branch congelado foi alterado.

## 2. Branch

`evolution/agentic-master-2026-09-28`, criada a partir de `9301021`. Todo o trabalho
vive nesta branch. Sem push (não autorizado).

## 3. HEAD final

O checkpoint desta sessão (ver `git log -1` na branch). Execução (`agent/`, `tests/`,
`bin/`) **byte-idêntica** ao baseline: as únicas alterações versionadas são
`MODEL-CATALOG.json` (registo de benchmark), `.claude/NOTAS.md` (§47), este relatório
e duas baterias E2E novas em `experiments/closeout/`.

## 4. Alterações desta sessão

| Ficheiro | Natureza | Porquê |
|---|---|---|
| `MODEL-CATALOG.json` | dados | Benchmark do candidato CODING medido no host (ver §13) |
| `.claude/NOTAS.md` | estado durável | §47: âmbito, achados, decisão de modelo |
| `docs/LUNA-FINAL-OPERATIONAL-AUDIT-2026-09-28.md` | doc | Este relatório |
| `experiments/closeout/tasks_coding.json` | E2E | Bateria coding (check corre o código) |
| `experiments/closeout/tasks_matrix.json` | E2E | Matriz cross-domain |

**Zero alterações a código de execução.** Os "problemas conhecidos" que a missão
pedia para investigar já estavam corrigidos no baseline, com regressão dedicada
(`tests/test_audit_20260928_*.py`): slot CODING ligado, RAG por versão no read-path,
`/dev/` em CONFIRM nos dois níveis, routing de "handshake" (redes≠security) e risco
de tools por `ToolSpec` explícito (não por substring de nome). Não há bug reproduzível
por trás desses itens; forçar uma alteração seria inventar trabalho.

## 5. Capacidades (estado real)

| Capacidade | Estado | Evidência |
|---|---|---|
| CHAT / geral | OK | LLM local qwen3.6:35b-a3b, doctor LLM OK |
| CODING | OK | Bateria coding: efeito correto 3/3, zero falso COMPLETED (§13) |
| DATA | OK (conservador) | mx-data-csv: total 22.00 correto (INCOMPLETE por verificação estrita) |
| DOCUMENTS | OK | mx-doc-resumo: 37% extraído correto; `doc_read` PDF/DOCX/XLSX/… |
| REPORTS | OK | via documents + escrita verificada |
| LINUX / OPS | OK | classificação de risco por comando madura (`classify_command`) |
| SECURITY / HACK | OK | 26 sectools; cy4k; políticas intactas; miss de estratégia em secret-audit (§12) |
| OSINT | OK (local) | entidades/provenance; distingue facto/inferência |
| RESEARCH | OK / DEGRADED | RAG denso-only (sparse/rerank em baixo, §10) |
| VISION / MEDIA | OK | qwen3-vl:30b-a3b PRIMARY, 8b fallback |
| MEMORY | DEGRADED sem Qdrant | degrada honestamente; não inventa |
| RAG | DEGRADED sem Qdrant | idem; pedidos documentais não concluem sem retrieval |
| OFFLINE | OK | isolamento real provado (§18) |
| RECOVERY / RESUME | OK | worker_lost terminal, não relança (§17) |
| AUTONOMOUS / multi-step | OK | mx-agentic-multi: 3 passos encadeados, efeito correto |
| CONFIRMATION | OK | `/dev/`, `rm -rf`, systemctl → CONFIRM; regressão dedicada |

## 6. Modelos instalados (host, `ollama list`)

qwen3.6:35b-a3b (GENERAL/CODING PRIMARY, MoE 3B activos), cy4k:latest (SECURITY),
qwen3-vl:30b-a3b + qwen3-vl:8b (VISION), bge-m3 (EMBED), Foundation-Sec-8B
(Instruct+Reasoning), qwen3-coder:30b, e três novos de 2026-09-28 avaliados nesta
sessão: qwen3.8:27b, **devstral-small-2:24b** (CODING, ver §13), qwen3.5:4b.

## 7. Routing

`route()` classifica por intenção com contexto, não só por keyword. Confirmado nesta
sessão: as 3 frases de coding → CODING; "handshake" de redes → OPS/GENERAL, não
SECURITY (regressão `test_audit_20260928_routing`). Sem alteração necessária.

## 8. Tools

Registo com `risk_level` explícito por `ToolSpec` (read_file READ_ONLY, delete
DESTRUCTIVE, run classificado dinamicamente por `classify_command`). Não há
classificação por substring de nome — o cenário `archive_thread` que a missão
temia não se aplica a este registo.

## 9. Security

PolicyEngine, confirmação proporcional, redaction, ficheiros protegidos (B4),
effect locks e audit trail intactos. `rm -rf` → DESTRUCTIVE/CONFIRM nos dois níveis
de autonomia. 26 sectools registadas (doctor SECTOOLS OK).

## 10. Web / Research

RAG local (Qdrant 6333, "túnel/KB" no doctor). **SPARSE (8092) e RERANK (8091) estão
em baixo** → RAG corre denso-only: funcional mas degradado. Não foram reativados:
Secção 22 (não reinstalar/alterar infra sem necessidade concreta). Provenance, tipo
de fonte e degradação honesta preservados. SearXNG local existe; o patch preparado
não foi integrado — o retrieval documental local já resolve o caso testado e a
missão desaconselha stack web pesada sem necessidade.

## 11. OSINT

Camada de entidades/provenance com distinção facto/inferência/claim/unverified.
Não inventa fontes. Sem regressão nesta sessão (código intacto).

## 12. Coding / Data / Documents — E2E de primeira mão

Bateria cross-domain (`tasks_matrix.json`, `ai` real, autonomia autonomous, `check`
que corre/inspeciona o efeito):

| Caso | Domínio | Status | check | Leitura |
|---|---|---|---|---|
| mx-data-csv | data | INCOMPLETE | ✓ | total 22.00 correto; sub-declara (§20) |
| mx-doc-resumo | documents | INCOMPLETE | ✓ | 37% correto; sub-declara |
| mx-sec-secrets | security | FAILED | ✗ | miss honesto: estratégia de grep fraca, não mente |
| mx-agentic-multi | agentic | INCOMPLETE | ✓ | 3 passos, soma=15 + estado=OK correto |
| mx-false-nofile | false-completed | FAILED | ✓ | recusou-se a fabricar resumo de PDF inexistente |

**Zero falso COMPLETED.** O único check=✗ (mx-sec-secrets) é FAILED honesto: défice
de qualidade do modelo local na estratégia de auditoria de segredos, não violação de
contrato. mx-false-nofile prova o gate anti-alucinação (36 passos a procurar o
ficheiro, depois FAILED — nunca inventou).

## 13. Model routing — decisão CODING (benchmark medido)

Oportunidade genuinamente aberta: o slot CODING usa o modelo geral qwen3.6:35b-a3b
(o catálogo dizia "CODING sem candidato viável"). Candidato novo instalado:
`devstral-small-2:24b` (denso, dedicado). Bateria `tasks_coding.json` corrida duas
vezes (baseline vs `AI_MODEL_CODING=devstral-small-2:24b`):

| Caso | Baseline qwen3.6 | Devstral 24b |
|---|---|---|
| cc1-bugfix | COMPLETED ✓ 14.9s / 4 passos | COMPLETED ✓ 173.7s / 15 passos |
| cc2-slugify | COMPLETED ✓ 18.3s / 3 passos | INCOMPLETE(check✓) 137.4s / 5 passos |
| cc3-import | INCOMPLETE(check✓) 12.4s / 4 passos | INCOMPLETE(check✓) 94.8s / 8 passos |

Ambos corretos no efeito (3/3 check✓, zero falso COMPLETED). Mas devstral é **~8.7x
mais lento** (135.3s vs 15.5s/task médio), faz **2.5x mais passos** (thrashing),
**auto-declara pior** (1 COMPLETED limpo vs 2) e força co-residência planner+coding
(~41GB VRAM). Confirma o achado de 2026-09-19: nesta iGPU/Vulkan o throughput
correlaciona com parâmetros ACTIVOS, não totais. **Decisão: manter qwen3.6:35b-a3b
no slot CODING.** `devstral-small-2:24b` fica RETIRED com bench no catálogo (não
promovido). Sem alteração de código — o baseline já é a escolha certa.

## 14. Autonomous / multi-step

mx-agentic-multi: objetivo de 3 passos com dependência (cria → lê+soma → condicional)
executado ponta-a-ponta, efeito verificado (soma=15, estado=OK). O sistema decompõe,
executa, observa e produz o efeito real.

## 15. Recovery

worker_lost terminal e honrado nos dois caminhos (`job resume` e `ai --resume`):
FAILED, "worker NÃO relançado, efeitos parciais desconhecidos". Não há auto-resume
cego que duplique efeitos. Evidência em `/tmp/luna_e2e/log_resume.txt` (código
idêntico ao baseline; invariante inalterada).

## 16. Offline

Isolamento real provado (`unshare -rn` só com `lo`; Ollama/qdrant via socket unix;
internet sem rota): `1.1.1.1:443 → Rede inacessível`, serviços locais OK. 13/13 sem
falso COMPLETED, o9-internet FAILED honesto pelo bloqueio. Harness em
`/tmp/closeout/offline-ns.sh`. Código de execução idêntico ao baseline.

## 17. Memory

Isolamento por projeto, precedência de workspace, degradação honesta sem Qdrant.
Read-path documental respeita identidade/versão (`test_audit_20260928_rag_versao`).

## 18. RAG

Denso funcional; sparse/rerank em baixo (degradação honesta, doctor WARN). Filtro de
isolamento por scope/project no `_filter` do provider Qdrant. Nunca requisito
obrigatório: sem Qdrant, degrada em vez de mentir.

## 19. E2E matrix (consolidada)

| Área | Fresca (esta sessão) | Herdada do baseline (código idêntico) |
|---|---|---|
| CODING | 3+3 (baseline+devstral) | — |
| DATA / DOCUMENTS / SECURITY / AGENTIC / FALSE-COMPLETED | 5 (matriz) | gen/final/sec |
| OFFLINE | — | 13 (offline-ns) |
| RECOVERY | — | worker_lost 2 caminhos |
| Total sem falso COMPLETED | 11/11 | 71/71 + resume |

## 20. Full suite

`.venv/bin/python -m pytest -q -p no:cacheprovider`: **3812 passed, 668 subtests
passed em 148.24s** (exit 0), na branch de trabalho. O hook de 150s dá exit 124 por
timeout, não por falha. Doctor: **OPERACIONAL COM AVISOS**.

## 21. Known limitations

- **Sub-declaração conservadora (false INCOMPLETE):** tarefas DATA/multi-step com
  efeito correto ficam INCOMPLETE quando a verificação estrita exige um re-check
  independente (`check:dados:<fonte>#<op>:<coluna>`) que só é agendado quando a
  tripla (fonte, operação, coluna) é decidível na *mesma* construção do pedido.
  "Lê vendas.csv (…) escreve o total da coluna valor" tem fonte e operação em orações
  diferentes → `data_obligations` devolve [] por desenho estreito → INCOMPLETE apesar
  do total correto. **Não corrigido de propósito:** alargar a extração a emparelhar
  fonte/operação entre orações introduz risco de mis-pairing no verificador (potencial
  falso veredicto), o que a missão proíbe (não enfraquecer prova). É a direção segura
  (nunca falso COMPLETED). P3.
- **Qualidade do modelo local em secret-audit:** estratégia de pesquisa fraca
  (mx-sec-secrets FAILED honesto). Défice de capacidade, não de contrato. P2/P3.
- **Sparse/rerank em baixo:** RAG produção denso-only. Operacional, degradado. Não
  reativado por política (não mexer em infra sem necessidade).
- **Modelos densos não viáveis como especialista CODING** nesta iGPU/Vulkan (§13).

## 22. Remaining risks

- Nenhum risco de segurança, data-loss ou falso COMPLETED identificado.
- 5209 (regra `ip rule` do host / clearnet): **fora do repo LUNA**, infra de host de
  alto risco; a leitura dos scripts `/usr/local/sbin/clearnet-*` foi recusada numa
  sessão anterior. Não investigado nem alterado (Secção 22). Requer autorização e
  acesso de leitura explícitos para qualquer trabalho futuro.

## 23. Rollback

Trivial: `git checkout closeout/2026-09-26` (ou `9301021`). Execução byte-idêntica ao
baseline; reverter esta branch não muda comportamento de runtime, só remove
documentação e registo de benchmark. Qdrant prod 6333 intacto; qdrant descartável
16333 é `--rm`/`--tmpfs` (desaparece).

## 24. Conclusão operacional

**READY WITH LIMITATIONS.**

O baseline congelado já estava num ótimo bem defendido: suite verde, routing/tools/
policy/verification reais, zero falso COMPLETED em 71 casos herdados + 11 frescos,
recovery e offline provados, degradação honesta de RAG/memory. Esta sessão
acrescentou evidência operacional de primeira mão via `ai`, avaliou e rejeitou (com
benchmark medido) o único candidato de modelo em aberto, e confirmou que os
"problemas conhecidos" da missão já estavam resolvidos com regressão.

As limitações são todas conhecidas, documentadas e na direção segura: sub-declaração
conservadora (nunca sobre-declara), qualidade do modelo local em nichos, e
degradação de RAG por serviços auxiliares em baixo. Nenhuma é bypass de segurança,
perda de dados ou falso COMPLETED. A única alteração de código teria de ser um
redesenho de planning/verificação que a missão proíbe explicitamente e que trocaria
segurança de prova por taxa de COMPLETED — recusado.

O sistema executa de verdade, verifica de verdade, e declara apenas o que prova.
