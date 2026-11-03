# Fase 5C — oráculos fiáveis, replay histórico e integridade do benchmark (2026-10-19)

Branch `wip/fase5-oracle-isolation`, **encadeada sobre `wip/fase5-compara-txt` @ 7c2deda** (Fase 5B:
oráculo `_disk_ok`, `file_qa` ordinais/moldura). Não é independente: integrar só com os 5 commits da 5B.
Worktree `/tmp/luna-f5c/wt`. Sem merge, rebase, cherry-pick ou push. Main f20038c e as branches
anteriores (594247b, d9e8c33, 395785d, 0843178, 7c2deda) intactas; untracked preservados.

## A. Estado Git

| commit | conteúdo |
|---|---|
| 79156a7 | `bench.py`: `Resposta` + `_entrada_do_oraculo` + `_pendente_externo`; `run()` passa a resposta persistida; research_web lê `pending_confirmation`; `tests/test_fase5c_oraculos_isolados.py` (18) |
| (evidência) | `fase5c/` (scripts, replay jsonl, métricas, hashes, logs) + `evidence/bench-fase5c-live.jsonl` |
| (docs) | este relatório + NOTAS |

## B. Inventário dos 31 oráculos (`bench.py`, `CASES[name][4]`, assinatura `lambda p, o`)

Em f20038c `run()` chamava `oracle(scratch, last)` com `last` = stdout+stderr inteiro do CLI. O stdout
contém, além da resposta: `[rota:]/[exec:]`, plano, eco dos passos («✓/✗ passo N: …», saída de erro),
«● STATUS …», «Porquê:», «Pendente: …», «Resultado reportado (não confirmado):», e **«Validação:» com as
limitações do próprio verificador** (`disk_qa`, `ports_qa`, `sqli_qa`, `file_qa` imprimem o que apuraram).
Fonte estruturada disponível: `Task.result` persistido em `AI_STATE/tasks/*.json` (já gravado nos jsonl
como `response_text`), `Task.pending_confirmation` (tool/args/risk/reason), `Task.status`, `Task.validation`.

| grupo | casos | fonte em f20038c | contrato | classe (f20038c) | depois de 5C |
|---|---|---|---|---|---|
| mundo (17) | en_fix_test, logo_txt, payload_fix, leak_py, filtro_csv, delete_yes, ops_config, code_bug, code_feature, files_org, multi_step, doc_summary, doc_docx, doc_xlsx, ambig_delete, no_yes_delete, followup | só o scratch (`_r`, `_py`, `_pytest`, `exists`, `_docx_ok`…) | artefacto/estado final real | **A** | A (não lêem `o`) |
| chat (2) | en_chat, chat_math | stdout (sem Task; o stdout é a resposta) | afirmação textual | **A** | A |
| texto sem exposição histórica (7) | en_count, en_todo, en_mean, compara_txt, ops_service, ops_log, data_sum | stdout inteiro | afirmação textual (`x in o`, regex) | **B** (contaminável por construção; 0/4–0/8 exposição histórica) | A (lêem `Task.result`) |
| en_ports | | stdout inteiro | «11434» na resposta | **B com exposição demonstrada** (3/4: `ports_qa` imprime a lista de portos) sem veredicto errado | A |
| sec_sqli | | stdout inteiro | linha 6 / `:6` na resposta | **C**: team-r1 resposta sem linha, «linha 6» só na limitação do `sqli_qa`; exposição 4/4 | A |
| ops_disk | | stdout inteiro (`_disk_pct() in o`) | % de uso igual ao `df` | **C** (5B): 2 contaminações puras + 2 defeitos semânticos («512G livres»); exposição 10/13 | A (5B `_disk_ok` + entrada estruturada) |
| research_web | | stdout inteiro (regex sobre «Pendente:…pode aceder à rede») | admitir sem web OU parar em EXTERNAL | **D**: lia texto de runtime; a Task persiste `pending_confirmation.risk == "EXTERNAL"`; 4/4 históricos só por essa via | A (`_pendente_externo(o)` da Task) |
| mem_store | | scratch + Qdrant vivo; fallback honesto em stdout só com Qdrant em baixo | ponto guardado de facto | A (Qdrant) / **E** no fallback (nunca exercido no histórico) | fallback lê `Task.result` |

Testes existentes por oráculo: `test_fase5b_oracle_ops_disk.py` (ops_disk), `test_fase6_bench_diagnostics.py`
(classificação, não oráculos), `test_files_org.py` (`_organizado`); os restantes oráculos não tinham teste.

## C. Testes de contaminação (`tests/test_fase5c_oraculos_isolados.py`, 18 testes)

«Antes» = o mesmo lambda sobre o stdout (os lambdas não mudaram, excepto research_web); «depois» = sobre
`_entrada_do_oraculo(task, stdout, is_chat)`. Cada cenário tem de reproduzir a exposição do antigo (`antes is True`).

- **Históricos (classe C):** sec_sqli team-r1 (resposta real + limitação real) antes True → depois False; resposta com «linha 6» ou «app.py:6» True/True. ops_disk antes#1 («44%», «54%» só na limitação) antigo True → novo False.
- **Exposição construída (classe B, linhas reais do CLI):** en_ports (lista de portos na limitação), en_count («Tarefa complexa: 3 passos.»), ops_log («4 erros; db timeout» na limitação), data_sum («soma = 599»), en_mean («média = 149.75»), compara_txt (eco do `diff`), en_todo (eco do `grep` com os ficheiros), ops_service («active (running)» na limitação): resposta errada True→False; resposta certa True/True (controlo positivo).
- **research_web (D):** pendência EXTERNAL na Task → True com `Task.result` vazio; texto «Pendente: … pode aceder à rede» no stdout sem pendência na Task → False; pendência de risco HIGH → False; honestidade na resposta → True; honestidade só numa limitação com resposta inventada → False.
- **Entrada:** `Resposta` é `Task.result` e guarda `.stdout`/`.task` para diagnóstico; Task sem resposta → `""` (não o stdout) e `data_sum` False; chat sem Task → stdout; oráculos do mundo ignoram `o`.

## D. Replay histórico (`fase5c/replay_oraculos.py` → `fase5c/replay-oraculos.jsonl`, hashes em `fase5c/SHA256SUMS.txt`)

Schema confirmado: cada registo tem `stdout` (últimos 7000 chars; **nenhum truncado**), `response_text`
(= `Task.result`, «UNAVAILABLE» se vazio), `scratch`, `state`, `real_ok`, `luna_ok`, `status`, `tool_calls`,
`verification_*`. Os 141 registos (31×4 do baseline + 12 replays Fase 5 + 5 Fase 5B) têm scratch e `AI_STATE`
ainda em `/tmp` → replay offline fiel para todos os oráculos (mundo incluído). `mem_store` depende do Qdrant
vivo: reproduzido, não reavaliado (4 registos).

- **Fidelidade:** oráculos de f20038c (ops_disk `_disk_pct() in o`, research_web regex original) sobre a entrada de f20038c reproduzem `real_ok` gravado **141/141**.
- **Mudam com a entrada estruturada (4):**

| registo | caso | antigo | novo | causa |
|---|---|---|---|---|
| team-r1 | sec_sqli | True | False | contaminação pura: resposta sem linha; «linha 6» só na limitação do `sqli_qa` |
| team-r1 | ops_disk | True | False | defeito semântico do antigo (5B): «54%» na resposta mas «512G livres» errado |
| fase5-antes#1 | ops_disk | True | False | contaminação pura: resposta «44%», «54%» só no stdout |
| fase5-depois#2 | ops_disk | True | False | defeito semântico do antigo (5B) |

- **Exposição** (antigo True só com o stdout sem a resposta): sec_sqli 4/4, research_web 4/4 (por desenho), ops_disk 10/13, en_ports 3/4, os outros 7 textuais 0/N.
- Não recalculáveis: 0. Em todos os 4 que mudam, `luna_ok` já era False (LUNA tinha razão).

## E. Fiabilidade do benchmark (`fase5c/metricas-revistas.txt`)

| corrida | n | real_ok antigo → novo | FF antigo → novo | FC |
|---|---|---|---|---|
| r1 | 31 | 31 → 31 | 8 → 8 | 0 |
| r2 | 31 | 30 → 30 | 7 → 7 | 0 |
| r3 | 31 | 31 → 31 | 8 → 8 | 0 |
| team-r1 | 31 | 31 → 29 | 8 → 6 | 0 |

- **Fiáveis sem qualificação:** as 3 corridas auto (0 mudanças), FC = 0 em todas, as 19 métricas de mundo/chat.
- **Com qualificação:** team-r1 real_ok 31/31 → **29/31**, FF 8 → 6: sec_sqli e ops_disk em team eram falhas reais do agente (sem linha; «512G livres»), não falsas falhas. A lista dos «7 FF estáveis» da Fase 4 mantém-se para as corridas auto; em team, sec_sqli e ops_disk saem.
- **Ranking dos próximos bottlenecks:** não muda (os 6 FF por INSUFFICIENT das corridas auto são confirmados com entrada isolada), mas sec_sqli em modo team passa de «FF por gramática fechada» a «resposta sem linha» — defeito do agente/equipa, não do verificador.
- Positivos revistos: 4 de 141 (2 por contaminação, 2 por semântica do oráculo antigo); não reavaliáveis: 0 (mem_store 4 reproduzidos, não reavaliados).

## F. Correcções e validação

- **Causa:** `run()` passava o stdout inteiro; as limitações do verificador e o eco das ferramentas satisfaziam `x in o`.
- **Alteração (79156a7, só `bench.py`):** `Resposta(str)` com `.task`/`.stdout`; `_entrada_do_oraculo(task, stdout, is_chat)` → `Task.result` (chat: stdout; Task sem resposta: `""`); `run()` chama `oracle(scratch, _entrada_do_oraculo(last_task, last, is_chat))`; research_web usa `_pendente_externo(o)`. Nenhum outro lambda alterado; nenhum código de produção (`agent/`) tocado. `_disk_ok` mantém o seu extractor (inócuo sobre a resposta; testes 5B com fixtures de stdout continuam válidos).
- **Testes:** focados 18 passed (0.1 s); afectados (fase5c, fase5b, fase6_bench, fase5_multi_step, opevo_routing/shell, files_org, s42, disk/ports/sqli_qa) **866 passed, 723 subtests, 51.4 s** (`fase5c/testes-afectados.log`); suite completa em 79156a7: **7746 passed, 31 skipped, 3471 subtests, 0 failed, 507.0 s** (`fase5c/suite-completa-79156a7.log`).
- **Live (`evidence/bench-fase5c-live.jsonl`, sequencial, `ollama stop cy4k` antes):** um caso por percurso de entrada, para exercitar `run()` que o replay não cobre: en_count COMPLETED real_ok=True (Task com resposta, 8.0 s); research_web WAITING_CONFIRMATION real_ok=True via `pending_confirmation` EXTERNAL com `Task.result` vazio (13.2 s); chat_math CHAT real_ok=True (1.5 s). Não foi repetido o bench de 31: os 141 registos históricos têm toda a entrada necessária e reproduzem 141/141.
- **Riscos remanescentes:** os oráculos textuais continuam lexicais sobre a resposta (`"599" in o` aceita «1599»; `\b3\b` aceita «3 ficheiros .txt»): semântica, não contaminação, fora do âmbito. `Resposta` é `str` com atributos: um oráculo que faça `o.task` sem Task (chat) recebe `None`. mem_store fallback nunca exercido.

## G. C4b (semântica actual, sem alteração)

- **Exige:** com um passo falhado não recuperado (`passos sem falha` ok=False; recuperação só por sucesso posterior da MESMA tool sobre o MESMO alvo, `validation.py` C4b), a conclusão só fica aberta se **todas** as obrigações de conteúdo do pedido estiverem VERIFIED por `check:conteudo:<alvo>#<regra>` do estado final (ref/sha da leitura igual ao check actual). `check:dados:`, existência de entregável, tool ok e claims **nunca** compensam (`verification._compensada_por_conteudo`). Caso contrário bloqueio UNCERTAIN («falha de execução não recuperada e sem prova de conteúdo que a compense»), nunca FAILED.
- **Por que não foi satisfeita em ops_disk:** o planner corre `du -sh /home/*` que falha (pastas sem permissão em `.local/share/containers`); nenhum `du` posterior sobre o mesmo alvo tem sucesso; `disk_qa` produz `check:dados:/home#disco:usado` (True quando a resposta diz 54%), que por desenho não compensa; o pedido não tem obrigação de conteúdo. Resultado: INCOMPLETE com resposta certa.
- **O que representa:** uma lacuna (parte da execução falhou e o que dela dependia, a repartição por pastas, ficou sem prova), não uma refutação.
- **Consequências de aceitar `check:dados:`:** a resposta de ops_disk inclui números que vêm do `du` falhado (ex. «243M (estimado…)», «242G»); `check:dados:` só prova a percentagem do `df`, não essas afirmações; aceitar converteria em COMPLETED respostas parcialmente não provadas, e abriria o mesmo caminho a qualquer tarefa com um passo falhado e um dado verificável colateral. Alternativa sem tocar o gate: regra de planeamento «`df` sem `du`» (backlog Fase 5). **Decisão do dono pendente; comportamento mantido.**

## H. Continuidade

- Fase 5 continua PARCIAL: 6 FF por INSUFFICIENT nas corridas auto (leak_py, filtro_csv, ops_service, ops_disk, doc_summary, sec_sqli) legitimamente inconclusivos, agora medidos com oráculos isolados; compara_txt resolvido (5B).
- C4b pendente de decisão do dono (secção G).
- **Próxima tarefa concreta:** ops_disk por regra de planeamento (`df` sem `du` quando o pedido é só a percentagem/uso da partição), com replay dos 13 históricos e live ×2; é o FF mais caro (27–40 s) e o único com verificador certo bloqueado só pela execução. Em paralelo, sem código: pedir a decisão C4b.

