# Fase 5B — oráculo fiável (ops_disk) e correcção de compara_txt (2026-10-19)

Branch `wip/fase5-compara-txt` a partir de main `f20038c` (worktree `/tmp/luna-f5b/wt`). Sem merge,
rebase, cherry-pick ou push. Não integra `wip/fase5-ff-insufficient` nem `wip/sec-sqli-r4m`.
Modelo e parâmetros do bench inalterados (`BENCH_MODE=auto`, Qwen local); `ollama stop cy4k:latest`
antes de cada live; corridas sequenciais.

## A. Estado Git

| commit | conteúdo |
|---|---|
| 603dd96 | `bench.py`: oráculo de ops_disk lê só a resposta e valida percentagem + quantidades rotuladas; `tests/test_fase5b_oracle_ops_disk.py` |
| f7a3c8a | `agent/file_qa.py`: ordinais de linha e listas «linhas 1 ('um') e 3 ('tres')»; `tests/test_fase5b_compara_txt.py` |
| c5479dc | `agent/file_qa.py`: «nesta linha» / «as outras linhas» / «o resto» na moldura (variante vista só no live) |
| 27b8d00 | evidência: `fase5b/` (scripts, saídas offline, logs de testes) + `evidence/bench-fase5b-replay-depois{,2}.jsonl` |
| (este) | relatório + NOTAS |

Main `f20038c` e as branches `wip/sec-sqli-r4m` 594247b, `wip/fase4-baseline` d9e8c33,
`wip/fase4-bottleneck1` 395785d, `wip/fase5-ff-insufficient` 0843178 intactas; untracked
`RELATORIO_IMPLEMENTACAO_PC_2026-10-18.md` e `mcp/registry.json.tmp` preservados (confirmado no fim).

## B. Oráculo de ops_disk

**Causa real (diferente da hipótese «aceita 54% sem rótulo»):** em f20038c o oráculo era
`lambda p, o: _disk_pct() in o`, e `o` é o stdout inteiro do CLI, não a resposta. «54%» aparece na
limitação de validação que a LUNA imprime («disco(/home) = 54% usado…») e no eco do `df`, logo o
oráculo dava True a qualquer resposta, mesmo «512G livres e 44% de utilização» (fase5 antes#1).
Teste histórico `test_falso_positivo_historico`: «54%» só nas linhas da LUNA → antigo True, novo False.

**Correcção (só `bench.py`, nenhum código de produção):** `_resposta_do_stdout` isola o bloco da
resposta (depois do último «● …», antes de «Validação:/Artefactos:/Nota:», sem linhas de runtime);
`_disk_ok` exige, por frase, que cada percentagem rotulada «livre» seja `100-pct` e «usado»/sem rótulo
seja `pct` (±1), que exista pelo menos uma percentagem de uso, e que quantidades rotuladas
(livre/usado/total) em frases com percentagem ou sobre a partição sejam compatíveis com
`df -B1 --output=pcent,size,used,avail /home` (base 1000 ou 1024, 2 %). Frases sobre pastas (`du`) ignoradas.
`EXPECTED_SEMANTICS` inalterado.

**Discriminação (`fase5b/oraculo-ops_disk-historico.txt`, 13 ops_disk históricos, jsonl das branches fase4/fase5 lidos sem alterar):**
antigo True 12/13 (False só na corrida que acabou em erro de `du`); novo mantém True nas 10 respostas
correctas (incl. «954 GB … 512 GB … 441 GB», «montada em /home», «54% de ocupação») e refuta as 3 erradas:
team-r1 «512G livres (54% utilizado)», fase5-antes#1 «512G livres e 44%», fase5-depois#2 «512G livres (54% utilizado)».
Testes: 8 variantes correctas (GiB, inglês, «46% livres», «GB») True; 8 erradas/incompletas (sem %,
44%, «54% livres», unidade MB, vazia…) False.

## C. compara_txt

**Recuperação e replay offline (antes de qualquer live):** as 3 respostas do baseline
(`bench-f20038c-all-r{1,2,3}.jsonl`, `AI_STATE` persistido em `/tmp/bench-state-compara_txt-*`,
scratch em `/tmp/bench-compara_txt-*`) passadas pela via real `file_qa_obligations` → `file_qa_result`
e por `validation.validate(task, scratch)` com `LUNA_ROOT` a apontar ao worktree
(`fase5b/replay-offline-*.txt`). Em f20038c: None 3/3, sem self-review envolvido. Causas, uma por resposta:

| | resposta | causa em f20038c | classe |
|---|---|---|---|
| r1 | «A única diferença está na 2ª linha … As linhas 1 ('um') e 3 ('tres') são idênticas.» | `ª` ficava token por explicar | normalização lexical |
| r2 | «… é a linha 2 … As linhas 1 ('um') e 3 ('tres') são idênticas.» | a citação entre parênteses partia a lista: «3» solto e «tres» amarrado à linha 1 | associação linha/citação |
| r3 | «A linha diferente é a segunda: …» | ordinal como predicado não era referência de linha | ordinal |

**Correcção (f7a3c8a):** `_ordinais_de_linha` («2ª linha», «2.ª linha», «3º line» → «linha 2»; «é a
segunda» numa frase sobre linhas → «é a linha 2»; um ordinal solto fica por explicar) aplicado em
`_igualdade_result` e `file_qa_result`; `_NUM_DE_LINHA` deixa `N ('citação')` dentro da lista de
`_REF_DE_LINHAS` e do lookbehind de `_por_explicar`. Depois: `validate()` dá PASS com
`dados:a.txt#diferencas:b.txt` True para r1, r2 e r3 (`fase5b/replay-offline-validate-compara-DEPOIS.txt`).

**Live 1 (depois de f7a3c8a, `bench-fase5b-replay-depois.jsonl`):** 2/2 ainda INCOMPLETE, por
vocabulário novo e não pelos defeitos históricos: «diferem apenas **nesta** linha … As **outras** linhas
('um' e 'tres') são idênticas» e «O **resto** das linhas … é idêntico». «outras/resto/restantes» já eram
sujeito de igualdade parcial (`_SUJEITO_PARCIAL`), mas não estavam na moldura `_FRAME_DIFERENCA`.
Correcção (c5479dc): entram «nesta nessa neste nesse outra(s) outro(s) restante(s) resto rest remaining
other(s) this». Em main as 4 respostas live dão None (`fase5b/live-depois2-vs-main.txt`).

**Semântica preservada (testes):** linha alterada omitida + «as outras são idênticas» → None («não cita
… TRES»); «nesta linha, a linha 3» errada → None; conteúdo inventado («quatro») → None; «diferem … o
resto é idêntico» com ficheiros iguais → False; sem evidência → None; conteúdo citado inexistente em
ficheiros iguais → None (comportamento preexistente, igual em f20038c).

**Live 2 (depois de c5479dc, `bench-fase5b-replay-depois2.jsonl`):** 2/2 COMPLETED, `dados:a.txt#diferencas:b.txt` True.
Nota honesta: a 1.ª resposta («A linha 2 é diferente: …») também passava em main; a 2.ª («na segunda
linha … As outras linhas ("um" e "tres") são idênticas») dava None em main e passa só com os dois fixes.

## D. Testes

Todos em `/tmp/luna-f5b/wt`, `python3 -m pytest -q -p no:cacheprovider …`:

| comando (ficheiros) | HEAD | resultado | duração | log |
|---|---|---|---|---|
| `tests/test_fase5b_compara_txt.py tests/test_fase5b_oracle_ops_disk.py` | c5479dc | 44 passed | 0.2 s | — |
| idem + `$(grep -l file_qa tests/test_*.py)` | c5479dc | 846 passed, 364 subtests | 33.9 s | `fase5b/testes-file_qa-DEPOIS2.log` |
| suite relevante (file_qa, disk/kernel/ports/sqli_qa, closeout, p6, opevo_shell, d1d2, fase7b, m36_4, regex_linear) | f7a3c8a | 1685 passed, 814 subtests | 102.8 s | `fase5b/suite-relevante.log` |
| `tests/` completa | f7a3c8a | 7721 passed, 31 skipped, 3471 subtests, 0 failed | 520.8 s | `fase5b/suite-completa-f7a3c8a.log` |
| `tests/` completa | c5479dc | 7728 passed, 31 skipped, 3471 subtests, 0 failed | 508.7 s | `fase5b/suite-completa-c5479dc.log` |

«Antes» em f20038c: os testes novos não colectam (símbolos inexistentes; `/tmp/luna-f5b/logs/testes-ANTES-f20038c.log`);
a evidência discriminante «antes» são os replays offline em f20038c (r1–r3 None; oráculo antigo True no
stdout «44% / 512G livres») e `fase5b/antes-depois-file_qa.txt`. Não corrido: bench completo de 31 casos
(sem necessidade demonstrada: só compara_txt e ops_disk foram tocados; file_qa é coberto pela suite completa).

## E. Impacto

- **Replay offline:** compara_txt r1–r3 None → PASS; 13 ops_disk históricos reclassificados pelo oráculo novo (3 falsos positivos removidos, 0 correctas perdidas).
- **Live:** compara_txt 2/2 COMPLETED (antes 0/2 na mesma sessão, 0/3 no baseline); ops_disk 1/1 resposta correcta, oráculo novo True, LUNA INCOMPLETE pelo C4b (`du` falhado em pastas sem permissão; `disk_qa` certo mas não compensa). ops_disk não melhora no bench: o FF é do C4b, não do oráculo.
- **FF históricos removidos:** compara_txt (1 dos 7 estáveis). Os restantes 6 (leak_py, filtro_csv, ops_service, ops_disk, doc_summary, sec_sqli) mantêm-se; ops_disk fica agora com oráculo que já não encobre respostas erradas.
- **Legitimamente inconclusivo:** nenhum caso convertido de None/INSUFFICIENT em PASS por relaxamento; cada palavra nova de moldura é demonstrativo/quantificador sem conteúdo próprio e a igualdade das restantes linhas continua a depender de citar todas as alteradas.
- **Riscos:** `_por_explicar` é lexical e cada live pode trazer outra palavra de moldura (3 variantes em 4 corridas); todos os oráculos `lambda p, o` do bench continuam a receber o stdout inteiro (só ops_disk foi isolado); `_resposta_do_stdout` depende do formato «● …»/«Validação:» do CLI.

## F. Continuidade

A Fase 5 continua PARCIAL (6 FF por INSUFFICIENT sem correcção). Próxima tarefa concreta: isolar a
resposta do stdout para todos os oráculos do bench (`_resposta_do_stdout` como entrada de cada
`lambda p, o`) e reproduzir sobre os jsonl históricos para medir quantos `real_ok=True` eram contaminação;
em paralelo, decisão do dono sobre o C4b aceitar `check:dados:` (ops_disk). Plano em `~/brain/plans/PLAN-luna-fase4.md`.

**ORÁCULO CORRIGIDO E COMPARA_TXT VALIDADO**
