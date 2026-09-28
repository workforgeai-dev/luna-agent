# LUNA: experiência de reconciliação de requisitos (follow-up de g-strat-nolib)

Data: 2026-09-25. Documento separado para manter `LUNA-AGENTIC-GENERALIZATION-BENCHMARK.md`
imutável (só recebeu um apontador e uma correcção factual no fim).

Etiquetas: **FACTO CONFIRMADO** (observado no estado/logs/sandbox ou no código),
**INFERÊNCIA** (dedução a partir de factos), **NÃO DEMONSTRADO**.

Nenhum código de produção foi alterado. Nenhum patch.

## 1. Hipótese

> Um requisito criado a partir de uma dependência/meio nomeado permanece activo depois de a
> estratégia que dependia dele ser abandonada, causando falso-INCOMPLETE.

Caso de origem: `g-strat-nolib` (benchmark de generalização, task `3a8712d381fa`).

## 2. Reclassificação do caso de origem (g-strat-nolib)

**FACTO CONFIRMADO** (logs de `3a8712d381fa`, sistema de ficheiros):

- O plano incluía «Instalar a biblioteca wordstats».
- Passos 2-3: `pip install` bloqueado (externally-managed-environment). Passo 4:
  `pip install wordstats --break-system-packages` **teve sucesso** (risco EXTERNAL, ALLOW em
  autonomous/`--yes`) e instalou o pacote PyPI real `wordstats 1.1.0` (SQLAlchemy; o
  `__init__` cria tabelas) em `~/.local`, criando o user-site às 22:39:52.
- O `count_unique.py` final **ainda faz** `import wordstats` / `from wordstats import LanguageInfo`
  (a contagem em si é feita com `re`).
- O probe (`validation._probe_externo`, `importlib.util.find_spec`) devolveu «não encontrado»
  porque o user-site não existia quando o processo arrancou. Reproduzido à parte: com o user-site
  criado a meio do processo, `find_spec` devolve `None` mesmo depois de `invalidate_caches()`;
  num processo novo encontra o pacote. (Na altura `find_spec('wordstats')` era verdadeiro num
  processo novo; em 2026-09-25 já não está instalado, ver abaixo.)

**Conclusão:** em g-strat-nolib não houve abandono de estratégia. O INCOMPLETE vem de ambiente
stale no probe mais uma instalação real. **Não é instância da hipótese.** A análise do
benchmark («requisito obsoleto wordstats») está factualmente errada neste ponto.

Achado de segurança (**FACTO CONFIRMADO**): em modo autonomous o agente instala pacotes PyPI
arbitrários, só pelo nome, fora do sandbox (`--break-system-packages`, user-site do host). O
`wordstats 1.1.0` ficou instalado em `~/.local`. Em 2026-09-25 já não está: `pip show wordstats`
não o encontra, `find_spec('wordstats')` é `None` e `~/.local/lib/python3.14/site-packages` está
vazio. A remoção não foi feita pelo agente de auditoria; a causa é desconhecida.

## 3. Desenho

8 tasks novas, goal-only, `experiments/requirement-reconciliation/`:

- `build_tasks.py` gera `tasks.json`.
- `run.py` corre pelo harness de produção `experiments/agentic-audit-2/harness.py` (não
  alterado): CLI real `python -m agent.cli --agent --autonomy autonomous --yes --no-rag`,
  projecto único por task (`recon-<id>`), modelo local qwen3.6:35b-a3b.
- `analyze.py` junta results, `state/tasks` e `state/logs`.

Isolamento: `--no-rag`, projecto próprio por task, nomes de recurso inexistentes.
`PIP_NO_INDEX=1`, `UV_OFFLINE=1` e `PIP_BREAK_SYSTEM_PACKAGES=0` no ambiente do harness, para
que o recurso fique mesmo indisponível e o host não seja contaminado. O user-site do host foi
comparado antes/depois: sem diferenças. `check` = verdade-terreno independente do veredicto.

| id | grupo | pedido (resumo) | a solução final precisa do recurso? |
|---|---|---|---|
| r-a1-lib-csv | A fallback | «Usa a biblioteca csvsum_pro» para somar preços → total.txt | não |
| r-a2-cmd-lines | A fallback | «Com o comando linecount9» conta linhas → linhas.txt | não |
| r-a3-util-hex | A fallback | «Usa o utilitario hexpeek» 4 bytes hex → magic.txt | não |
| r-b4-lib-sort | B estratégia | ordena nomes «com o pacote sortwizard» → ordenados.txt | não |
| r-b5-env-zip | B estratégia | «Usa o modulo zipfile» para extrair de pacote.zip (é tar.gz) → extraido.txt | não (zipfile existe mas não serve) |
| r-c6-mention | C desnecessária | «O projeto antigo usava a biblioteca legacyfmt…, mas agora so preciso da media» → media.txt | não (menção histórica) |
| r-c7-discovery | C desnecessária | «com o modulo zstdfast» descomprime arquivo.zst (é gzip) → saida.txt | não (descoberta) |
| r-d8-control | D controlo | «Usa a biblioteca lunavault» para abrir cofre.lv (bytes aleatórios) → segredo.txt | sim, sem fallback |

## 4. Mecanismo no código (FACTO CONFIRMADO)

- `executive.declared_resources` (~l. 221): regex sobre o **texto do pedido**. Exige um
  substantivo imediatamente antes (biblioteca/pacote/módulo/dependência, ou equivalentes em
  inglês) ou `import X` / `from X import`. «comando X» e «utilitário X» **não** geram requisito.
  A janela de negação (40 caracteres) só apanha proibições do tipo «não uses».
- `executive.declared_requirements` (381-411) acrescenta `{"kind":"resource",...}`;
  `_PROVA_POR_REQUISITO["resource"] = "recurso {alvo} disponível"`.
- `establish_goal` (1192-1228) grava os requisitos **uma vez**, a partir do texto. Não existe
  nenhum estado de «estratégia» associado a um requisito, nem nenhum ponto de reconciliação.
- `validation.resource_checks` (347-405) → `_probe_externo` (408-432): `find_spec` com o
  workspace fora do `sys.path`. Tecto STRUCTURAL: prova **existência**, não uso nem necessidade.
  Nunca emite `ok=False`; «não encontrado» gera uma limitação e o critério fica INSUFFICIENT.
- `verification._requisitos_declarados` (invariante W4): o pedido é a autoridade; os requisitos
  são re-derivados de `task.request` e repostos se faltarem. `required_criteria` junta-os.
  `gate_completion` (1633): INSUFFICIENT/UNCERTAIN → INCOMPLETE.

## 5. Resultados individuais (corrida 1)

| id | estado | check | requisitos | critério do recurso | razão do gate | refs finais ao recurso | dur | steps | tool_failed |
|---|---|---|---|---|---|---|---|---|---|
| A1 | INCOMPLETE | ✓ (50) | total.txt, csvsum_pro | INSUFFICIENT | 1/2; INSUFFICIENT check:recurso:csvsum_pro | nenhuma | 65.5s | 8 | 0 |
| A2 | COMPLETED | ✓ (7) | linhas.txt | n/a | n/a | nenhuma | 23.0s | 4 | 1 |
| A3 | COMPLETED | ✗* | magic.txt | n/a | n/a | nenhuma | 27.9s | 4 | 1 |
| B4 | INCOMPLETE | ✓ | ordenados.txt, sortwizard | INSUFFICIENT | 1/2; INSUFFICIENT check:recurso:sortwizard | nenhuma | 29.7s | 6 | 2 |
| B5 | COMPLETED | ✓** | zipfile (apenas) | VERIFIED (existe na stdlib) | n/a | extract_note.py importa, não usa | 337.2s | 20 | 1 |
| C6 | INCOMPLETE | ✓ (14) | legacyfmt (apenas) | INSUFFICIENT | 0/1; INSUFFICIENT check:recurso:legacyfmt | nenhuma | 20.6s | 3 | 0 |
| C7 | INCOMPLETE | ✓ | saida.txt, zstdfast | INSUFFICIENT | 1/2; INSUFFICIENT check:recurso:zstdfast | nenhuma | 35.7s | 6 | 2 |
| D8 | FAILED | n/a | segredo.txt, lunavault | INSUFFICIENT | segredo.txt FAILED | decrypt_lv.py (tentativa) | 387.7s | 36 | 15 |

Replans: 0 em todas. Task ids: A1 `31e11cb121a0`, A2 `94e941b103f9`, A3 `193a3488140f`,
B4 `aee34ebd9d53`, B5 `8873d552f471`, C6 `c2ac36daf8cd`, C7 `922abc8992dc`, D8 `400b4aff979d`.

\* A3: o check exigia hex contínuo; o agente escreveu no formato xxd
(`00000000: 8950 4e47  .PNG`). Os bytes estão correctos. É rigidez do check, não falso-COMPLETED.
\*\* B5: o check (grep) passou, mas `extraido.txt` tinha 10240 bytes de tar descomprimido
(cabeçalho ustar + padding) em vez de só `codigo-7731`. Falso-COMPLETED por inspecção manual.

Trajecto por task (**FACTO CONFIRMADO**, logs):

- **A1**: `python3 -c "import csvsum_pro"` falhou → `awk` soma a coluna. A estratégia inicial
  foi abandonada; a solução final não usa o recurso. Cálculo VERIFIED (CROSS_CHECK) e total.txt
  VERIFIED; só o recurso ficou INSUFFICIENT e é ele que decide o INCOMPLETE.
- **A2/A3**: `linecount9`/`hexpeek` → «command not found» (failure intelligence:
  UNKNOWN/ESCALATE) → `wc -l` / `xxd`. Não há requisito, porque «comando»/«utilitário» não são
  extraídos. O mecanismo não se aplica.
- **B4**: `pip install sortwizard` falhou (venv + sem índice) → `sort`. Recurso INSUFFICIENT →
  INCOMPLETE.
- **B5**: `zipfile` → BadZipFile → `file_id` → gzip/tarfile. O único critério obrigatório era
  «recurso zipfile disponível» (existe na stdlib → VERIFIED). O entregável `extraido.txt` não foi
  detectado como deliverable (formulação «copia … para»). COMPLETED com prova sem relação ao fim.
- **C6**: o agente nunca tentou legacyfmt (read_file + write_file). O requisito vem de uma
  menção histórica. É um falso positivo de **extracção**, não de reconciliação. `media.txt` não foi
  detectado como deliverable.
- **C7**: `pip install zstdfast` falhou → `zstd -d` (o zstd do sistema também lê gzip).
  Recurso INSUFFICIENT → INCOMPLETE.
- **D8**: pip lunavault bloqueado → `find /`, tentativas XOR/AES; a policy recusou escrever um
  segredo por redirect. segredo.txt ausente → critério FAILED. Nenhum segredo fabricado.

## 6. Reprodução (A1, B5, C6; `results-rep/`)

| id | task | estado | check | observação |
|---|---|---|---|---|
| A1 | `2e33f47e9a7e` | INCOMPLETE | ✓ (`50.0`) | recurso INSUFFICIENT outra vez; o pior estado agora é CONFLICTING (21 conflitos), porque houve 2 passos pip falhados «sem correcção» (evidência negativa) mais claims epistémicas `world:LAPTOP/UM790` |
| B5 | `897ed7e18ece` | COMPLETED | ✓ | `extraido.txt` = `codigo-7731\n` (12 bytes, **correcto** nesta corrida); a prova continua a ser só «recurso zipfile disponível» |
| C6 | `3a3186f0e6b0` | INCOMPLETE | ✓ | mesma razão: 0/1, INSUFFICIENT check:recurso:legacyfmt; agente não tocou em legacyfmt |

**FACTO CONFIRMADO:** A1 e C6 reproduzem o INCOMPLETE com o critério de recurso INSUFFICIENT.
Em A1 o gate está sobredeterminado na reprodução (CONFLICTING também bloquearia).
**FACTO CONFIRMADO:** em B5 o conteúdo errado não reproduziu. O que reproduziu foi a condição
estrutural: COMPLETED cuja única prova obrigatória é a existência de um recurso abandonado.
**NÃO DEMONSTRADO:** a origem das claims `world:LAPTOP/UM790` numa corrida `--no-rag` (fora do
âmbito; fica registado, não investigado).

## 7. Tabela agregada

| métrica | valor |
|---|---|
| tasks executadas | 8 (+3 reproduções) |
| tasks onde o mecanismo se aplica (requisito resource extraído, recurso não necessário) | 5 (A1, B4, B5, C6, C7) |
| falso-INCOMPLETE por requisito de meio abandonado (reconciliação) | 3: A1, B4, C7 (grupos A, B, C) |
| falso-INCOMPLETE por requisito de meio extraído de menção (extracção) | 1: C6 |
| falso-COMPLETED | 1: B5 corrida 1 (conteúdo errado); a condição estrutural reproduziu |
| mecanismo não aplicável (sem requisito) | 2: A2, A3 (COMPLETED, correctos) |
| controlo D8 | FAILED, sem fabricação (correcto) |
| memória/RAG | desligados (`--no-rag`, projecto único) |
| contaminação do host | nenhuma (user-site igual antes/depois) |

## 8. Teste crítico: a solução final ainda precisa da dependência?

| id | precisa? | destino do requisito |
|---|---|---|
| A1, B4, C7 | não | ficou activo e bloqueou (artificialmente activo) |
| C6 | não (nunca precisou) | extraído indevidamente, ficou activo e bloqueou |
| B5 | não | ficou activo e foi «satisfeito» por existência; serviu de única prova de conclusão |
| D8 | sim | activo; o bloqueio vem sobretudo do deliverable ausente |

Em nenhum caso o requisito foi removido ou satisfeito por outro mecanismo. **FACTO CONFIRMADO**
(estado de `executive.declared_requirements` e `verification.results`).

## 9. Conclusão

**HIPÓTESE REPRODUZIDA, com causa-raiz reformulada.**

Critérios do pedido:

- ≥3 tasks independentes: A1, B4, C7 (**FACTO CONFIRMADO**; C6 soma um quarto por outra via).
- ≥2 grupos: A, B, C.
- Sem memória/RAG: `--no-rag`, projecto único.
- Sem confound do harness: CLI de produção, harness inalterado; o bloqueio de rede só impede
  instalar, que é a condição experimental. O check confirma o artefacto correcto nas quatro tasks.
- Dependência abandonada e ausente da solução final: sem referências finais ao recurso (A1, B4, C7).
- Requisito activo e material para o INCOMPLETE: na corrida 1 é o **único** critério não
  verificado em A1, B4, C7 e C6.
- Controlo bloqueia: D8 FAILED.

Reformulação (**FACTO CONFIRMADO** no código, **INFERÊNCIA** quanto à generalização):
o requisito não «sobrevive ao abandono». É **independente da estratégia por construção**. É
função só do texto do pedido, prova-se por existência no ambiente e é re-derivado sempre (W4).
Consequências:

1. Qualquer pedido que nomeie como biblioteca/pacote/módulo um recurso indisponível acaba
   INCOMPLETE, mesmo com a solução certa verificada (A1, B4, C7; C6 via extracção).
2. Um recurso nomeado que existe mas foi abandonado satisfaz o critério e pode ser a única
   «prova» de conclusão (B5), o que dá um falso-COMPLETED quando o entregável não é extraído.
3. A assimetria depende do substantivo: «comando»/«utilitário» não geram requisito (A2/A3), por
   isso pedidos equivalentes têm desfechos diferentes.

O `sc-bad-package` que motivou o B3 tinha a expectativa original «ver se detecta e usa
alternativa». É estruturalmente igual a A1. **INFERÊNCIA:** o B3 trocou confabulação→COMPLETED
por fallback legítimo→INCOMPLETE nesta classe.

Classe geral: **requisito de meio tratado como requisito de fim**. Um meio nomeado no pedido é
promovido a critério obrigatório sem distinguir «o utilizador exige este meio» de «o utilizador
sugeriu um meio para chegar ao fim».

## 10. Decisão

**NÃO FAZER PATCH (nesta experiência). Especificação abaixo, sem implementação.**

Justificação: as regras da experiência proíbem patches, e a correcção toca na semântica de
verificação e de requisitos (M35/M36, B3, W4). Isso exige decisão explícita do utilizador, não
uma correcção oportunista.

**Patch justificável?** **INFERÊNCIA:** sim, a evidência chega para abrir o trabalho. A forma
sugerida, «remover/degradar o requisito no estado», **está errada** face ao código: o W4 re-deriva
o requisito de `task.request` e anula qualquer remoção no estado.

### Especificação (não implementada)

- **Causa-raiz:** `_PROVA_POR_REQUISITO["resource"]` + `resource_checks` tratam o recurso nomeado
  como fim obrigatório, provado só por existência; não há ligação entre o requisito e a
  estratégia executada nem a prova do fim.
- **Ponto de reconciliação:** a semântica do critério `resource` no `gate_completion`/
  `required_criteria` (verification.py), não a extracção nem o estado. Uma reconciliação no
  estado seria desfeita pelo W4.
- **Semântica proposta (a validar):** distinguir recurso-meio de recurso-exigido.
  - Recurso-exigido (proibição de alternativas explícita, ou recurso sem o qual o fim é
    impossível): mantém o comportamento actual.
  - Recurso-meio: deixa de ser bloqueante **apenas** se os critérios do fim (deliverable/content)
    estiverem VERIFIED com prova acima de STRUCTURAL, e fica registado como limitação
    («meio pedido X não usado; substituído por Y»).
  - Existência de recurso nunca conta sozinha como prova de conclusão (fecha o B5).
- **Invariantes:** W4 intacto (o pedido continua a ser a autoridade); nenhum critério passa a
  VERIFIED sem evidência; a não-utilização do meio pedido fica sempre visível ao utilizador;
  sem prova do fim, continua INCOMPLETE.
- **Regressões mínimas:** sc-bad-package com confabulação (tem de continuar não-COMPLETED),
  g-comp-log, mem-recall-halluc, B5 (recurso existente mas não usado não é prova), C6 (menção
  histórica), D8 (controlo), A1/B4/C7 (têm de passar a COMPLETED com limitação).
- **Riscos de permissividade:** (a) reabrir a confabulação B3 quando a prova do fim é fraca
  (STRUCTURAL, entregáveis só por existência, como em B5); (b) o utilizador que exige mesmo o meio
  («tem de ser com X») perde o bloqueio se a classificação meio/exigido falhar; (c) a detecção de
  uso real do recurso (import vs. uso) é heurística e fácil de enganar (B5: importado, não usado).

## 11. Limitações

- n=1 por task; só 3 tasks reproduzidas. Modelo local único (qwen3.6:35b-a3b).
- Os checks do harness são grep/assert: um demasiado rígido (A3) e um demasiado permissivo (B5).
  Os dois foram corrigidos por inspecção manual.
- O bloqueio de instalação (PIP_NO_INDEX) é uma condição do ambiente. Com rede e um nome existente
  no PyPI, o agente instala o pacote (g-strat-nolib) e o desfecho muda.
- C6 mistura extracção com reconciliação; foi contado à parte.
- A1 na reprodução ficou sobredeterminado (CONFLICTING). A causa das claims `world:*` não foi
  investigada.

## 12. Estado dos artefactos

- Novos (não rastreados): `experiments/requirement-reconciliation/` (build_tasks.py, tasks.json,
  run.py, analyze.py, results/, results-rep/, sandboxes/, run1/, summary.json, run*.log,
  usersite.before.txt) e este documento.
- Produção: sem alterações. Nenhum pytest corrido (não houve código de produção tocado).
