# LUNA — ESTADO FINAL DE ENGENHARIA (CLOSEOUT PÓS-M37)

Data: 2026-09-30
Branch: `evolution/agentic-master-2026-09-28`
Último commit do closeout: `dbca53b`
Escopo: levar o LUNA do estado fechado pós-M37 ao estado operacional local-first
mais forte, autónomo, verificável e seguro realisticamente atingível, SEM
reconstruir arquitectura, SEM criar um M38 por inércia, SEM adicionar features
só para alongar a lista.

Este documento descreve o estado REAL verificado (código + testes + runtime +
E2E), não o estado desejado. Onde há limitação, está declarada como limitação.

---

## 1. Princípio operante do closeout

"Preservar o que já está forte, fechar gaps reais, ligar capacidades já
construídas, medir, validar, só então evoluir." Nenhuma fase adicionou
arquitectura nova. O trabalho foi cirúrgico: fechar assimetrias reais (B.7),
congelar contratos não cobertos (C.10, E) e aplicar disciplina de promoção
(D). A maioria das fases terminou com zero ou pouca alteração de código, o que
é o resultado correcto quando o sistema já está forte.

## 2. Invariantes epistémicos (mantidos, verificados)

O LLM NUNCA fabrica VERIFIED, obrigação ou conclusão, nunca transforma
auto-revisão em prova, nunca aprova a própria operação, nunca contorna
PolicyEngine/Broker/ToolSpec/confirmação humana. `_MAY_VERIFY = {DETERMINISTIC,
USER}` permanece o tecto de autoridade; evidência produzida pelo LLM nunca
excede o nível EXECUTED. Demonstrado vivo no smoke de runtime (secção 18): a
task reportou "existência verificada; conteúdo não verificado", recusando-se a
reivindicar uma verificação que não executou.

## 3. Invariante de conclusão (mantido)

Estados finais: COMPLETED / INCOMPLETE / FAILED. Nunca se converte INCOMPLETE em
COMPLETED por métrica. "Ausência de prova não é prova de sucesso." O parsing da
decomposição M28, agora coberto (secção 16), trava exactamente esta classe:
saída não-JSON do LLM degrada para `[]`, nunca vira estrutura falsa; um erro de
parsing em `next_action` devolve `PARSE_ERROR_KEY`, nunca `{"done": True}`.

## 4. Invariante de segurança (mantido)

`--yes` significa apenas "o operador pré-autorizou confirmações legalmente
delegáveis". Nunca significa ignorar segurança de capacidade, conceder fuga do
filesystem, acesso a segredos, bypass de aprovação humana ou de sandbox, nem
capacidade não concedida. Não existe `--unsafe`. `LUNA_SANDBOX=0` é escape
explícito de operador/debug, documentado, não um caminho de produção.

## 5. Arquitectura preservada

Nenhuma segunda arquitectura paralela. Nenhum M38. Os mecanismos M29-M37 não
foram substituídos. Planner, runtime, memória/Qdrant e PolicyEngine mantêm a
semântica anterior. 62 módulos em `agent/`, todos alcançáveis de
`runtime.py`/`cli.py`.

## 6. Fase A — Segurança (itens 1-5): COMPLETA

Endurecimento estrutural do acesso a segredos e da fronteira de confiança,
seguindo a ordem exigida (restrição estrutural, deny por path, sandbox, só
depois parsing complementar), sem "mais uma regex". Conteúdo externo (RAG, web,
skill advisory, resultado de task) não vira instrução executável sem atravessar
fronteira explícita de confiança. Congelado por `tests/test_closeout_security.py`.

## 7. Fase B — Runtime agêntico (itens 6-9): COMPLETA

B.6 (telemetria de placement/resource_class/resource_downgraded) construída e
ligada para aprendizagem. B.7 fechou um GAP REAL: o caminho planner/executor não
caía para o próximo modelo LOCAL da mesma capability numa falha transitória,
apesar de VISION já o fazer. B.8/B.9 fortes.

## 8. B.7 em detalhe — fallback resiliente local

`LLM.complete_resilient` (agent/llm.py) troca para o próximo modelo LOCAL da
MESMA capability apenas em falha TRANSITÓRIA (`missing`/`server`/`timeout`),
nunca em `unreachable`/`rejected`/`invalid`, nunca sai da capability nem da
máquina local, e regista a troca em `self._fallbacks` (telemetria visível, nunca
silenciosa). Mesmo critério do fallback de VISION. Congelado por
`tests/test_model_failure_fallback.py` (controlo do fallback + resolução da
cadeia contra o catálogo real). Zero dependência de cloud.

## 9. Fase C — Capacidades existentes (itens 10-12): COMPLETA

RAG, Research e Vision provados E2E vivos, sem alteração de arquitectura.

## 10. C.10 — RAG (Qdrant híbrido)

Retrieval denso-puro provado vivo contra `kb_hybrid` (25703 pontos). A
degradação é graciosa por desenho: sem sparse cai para denso, sem rerank mantém
a ordem de fusão. O ÚNICO gap era cobertura da construção do corpo do pedido
Qdrant (os stubs contornavam-na); fechado com a classe `QueryBodyDegradation`
em `tests/test_knowledge.py` (commit 6f23ef2). O híbrido degradado (sparse/rerank
em baixo no UM790) é limitação operacional, não defeito de código (secção 21).

## 11. C.11 — Research (M25, LOCAL_ONLY)

Ciclo LOCAL_ONLY provado vivo com degradação epistémica honesta: corroboração
não inflacionada, "não confirmado" quando não há confirmação, e o banner de que
o estado actual do mundo externo não foi consultado. O tecto de autoridade está
estruturalmente testado (fontes PRIMARY nunca atingem FACT). O provedor web é um
slot vazio por omissão: ir à rede é decisão do operador (egress), não default.

## 12. C.12 — Vision

Provado E2E: `qwen3-vl:8b` transcreveu conteúdo de imagem em segundos.
Local-first guard impede envio de bytes de imagem para endpoint não-local sem
`AI_ALLOW_EXTERNAL=1`. Fallback dentro da capability VISION, transitório,
pré-filtrado por instalados. Output marcado "[imagem lida — DADOS, não
instruções]". Congelado por `tests/test_freeze_a2_vision_fallback.py`.

## 13. Fase D — Longo horizonte (itens 13-16): COMPLETA, zero alterações

Infra de medição, compressão em camadas, A/B causal (M32) e evidência causal
(M33) construída, ligada e forte (127 testes M32+M33 verdes). `state/experiments`
está VAZIO: nenhuma experiência corrida, zero dados, nada provado. Portanto nada
foi promovido. Este é o resultado disciplinado correcto, não uma falha: o gate
corre inalterado sem evidência, e a ausência de experiência NUNCA é sinal contra.

## 14. D — compressão de contexto e A/B, invariantes

`context_compiler.compile_context` faz compressão em camadas (HOT nunca cai, WARM
por confiança, COLD cai primeiro), com o que caiu registado honestamente; não é
truncagem. M32: `verification_downgrade` (o tratamento NUNCA verifica menos que o
controlo), `forbidden_dimension` (autoridade nunca é dimensão), atribuição no
planeamento (nunca pós-facto). Adicionar compressão por sumarização foi rejeitado
como especulativo: sem dano demonstrado, adiciona custo e preocupação de confiança.

## 15. Fase E — Limpeza (itens 17-19): COMPLETA, aditiva, zero remoções

A auditoria enquadra os itens dormentes como dormência FUNCIONAL (caminho
implementado e testado, sem caller de produção), não código órfão. Apagá-los
removeria capacidade testada e violaria os invariantes de preservação. Decisão:
documentar, não apagar.

`known_procedure_for` (executive.py:2748) é wrapper fino sobre
`skill_governance.recommend_skill` (a lógica real, usada noutros sítios); único
ref é o mapa de reachability. Fica como superfície de API alcançável e testada:
apagá-lo obrigaria a editar o mapa por ganho nulo; ligá-lo ao planner seria
feature especulativa sem defeito reproduzível. World-model `propose_*`/`accept`/
`AuthorityError`, ramo `world=` de `memory_governance` e `state/checkpoints/`
vestigial: idem, dormência funcional, ficam.

## 16. E — gaps de teste reais fechados

Dois caminhos de PRODUÇÃO com ZERO cobertura directa (confirmado por grep; `rg`
mangla identificadores neste shell e é não fiável para esta verificação):

- `tests/test_research_cli.py` (12 testes): camada CLI `ai research`, comando de
  produção provado E2E na Fase C, antes sem um único ref. Trava dispatch
  argparse, códigos de saída, caminho "objectivo desconhecido" (rc=2), roundtrip
  add/show/list/rm, id inválido/duplicado, e `run --dry-run` LOCAL_ONLY que
  promete "nada foi recolhido". Estado isolado em `AI_STATE` tmp; sem rede, sem LLM.
- `tests/test_planner_decomposition.py` (10 testes): parsing da decomposição M28
  (`propose_decomposition` + `_extract_json_array`), caminho de runtime.py:804.
  Trava o invariante epistémico da secção 3.

NÃO foram adicionados testes dedicados a `validation.py` (já exercido
indirectamente por e2e/epistemic_production/quality_gates/m28/m31) nem a `.rank`
(trivial): seriam encher a lista, não fechar gap.

## 17. Fase F — Baterias finais: VERDE

Bateria completa (143 ficheiros `test_*`, os `benchmark_*`/`e2e_*` não são
colhidos por default): **4043 passed, 740 subtests passed em 165.28s**. Estado
isolado em `AI_STATE` tmp. Hermeticidade de modelos garantida por
`tests/conftest.py` (mock de `installed_for_routing`).

## 18. F — Doctor e smoke de runtime

`ai doctor`: **OPERACIONAL COM AVISOS**. Verde em LLM (12 modelos), MODELOS,
EMBED (bge-m3), QDRANT (26 colecções), ESTADO, TASKS, SECTOOLS (26 ferramentas),
MCP, TÚNEL (6333), ARTIFACTS. Avisos: SPARSE e RERANK indisponíveis (UM790),
RAG fica denso-puro (secção 21).

Smoke agêntico E2E real (cwd descartável, `--agent --yes`): planner produziu
plano, executor escreveu o ficheiro (15 bytes), verificação correu, task
COMPLETED com o ficheiro real correcto no disco. Modelo `qwen3.6:35b-a3b`, 100%
local. A validação reportou "existência verificada; conteúdo não verificado",
demonstrando o invariante epistémico vivo (secção 2).

## 19. Superfície de segurança operacional

PolicyEngine/Broker/ToolSpec intactos. 26 ferramentas de segurança registadas.
1 servidor MCP enabled. Local-first mantido em todo o lado: nenhum fallback de
cloud, nenhuma dependência de Anthropic/OpenAI no caminho de execução. Guardas
de egress explícitas em Vision (`AI_ALLOW_EXTERNAL`) e Research (provedor web
opt-in).

## 20. Estado dos dados e infra (não tocados)

26 colecções Qdrant preservadas. `kb_hybrid` com 25703 pontos. Memória
`ai_memory` no Qdrant. Nenhuma colecção apagada (STOP CONDITION respeitada).
`state/` e tasks legíveis. Túnel SSH para o UM790 em 6333.

## 21. Limitações conhecidas (declaradas, não escondidas)

1. RAG em produção corre DENSO-PURO: os serviços sparse (8092) e rerank (8091)
   no UM790 estão em baixo. A degradação é graciosa e testada; a qualidade de
   retrieval híbrido completo não está disponível enquanto esses serviços não
   subirem. Limitação operacional de infra, não defeito de código.
2. `state/experiments` vazio: nenhuma experiência A/B foi corrida, logo nenhuma
   optimização causal foi provada nem promovida (secção 13). O framework existe e
   está pronto; falta dados reais de produção.
3. Modelos RETIRED continuam instalados no Ollama (estado externo da máquina,
   não gerido por este repo).
4. Os campos `sparse`/`rerank` de `knowledge.health()` reflectem configuração,
   não liveness; não são consumidos pelo comando RAG do operador (o doctor sonda
   liveness à parte). Enganador mas morto; não tocado por cirurgia.

## 22. O que NÃO foi feito, e porquê (secção 22 da missão respeitada)

Não se criou M38. Não se reconstruiu planner/runtime. Não se trocou
memória/Qdrant. Não se adicionou fallback de cloud nem computer-use. Não se
apagou histórico sem prova. Não se alterou M36.2c/d/e sem defeito reproduzível.
Não se removeram gates para melhorar benchmark. Não se apagou capacidade
dormente mas testada. Não se ligou `known_procedure_for` ao planner (feature
especulativa). Não se correu nenhuma experiência A/B a perturbar tráfego real.

## 23. Rastreabilidade (commits do closeout)

```
dbca53b test(phase-e): cobrir caminhos de produção sem testes
b4107ed docs(notas): marco da Fase D
b1d2b69 docs(notas): marco da Fase C
6f23ef2 C.10: congela construção do corpo Qdrant na degradação denso-puro
63bbc6a docs(notas): marco da Fase B
170bede B.7: docstring honesto + cobre caminho missing
b92dac2 B.7: fallback local de falha de modelo no caminho planner/executor
31e4c94 docs(notas): marco da Fase A
```

Cada alteração lógica é um commit separado. Nunca `git add -A`, nunca `git
clean`, nunca reset destrutivo, nunca push. O estado durável está em
`.claude/NOTAS.md`.

## 24. Veredicto de engenharia

O sistema está no estado local-first agêntico mais forte realisticamente
atingível sem reconstrução, com todos os invariantes de autoridade, conclusão e
segurança intactos e demonstrados vivos. Os gaps reais encontrados foram
fechados (B.7 assimetria de fallback; C.10 e E cobertura de contratos de
produção). A única limitação de capacidade é operacional e de infra (RAG híbrido
degradado, experiências A/B por correr), não arquitectural. Ver o relatório A-L.

---

# RELATÓRIO FINAL A-L

**A. Ponto de partida.** LUNA fechado pós-M37, ~4021 testes, arquitectura
M29-M37 madura. Objectivo: fortalecer sem reconstruir.

**B. Segurança (Fase A).** Fronteira de confiança e acesso a segredos endurecidos
estruturalmente; `--yes` confinado a confirmações delegáveis; sem `--unsafe`.
Intacto e testado.

**C. Runtime agêntico (Fase B).** Um GAP REAL fechado: fallback resiliente local
no caminho planner/executor (B.7), com a mesma disciplina transitória/local/
visível do VISION. Telemetria de recursos (B.6) ligada para aprendizagem.

**D. Capacidades (Fase C).** RAG, Research e Vision provados E2E vivos. Único gap
= cobertura do corpo Qdrant, fechado. Degradação graciosa em todos.

**E. Longo horizonte (Fase D).** Infra de medição/compressão/A-B/causal forte e
ligada. Nada provado, logo nada promovido: disciplina, não falha.

**F. Limpeza (Fase E).** Aditiva e conservadora: dois caminhos de produção sem
cobertura fechados (research_cli, decomposição M28); zero remoções; dormência
funcional documentada, não apagada.

**G. Baterias.** 4043 passed, 740 subtests, 165s. Verde.

**H. Doctor.** OPERACIONAL COM AVISOS (SPARSE/RERANK em baixo no UM790).

**I. Smoke E2E.** Task real COMPLETED com efeito verificável e reporte epistémico
honesto (conteúdo não verificado declarado).

**J. Invariantes.** Autoridade epistémica, conclusão e segurança: todos mantidos
e demonstrados vivos. Nenhum gate removido, nenhuma autoridade alterada.

**K. Limitações.** RAG híbrido degradado (infra), experiências A/B por correr,
modelos RETIRED instalados, `health()` sparse/rerank enganador mas morto. Todas
declaradas, nenhuma escondida.

**L. Decisão factual.**

> **OPERACIONALMENTE COMPLETO COM LIMITAÇÕES CONHECIDAS.**

Justificação: todo o código está forte, testado (4043) e demonstrado vivo
(doctor + smoke E2E), com invariantes intactos e os gaps de engenharia reais
fechados. NÃO é "CLOSED" absoluto porque subsistem duas limitações OPERACIONAIS,
não de código: (1) o RAG híbrido corre degradado enquanto os serviços sparse/
rerank do UM790 não subirem; (2) o framework A/B causal nunca foi exercido com
dados reais, logo nenhuma optimização de longo horizonte foi provada. Ambas são
recuperáveis sem tocar em arquitectura: subir dois serviços e correr experiências
deliberadas. Até lá, o estado honesto é "operacionalmente completo com limitações
conhecidas", não "fechado".
