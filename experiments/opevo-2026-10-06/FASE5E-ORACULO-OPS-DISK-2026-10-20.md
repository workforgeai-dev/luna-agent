# Fase 5E — oráculo ops_disk: corrigir o falso negativo semântico (2026-10-20)

## A. Estado Git

- Branch: `wip/fase5-ops-disk-oracle`, worktree `/tmp/luna-f5e/wt`, derivada de `wip/fase5-ops-disk-plan` @ `6ab3c69` (Fase 5D). Ancestrais confirmados: 5B `7c2deda`, 5C `a09e553`, 5D `6ab3c69` (todos `--is-ancestor` SIM).
- Commits criados: `_disk_ok` (fix), testes, evidência, relatório (hashes na secção I).
- Intactas: `main` @ `8c406f53`, `wip/fase4-baseline` `d9e8c33`, `wip/fase4-bottleneck1` `395785d`, `wip/fase5-ff-insufficient` `0843178`, `wip/fase5-compara-txt` `7c2deda`, `wip/fase5-oracle-isolation` `a09e553`, `wip/fase5-ops-disk-plan` `6ab3c69`, `wip/sec-sqli-r4m` `594247b`. Sem merge/rebase/cherry-pick/push. Untracked do checkout principal preservados por isolamento.

## B. Reprodução do falso negativo (antes da correção)

Artefacto real `evidence/bench-fase5d-live-2.jsonl`: resposta «A partição /home está a usar 514G de um total de 954G (54%)», `status=COMPLETED`, `real_ok=False`, `false_completion=True`. A validação determinística de `df` foi satisfeita (`verification_evidence`: `check:dados:/home#disco:usado` VERIFIED, «514G usado, 954G total, 54% usado»). Os testes `test_fase5e_oracle_ops_disk_semantico.py` escritos contra a implementação anterior falhavam em 3 positivos (a resposta live exata e duas variantes equivalentes), com todos os negativos já rejeitados — defeito reproduzido com o artefacto real, sem resposta substituta.

Causa (dupla, ambas no `_disk_ok`/`_rotulo`):
1. «514G de um total de 954G» — `_rotulo` atribuía «total» a «514G», porque a ponte «de um total de» (que pertence ao 954G seguinte) era lida como rótulo da quantidade anterior; 514G ≠ tamanho → refutado.
2. O verbo «usar» não estava no léxico de uso; a `(54%)` ficava sem rótulo e `pct_ok` nunca ativava.

## C. Correção (só `_disk_ok` e auxiliares em `bench.py`, 21/6 linhas)

1. **Ponte de total:** `_PONTE_TOTAL` deteta «…total/capacidade… de/of» no fim da cláusula (logo antes do próximo número); nesse caso o «total» rotula o número seguinte, não o anterior. `_rotulo` passa a ignorar o «total» vindo dessa ponte na cláusula `depois`.
2. **Léxico de uso:** `_ROTULO_USADO` reconhece o verbo «usa/usar/usando», com guarda `(?<!por\s)` para não colidir com «por usar» (= livre). `_ROTULO_TOTAL` cobre o plural «totais».
3. **Percentagem nunca é capacidade:** no ramo das percentagens, um rótulo «total» acidental (de um «totais» vizinho) é tratado como sem rótulo.
4. **Uso afirmado na frase:** uma percentagem sem rótulo que iguala o `df` ativa `pct_ok` só quando a frase afirma uso (verbo/rótulo de uso) — não alarga a fonte, continua sobre `_resposta_do_stdout`.
5. **Quantidade sem rótulo numa frase sobre a partição tem de bater com algum campo do `df`** (usado/total/livre); senão contradiz e refuta. Isto fecha a porta a «512 MB de 954 MB» (unidade errada) que, sem rótulo, antes escaparia.

Nada em C4b, `validate()`, `gate_completion`, planeamento, estados finais ou nos outros oráculos foi tocado.

## D. Testes (positivos e negativos)

`tests/test_fase5e_oracle_ops_disk_semantico.py` (13), mais os 5B/5C existentes:

- **Positivos:** a resposta live exata (lida do artefacto); «54% utilizada; usa 514G de 954G…»; «Utilizados 514G, de uma capacidade total de 954G (54%)»; «usa 514G dos 954G totais, ou seja 54%; restam 439G»; «54% da partição /home está em uso (514G de 954G)»; live-1.
- **Negativos:** «512G livres e 44%»; «512G livres (54% utilizado)»; «…(80%)»; «700G em uso de um total de 954G (54%)»; «954G, com 514G (54%)» (não distingue uso de livre); percentagem certa só no rodapé da LUNA; percentagem certa só no eco do comando.
- Os negativos já eram rejeitados pela implementação anterior; os positivos passaram a ser aceites após a correção. O teste de contaminação da Fase 5C (`test_fase5c_oraculos_isolados.py`) continua a passar.

## E. Replay histórico e as duas live (`fase5e/replay-5e.{txt,json}`)

13 históricos (df=512G), anterior = `estruturado` (5C) vs novo:

| # | ficheiro | status | anterior | novo |
|---|---|---|---|---|
| 1-3 | bench-f20038c-all-r{1,2,3} | INCOMPLETE | True | True |
| 4 | bench-f20038c-all-team-r1 | INCOMPLETE | **False** | False |
| 5 | fase5-replay-antes #1 | INCOMPLETE | **False** | False |
| 6 | fase5-replay-antes #2 | INCOMPLETE | True | True |
| 7 | fase5-replay-depois #1 | FAILED | True | True |
| 8 | fase5-replay-depois #2 | FAILED | **False** | False |
| 9 | fase5-replay-depois2 #1 | WAITING_CONFIRMATION | False | False |
| 10 | fase5-replay-depois2 #2 | INCOMPLETE | True | True |
| 11-12 | fase5-replay-depois3 #{1,2} | INCOMPLETE | True | True |
| 13 | fase5b-replay-depois | INCOMPLETE | True | True |

**0 flips nos 13.** As duas live (df=514G): live-1 True→True; **live-2 False→True** (o falso negativo corrigido). Motivo de cada caso: os 13 históricos não contêm os padrões novos («usar», «de um total de», «totais»), logo o veredicto é preservado por construção e confirmado pelo recálculo; a live-2 muda porque a resposta correta «a usar … de um total de … (54%)» passa a ser reconhecida.

Confirmações:
- Os 3 falsos positivos da Fase 5B (#4, #5, #8: «512G livres (54% utilizado)» e «44%») continuam rejeitados.
- A resposta correta antes rejeitada (live-2) passa a aceite.
- Os casos realmente errados continuam rejeitados.
- Casos não recalculáveis: nenhum. As respostas no artefacto 5C estão truncadas no fim (texto de `du` por diretórios), mas o oráculo ignora essa parte; o recálculo bate 13/13 com o `estruturado` de 5C, logo é fiel para a porção `df`.

## F. Suites de regressão (`fase5e/suite-afetada.log`)

Por ordem: oráculo 5E, contaminação 5C, oráculo 5B, planeamento/C4b/conclusão 5D, e afetadas (disk_qa, ports_qa, m362_c4b, m29_verification, planner, giveup, answer-verification, relato-sem-verificador, team-verification, adaptive-planner, validation-sandbox, multi-step, compara_txt). **750 passed, 104 subtests.** (Corridas com `LUNA_ROOT` no worktree: `bench.py` insere `LUNA_ROOT` em `sys.path` ao importar — fragilidade de ordenação pré-existente, não desta alteração.)

O diff completo toca apenas `_disk_ok` e auxiliares; não altera planeamento, estados finais nem gates.

## G. Riscos residuais

- O oráculo continua lexical: formulações muito fora dos padrões cobertos podem dar false-negative conservador (rejeita resposta certa, nunca aceita errada). As novas regras aumentam o reconhecimento sem alargar a fonte de dados (sempre `_resposta_do_stdout`).
- Não houve nova corrida live (não necessária): o artefacto real da live-2 reproduz o defeito e valida a correção; os negativos e o replay cobrem o resto.

## H. Próxima tarefa concreta do roadmap

Os restantes FF por INSUFFICIENT continuam abertos: `filtro_csv` (verificador de filtro), `ops_service` (entidade de serviço para WORLD_STATE), `doc_summary` (desenho lexical), `leak_py` (sem testes), `sec_sqli` (gramática fechada, branch não aprovada). A contaminação geral dos oráculos `lambda p, o` (passar só `_resposta_do_stdout` a todos) permanece backlog de 5B/5C. **A Fase 5 continua PARCIAL.**

## I. Manifesto

Ver `fase5e/SHA256SUMS.txt`.

**Resultado:** `ORÁCULO OPS_DISK CORRIGIDO — CONTAMINAÇÃO PRESERVADA SOB CONTROLO`.
