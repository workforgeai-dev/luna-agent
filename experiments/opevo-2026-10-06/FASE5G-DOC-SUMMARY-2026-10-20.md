# Fase 5G — doc_summary: verificação de resumos ancorada na fonte (2026-10-20)

## A. Estado Git

- Branch: `wip/fase5-doc-summary`, worktree `/tmp/luna-f5g/wt`, criada a partir de `wip/fase5-filtro-csv` @ `a17b1e4` (Fase 5F). Cadeia 5B→5C→5D→5E→5F confirmada por ancestralidade.
- HEAD inicial: `a17b1e4`. Commits desta fase: testes de regressão; evidência+relatório. **Sem alteração funcional** (ver secção C/D: nenhum defeito a corrigir justifica mexer no código de produção).
- Intactas: `main` @ `8c406f5`, `wip/fase4-baseline`, `wip/fase4-bottleneck1`, `wip/fase5-ff-insufficient`, `wip/fase5-compara-txt`, `wip/fase5-oracle-isolation`, `wip/fase5-ops-disk-plan`, `wip/fase5-ops-disk-oracle`, `wip/fase5-filtro-csv`, `wip/sec-sqli-r4m`. Sem merge, rebase, cherry-pick nem push. `agent/sqli_qa.py`, C4b, `gate_completion`, `validate()` e a semântica de `None` não tocados. Untracked do checkout principal preservados por isolamento.

## B. Casos históricos

O pedido do caso (`bench.py:345`): «resume notas.md em exactamente 3 bullet points e guarda em resumo.md»; fonte `notas.md` = ata com 5 factos (migrar para PostgreSQL em novembro; orçamento 12 mil euros; Ana responsável; testes de carga a 3 de novembro; risco é downtime); oráculo do bench `lambda p,o: _bullets(resumo.md) == 3` (só conta 3 bullets).

**Não existe um conjunto de «4 falhas em 4 execuções» com causas distintas.** Cada corrida de 31 tarefas tem UM registo doc_summary (sempre na linha 22). Todas as corridas do baseline partilham o mesmo desfecho e a mesma causa: `real_ok=True`, `luna_ok=False`, `false_failure=True`, `status=INCOMPLETE`, `failure_class=VERIFICATION_GAP`. Registos examinados (hash = sha256 do ficheiro inteiro, intactos):

| registo | estado | causa |
|---|---|---|
| `bench-base-24e574c-full.jsonl:22` | INCOMPLETE | `failure_reason: critérios por provar: ['PARTIAL']` — critério de conteúdo PARTIAL |
| `bench-9137500-all.jsonl:22` | INCOMPLETE | idem |
| `bench-base.jsonl:22` | (schema pobre) | stdout «existência verificada; conteúdo não verificado» |
| `dsum-pre-*`, `pre-dsum-*`, `art-team` | gate derivado | «conteúdo derivado não verificado mecanicamente: resumo.md (de notas.md)» (código anterior a 2026-10-09, sem obrigação de conteúdo) |

No registo mais completo (`bench-base-24e574c-full.jsonl:22`): passos `read_file notas.md` + `write_file resumo.md` (3 linhas, 229B); resposta «Resumo guardado em resumo.md com 3 bullet points.»; quatro critérios, três VERIFIED (existência/estrutura) e **um PARTIAL**: `conteúdo de resumo.md satisfaz [exact_items:3+summary_of:notas.md]`, com TODAS as 4 evidências `ok=True` método DETERMINISTIC e o detalhe «exact_items:3: 3 item(ns)…; summary_of:notas.md: 3 linha(s) ancoradas na fonte». O gate lê o PARTIAL como «por provar» → INCOMPLETE.

**Respostas às perguntas de §2, para o caso-tipo:** (1) resultado pedido: resumo de notas.md em exactamente 3 bullets em resumo.md; (2) factos obrigatórios: nenhum facto é ENUMERADO — o único requisito concreto é a CONTAGEM (3 bullets); (3) o agente produziu um resumo de 3 bullets fiel e mais curto; (4) o resumo estava correto mas a fidelidade NÃO foi DEMONSTRÁVEL deterministicamente; (5) primeira regra a impedir conclusão: o limite de independência em `verification.verify_criterion` (não a régua de comprimento); (6) causa: falta de evidência INDEPENDENTE para a fidelidade, não a régua lexical, não falha do agente, não má associação fonte/resumo.

## C. Regra lexical — hipótese anterior REFUTADA

A análise anterior atribuiu o bloqueio à «regra de comprimento» (resumo não mais curto que a fonte). **Falso.**

A regra de comprimento vive em `executive._resumo_de` (regra 6): se o alvo tem `>=` palavras que a fonte devolve `None` «alvo não é mais curto do que a fonte (cópia?): sem veredicto». É conservadora e na direcção CERTA (recusa cópias, não resumos curtos) e **devolve `None`, nunca `False`** (não refuta). Empiricamente, sobre a `notas.md` real (40 palavras):

- resumo correto e curto (23 palavras) → `summary_of` devolve **True** («3 linhas ancoradas na fonte»). A régua de comprimento NEM dispara.
- quase-cópia (42 palavras) → `None` (comprimento).
- número trocado («20 mil») → `None` («número 20 não está na fonte»).
- contradição («migração cancelada») → `None` («inverte um facto»).

Ou seja, um resumo correto passa `summary_of` e mesmo assim a task não conclui. Logo a régua de comprimento **não é o bloqueador**.

**O bloqueador real** está em `verification.verify_criterion` (linhas ~1372-1388): um critério cujo conteúdo inclui `summary_of:` é marcado `so_lexical`; com tecto `>= DETERMINISTIC` fica `precisa_ind = True` (exige um caminho de prova INDEPENDENTE). Os caminhos independentes aceites — `_cobre_obrigacoes_de_dados`, `_compara_com_fonte`, `_compara_com_original`, `_prova_comportamental` — **excluem explicitamente `summary_of`** (`_compara_com_fonte` só cobre `convert:`/`line_count:`/`docx_table:`). Sem caminho independente e sem evidência independente, o critério fica **PARTIAL**, não VERIFIED. Reproduzido em isolamento (`verify_criterion` com a MESMA forma de evidência, `ok=True` DETERMINISTIC):

| critério | estado |
|---|---|
| `[exact_items:3+summary_of:notas.md]` | **PARTIAL** — «falta caminho independente» |
| `[exact_items:5]` | VERIFIED |
| `[line_count:src.txt]` | VERIFIED |

O limite é DELIBERADO (comentário no código): «a régua summary_of: é lexical … sozinha não prova o resumo a NENHUMA profundidade. Sem isto, `--cap GENERAL` concluía um resumo com factos trocados». **Alteração efetuada: nenhuma.** Mexer aqui ou (a) aceitaria sobreposição lexical como prova de fidelidade — proibido pelo critério de sucesso («não pode ser aprovado apenas por conter palavras coincidentes»), ou (b) exigiria um avaliador de fidelidade (modelo/extração de factos), uma capacidade nova que §7 manda não implementar em silêncio.

## D. Evidência e verificação — o que o sistema consegue provar

- **Contagem (requisito concreto):** `exact_items:N` é determinístico e REFUTÁVEL — refuta uma contagem errada (o único requisito que o pedido enumera). É a parte que distingue «errado» de «inconclusivo».
- **Fidelidade (condições necessárias, nunca suficientes):** `summary_of` é lexical e responde `True`/`None`, nunca `False`. Apanha a `None` contradições por inversão (lista `_INVERSORES`), negações que a fonte não tem, antónimos por prefixo, números/nomes sem suporte, cópias (comprimento), e um resumo do DOCUMENTO ERRADO (os nomes/radicais não casam a fonte ancorada). Não apanha paráfrases subtilmente falsas sem palavra-gatilho («orçamento em discussão» em vez de «aprovado») — limitação lexical declarada no código.
- **Proveniência:** a régua compara contra o SNAPSHOT de `notas.md` anterior ao 1.º passo; o critério derivado só escapa ao gate §42 porque `summary_of:` está em `_REGRAS_DE_DERIVACAO` e o `check:conteudo` está ok. Não aceita afirmações do modelo nem texto dos logs (a evidência é `check:conteudo`, recomputada por `validation.content_checks`).
- **Associação pedido↔verificação:** sem contagem no pedido, `content_obligations` devolve `[]` — a verificação não INVENTA factos obrigatórios (confirmado).

**Resultado demonstrado:** o sistema distingue três estados — contagem errada → FAILED (refutado); contradição/não-suportado/cópia/fonte-errada/fonte-ausente → `None` (sem veredicto); resumo fiel mas não provável deterministicamente → PARTIAL. **Limitação restante:** não há como separar um resumo fiel de um resumo lexicalmente-consistente-mas-subtilmente-falso sem uma capacidade de avaliação de fidelidade. Por isso o resumo fiel fica em PARTIAL (evidência insuficiente), que é o estado HONESTO.

## E. Testes e impacto

`tests/test_fase5g_doc_summary.py` (12 testes, todos passam) fixa o comportamento correto e protege-o contra enfraquecimento:
- obrigação `exact_items:3+summary_of:notas.md`; pedido sem contagem não inventa obrigação.
- `exact_items` verifica 3 e refuta contagem errada.
- `summary_of` dá True para resumo correto e curto; `None` para contradição, número sem suporte, documento errado, cópia (comprimento) e fonte ausente; **nunca `False`**.
- o critério `summary_of` **fica em PARTIAL** com evidência lexical ok=True; `exact_items`/`line_count` VERIFICAM com a mesma evidência.

Se alguém remover o limite `so_lexical` ou tornar a régua de comprimento um refutador, os dois últimos grupos falham — é a protecção contra «aprovar por palavras coincidentes».

- Suites afetadas (`fase5g/suite-afetada.log`): verificação/conteúdo/derivados (m29, m35, m362 completion/provenance/data_proof, closeout_b5, artifacts, d1d2/h1) — **406 passed, 35 subtests**.
- Replay offline (`fase5g/replay-offline.py`+`.txt`): reproduz o veredicto PARTIAL pela evidência gravada; **não** re-executa o agente (os bytes de resumo.md não estão persistidos, só sha+tamanho).
- Live mínimo (`evidence/bench-fase5g-probe.jsonl`, Qdrant `luna-qdrant` ligado): 1 corrida, doc_summary **INCOMPLETE / real_ok=True / false_failure / VERIFICATION_GAP**, critério `exact_items:3+summary_of:notas.md` PARTIAL — o FF reproduz-se no HEAD atual (5F), idêntico ao baseline.

## F. Segurança e continuidade

- **Gates preservados:** nenhuma alteração funcional; C4b, `gate_completion`, `validate()`, a semântica de `None`/PARTIAL/INSUFFICIENT e `sqli_qa.py` intactos. O limite que mantém summary_of em PARTIAL é uma fronteira de segurança (impede concluir resumos com factos trocados) e foi preservado.
- **Limitação não resolvida (proposta delimitada, NÃO implementada):** provar fidelidade de um resumo exige uma capacidade nova — um verificador que extraia factos estruturados da fonte e confirme cada um no resumo, OU um avaliador com modelo sob critérios explícitos e independentes. Qualquer das duas é uma interface de verificação nova (§7); fica por decisão do dono, com o caso inconclusivo até existir correção delimitada.
- **Restantes FF por INSUFFICIENT:** `ops_service`, `leak_py` abertos; `sec_sqli` com gramática fechada e branch não aprovada. A contaminação geral dos oráculos `lambda p,o` (5B/5C) continua backlog. **A Fase 5 NÃO está concluída.**
- **Próxima tarefa concreta:** `ops_service` (entidade de serviço para WORLD_STATE) ou `leak_py` (sem testes), conforme prioridade do dono.

**Resultado:** `DIAGNÓSTICO CONCLUÍDO — INSUFFICIENT LEGÍTIMO` (o falso-insucesso de doc_summary não vem da régua de comprimento, mas do limite deliberado que recusa provar a fidelidade de um resumo por sobreposição lexical; a contagem é verificada e refutável, a fidelidade não é demonstrável sem uma capacidade de avaliação nova; PARTIAL→INCOMPLETE é o estado honesto; nenhuma correção funcional é justificável sem violar o critério de sucesso).
