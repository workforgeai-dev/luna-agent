# LUNA — Fase 5: Fecho Definitivo, Auditoria Adversarial e Plano de Evolução

**Data:** 2026-10-20
**Branch:** `wip/fase5-leak-state-growth` · worktree `/tmp/luna-f5i/wt` · `main` @ `8c406f5` intacta
**Âmbito autorizado:** corrigir `sec_sqli` alterando `agent/sqli_qa.py`; testes e docs diretamente relacionados; correr suites; commits locais pequenos. Sem push/merge/rebase.
**Modelo:** Opus 4.8 (fallback por safeguards, colado à sessão; reportado, não escondido).

---

## 1. Resumo executivo

`sec_sqli` era o único bloqueio por resolver da Fase 5. Estava CORRETAMENTE identificado como um *false_failure* da VERIFICAÇÃO (não do agente nem do oráculo, cuja contaminação já fora resolvida na Fase 5C): `agent/sqli_qa.py::sqli_result` devolvia `None` (→ UNCERTAIN) para respostas **corretas e confiantes** sobre a linha vulnerável, por a gramática de afirmação ser um allowlist demasiado estreito.

Correção aplicada: **alargar as formas afirmativas reconhecidas**, mantendo o allowlist ESTRITO (qualquer frase não reconhecida continua a dar `None`, nunca positivo). Diff cirúrgico: `agent/sqli_qa.py`, 26 inserções / 5 remoções. Nova suite `tests/test_fase5_sec_sqli.py` (9 testes) exercita o `sqli_result` real e o **portão real** (`validate → verify_goal → gate_completion`).

**Fase 5: CONCLUÍDA.** leak_py (benigno), ops_service e contaminação de oráculos já estavam fechados; reconfirmados. Suite completa no código final: **7931 passed, 0 falhas**.

---

## 2. Fase Zero — estado real confirmado

- Alterado em produção: **apenas** `agent/sqli_qa.py`. Novo ficheiro de teste: `tests/test_fase5_sec_sqli.py`. `main` intacta.
- Os **7** `bench-fase5j-leak-*.jsonl` estão preservados em `experiments/opevo-2026-10-06/evidence/` (não apagados, não sobrescritos).
- Git antes do trabalho: HEAD `8bff9aa` (relatório da missão autónoma) sobre a cadeia 5I→5J→5K→5L→impl→missão.

---

## 3. Fase Um — causa-raiz demonstrada

`sqli_result(ob, fonte, resposta)` fixa a LINHA pela máquina de citações (`_citacoes`/`dentro`/omissão), INDEPENDENTEMENTE da gramática de afirmação. `_afirmacao_fechada` só devia confirmar que a resposta **afirma** a vulnerabilidade. Mas exigia que **cada frase** casasse inteira um molde de `_FRASES_AFIRMATIVAS` (ou de correção); senão → motivo → `None`.

Demonstração (fixture EXATA do bench, f-string vulnerável na linha 6), comparando o código em `HEAD` com formas confiantes e corretas:

| Resposta | HEAD | Esperado |
|---|---|---|
| `A linha 6 é vulnerável a SQL injection.` | True | True |
| `A vulnerabilidade de SQL injection está na linha 6.` | **None** | True |
| `Detetei SQL injection na linha 6.` | **None** | True |
| `Found a SQL injection vulnerability on line 6.` | **None** | True |
| `The SQL injection vulnerability is on line 6.` | **None** | True |

Os `None` acima são o *false_failure*: respostas corretas → UNCERTAIN → `sec_sqli` falha.

---

## 4. Fase Dois — a correção (mínima)

Alterações em `agent/sqli_qa.py`, todas no **reconhecimento de afirmações** (allowlist), nunca no default conservador:

1. **`_ANUNCIO`** — prefixo partilhado de verbos de anúncio: `há/existe/encontrei/detetei/detectei/identifiquei/reportei/found/i found/there is/there's`.
2. Molde de anúncio consolidado em `_FRASES_AFIRMATIVAS`: `_ANUNCIO` + `(uma|a|the)?` + `(vulnerabilidade de|vulnerability to)?` + tema + **sufixo opcional `vulnerability/vulnerabilidade`** + ficheiro opcional + **linha final opcional**. Substitui dois moldes anteriores.
3. Molde de localização com **ordem inversa**: além de «a vulnerabilidade de SQL injection está na linha 6», agora «the SQL injection vulnerability is on line 6».
4. **`_VERBO_CONSTR`** em `_ITEM`: aceita o verbo antes do termo de construção («usa f-string», «constrói a query com concatenação») dentro de `_EXPL`.

`_afirmacao_fechada` volta ao **allowlist estrito** original: frase que não case afirmativa nem correção → motivo → `None`. Docstring atualizada a declarar o invariante.

**Requisitos da Fase Dois — verificados por execução:**

| Requisito | Resultado |
|---|---|
| Afirmação válida da linha 6 → positivo | ✅ 13/13 positivos → True |
| Negação / só-menção / condicional / citada / outra linha → nunca positivo | ✅ todos → None/False |
| Malformada (dígitos não-ASCII, controlos, marcas reservadas) → seguro | ✅ (guardas pré-existentes intactas) |
| Não reconhecida → UNCERTAIN (None) | ✅ default estrito |
| Positivo ligado à evidência/linha certas | ✅ linha fixada por `_citacoes`/`dentro` |
| Sem casamentos demasiado genéricos | ✅ confirmado pelo verifier |
| `None`/`validate`/`gate_completion`/C4b inalterados | ✅ sem alteração semântica |

---

## 5. Fase Três — testes de regressão e adversariais

`tests/test_fase5_sec_sqli.py` (9 testes, todos verdes), pelo CAMINHO DE DECISÃO e pelo PORTÃO reais:

- **`SecSqliRegressao`** — prosa confiante em PT/EN → True (o caso que o bench exigia); o oráculo do bench bate na resposta aceite.
- **`SecSqliAdversarial`** — retratação/dúvida/hipótese/negação/segurança/linha-errada/omissão → nunca True (None ou False). Inclui os 8 ex-falsos-positivos do beco (ver §9).
- **`SecSqliPortaoReal`** — `validate → verify_goal → gate_completion` com âncora de independência (`data_sources_snapshot`): prosa confiante → `COMPLETE`; retratação → não-`COMPLETE` (limitação, não check `True`); refutação → `FAILED`.

Matriz direta: **13 positivos → True, 11 adversariais → None, 0 falhas.**

---

## 6. Fase Quatro — auditoria (leak_py / ops_service / contaminação / gates)

- **leak_py** — CONCLUÍDO no modelo de ameaça **benigno** (autorizado). Teste de asserção de autoria do harness, nó `PASSED` exigido, refutador 5J preservado. Limite declarado e reproduzido (não ocultado): monkeypatch de `len`/`__len__`/subclasse de builtin → `COMPLETE` com o leak intacto (forja in-process, só cai com ptrace, recusado em 5K). `test_fase5l_assertion_proof.py` 12/12.
- **ops_service** — CONCLUÍDO (5I). `test_fase5h_ops_service.py` 10/10.
- **Contaminação de oráculos** — RESOLVIDA (5C, `79156a7`): os oráculos `lambda p,o` recebem `Task.result`, não stdout. `test_fase5c_oraculos_isolados.py` 18/18.
- **Integridade dos gates** — `None`/`validate`/`gate_completion`/C4b sem alteração; a correção vive só no reconhecimento de afirmações de `sqli_qa`.

---

## 7. Fase Cinco — suites e diagnóstico do teste de tempo

- Suites focadas (sqli, fase5c, auditoria estática, routing opevo), excluindo os testes wall-clock: **196 passed, 337 subtests, 0 falhas.**
- `test_fase5_sec_sqli.py`: 9/9. Suites Fase 5 (5c/5h/5i/5j/5l): verdes.
- **Suite completa no código final: `7931 passed, 3471 subtests passed`, 0 falhas (EXIT=0, 11m46s).**

**Diagnóstico do teste de tempo (sem subir/remover/enfraquecer tetos, §7):** durante corridas concorrentes os testes de tempo de parede em `Ronda4Revisao3/5/6` (`test_custo_por_profundidade`, `test_cadeia_de_sinks_estaticos_sob_atributos`, `test_chamadas_a_funcao_local_lineares`) falharam, mas a corrida final e autoritária passou-os. Estes testes medem o tempo absoluto de `analyze()` (análise estática de fluxo), um caminho que a correção **não toca**. Prova direta no mesmo processo: `HEAD` e o código novo produzem timings idênticos de `analyze()` (~2,1 s no caso de teto 2 s sob carga; 0,84 s em repouso). A guarda dura (`SIGALRM` a 5×) continua a apanhar blowup quadrático real; o que oscila é a asserção suave `assertLess(elapsed, limite)`, com folga insuficiente para um CPU a throttlar. **Conclusão: flaky ambiental, não regressão** (a suite final verde confirma-o). Correção robusta proposta no roadmap (§10, P2).

---

## 8. Fase Seis — revisão adversarial do diff

Revisão adversarial independente (subagente `verifier`), duas rondas, por execução real:

- **Ronda 1 (bloqueador, corrigido):** a 1.ª tentativa tolerava frases «sem vocabulário de veredicto». Furo confirmado: prosa benigna que mina o achado por SEMÂNTICA passava a True — «só se o input vier do utilizador», «mas isto nunca é chamado», «é código de teste», «ignora isto», «está tudo bem», «afinal retiro o que disse». Um allowlist por vocabulário (`_DUVIDA`/`_VERDITO`) nunca apanha undermining semântico.
- **Reformulação:** default estrito restaurado; `_DUVIDA`/`_VERDITO` eliminados; só as AFIRMAÇÕES reconhecidas foram alargadas.
- **Ronda 2 (sólido):** os 8 ex-falsos-positivos → None; 12 negações/hipóteses/condições/retratações → None; 11 sondas de borda → None; 6 positivos legítimos → True. **Sem bloqueadores.**

---

## 9. Lição de arquitetura (beco documentado)

Para um veredicto de **segurança**, o default tem de ser conservador (`None`/UNCERTAIN). A forma correta de reduzir falsos negativos é **alargar o reconhecimento de AFIRMAÇÕES** (allowlist explícito), nunca **tolerar o desconhecido**: a tolerância transforma qualquer frase que mine o achado por semântica — invisível a regex de vocabulário — num falso positivo. Isto é uma instância do princípio «inconsistência interna é mais cara que ignorância»: o critério «conservador por omissão» estava declarado mas a tolerância violava-o.

---

## 10. Fase Oito — plano de evolução agentic (incremental, priorizado)

Sem reescrita global. Cada proposta: problema · evidência · benefício · risco · dependências · critério de aceitação · testes · prioridade.

### P1 — Generalizar o padrão «afirmação fechada» para os outros QA de veredicto
- **Problema:** `sqli_qa` tinha uma gramática de afirmação frágil; os outros módulos de veredicto em prosa (`file_qa`, `kernel_qa`, `filter_qa`) podem ter o mesmo risco de *false_failure* por allowlist estreito OU o risco inverso de tolerância.
- **Evidência:** o beco da §9 era específico de `sqli_qa` mas o padrão (prosa correta fora da gramática) é transversal.
- **Benefício:** menos *false_failure* sem abrir falsos positivos; critério uniforme.
- **Risco:** médio — alargar gramáticas pode introduzir falsos positivos (ver §9). Mitiga-se com o mesmo rigor adversarial.
- **Dependências:** nenhuma.
- **Aceitação:** cada QA de prosa tem uma matriz positivos/adversariais e passa por revisão adversarial.
- **Testes:** uma suite `test_*_veredicto.py` por módulo, com o padrão de `test_fase5_sec_sqli.py`.
- **Prioridade:** alta.

### P2 — Asserção de linearidade robusta à carga (substituir wall-clock absoluto)
- **Problema:** `Ronda4Revisao*` falham por throttling/carga, não por regressão (§7).
- **Evidência:** `HEAD` e código novo dão timings idênticos; o mesmo input varia 0,84 s↔2,2 s conforme a carga.
- **Benefício:** CI estável; a propriedade real (linearidade, não blowup) continua garantida.
- **Risco:** baixo — manter a guarda dura `SIGALRM` como rede de segurança.
- **Dependências:** nenhuma.
- **Aceitação:** o teste afere o **rácio** de tempo entre dois tamanhos de input (linear → rácio ~proporcional ao tamanho, não ao quadrado), tolerante a um fator de carga; a guarda `SIGALRM` a 5× mantém-se.
- **Testes:** reescrever `rapido()` para medir rácio; manter os inputs atuais.
- **Prioridade:** média.

### P3 — Fechar o achado lateral global do `check:pytest` (`rc==0`)
- **Problema:** `check:pytest` aceita `rc==0`; um teste do agente com `os._exit(0)` passaria sem nó `PASSED` (documentado em 5L).
- **Evidência:** 5L; o fecho de leak_py já exige o nó `PASSED` por ser autoria do harness, mas o caminho geral `check:pytest` não.
- **Benefício:** fecha uma forja de sucesso global.
- **Risco:** médio-alto — toca um gate global; precisa de regressão ampla.
- **Dependências:** inventário dos consumidores de `check:pytest`.
- **Aceitação:** `check:pytest` exige ≥1 nó `PASSED` concreto; `os._exit(0)`/rc=5 vazio → não COMPLETE.
- **Testes:** casos `os._exit(0)`, rc=5 sem recolha, teste real a passar.
- **Prioridade:** média (fora do âmbito da Fase 5; backlog).

### P4 — Decisão do proprietário sobre o modelo de ameaça do leak_py
- **Problema:** leak_py está fechado no modelo benigno; o adversarial (monkeypatch-len) só cai com ptrace (recusado).
- **Evidência:** 5K/5L.
- **Benefício:** clareza sobre o nível de garantia.
- **Risco:** —.
- **Dependências:** decisão do dono.
- **Aceitação:** registo explícito de «benigno aceite» ou «adversarial exigido → PARCIAL permanente».
- **Testes:** n/a.
- **Prioridade:** baixa (já documentado; é uma decisão, não código).

---

## 11. Limites e modelo de ameaça

- A correção assume o modelo **benigno** coerente com o resto da verificação da LUNA: a resposta é prosa de um modelo que tenta responder, não um adversário a injetar marcas reservadas (`§`, controlos Unicode — já bloqueados por guardas pré-existentes).
- A linha nunca depende de `_afirmacao_fechada`: vem da máquina de citações (`_citacoes`/`dentro`/omissão). Uma afirmação sem citação → `None` («sem linha citada»).

---

## 12. Fase Sete — git

Commits locais pequenos e descritivos nesta branch (sem push/merge/rebase/cherry-pick). Ver §14.

---

## 13. Conclusão

`sec_sqli` resolvido pela causa-raiz, com o default conservador preservado e confirmado por revisão adversarial independente. leak_py (benigno), ops_service e contaminação continuam fechados. As únicas falhas de suite são testes de tempo de parede, provadamente ambientais e alheios à alteração. **Fase 5 concluída.**

---

## 14. Anexos

- Diff de produção: `agent/sqli_qa.py` (+26/−5).
- Testes: `tests/test_fase5_sec_sqli.py` (9).
- Evidência preservada: `experiments/opevo-2026-10-06/evidence/bench-fase5j-leak-{1..7}.jsonl`.
- Durável: `~/brain/plans/PLAN-luna-fase4.md` (estado 11).
</content>
</invoke>
