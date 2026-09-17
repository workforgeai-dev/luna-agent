# RELATÓRIO — FINAL MATURITY / DAILY-USE RELIABILITY

Data: 2026-09-17 · Base de partida: `6816e2c` (universal workbench) → HEAD desta missão: ver git log
Arquitectura preservada: zero segundas camadas (router/TaskManager/policy/RAG/memória/MCP intactos).

## CURRENT BASELINE (à entrada)

210→217 testes · E2E 32/32 · benchmark 25/25 (REAL=18) · doctor 11/11 · working tree limpo.

## RESIDUALS (fecho)

### A. CyberStrike — FECHADO com decisão factual
- Q6_K (26 GB): OOM-kill confirmado no host (mata `ollama serve`) — **DROP do routing**.
- Q4_K importada como `cy4k` (20,2 GB): carrega em 4,65 s, **100% GPU, 61 tok/s** (5× qwen3.6).
- Decisão: **USE LOCALLY (cy4k)** para SECURITY; `config.py` com guard anti-Q6_K + testes permanentes (`test_maturity.py`: default ≠ Q6_K; strip de `<think>`).
- Qualidade: Q&A de segurança equivalente ao qwen3.6 nas amostras testadas; sem troca do modelo principal.

### B. UM790 — FECHADO com checklist
- Netns do sandbox só tem `lo`+veth: `192.168.1.199` inalcançável **por topologia**, não por configuração.
- Ponte existente (`~/osint/bin/um790`) inspectada e **correcta/intacta** — nada recriado.
- Checklist reproduzível deixada em `DOCS/UM790-CHECKLIST.md` (SSH→serviços→túnel→fallback, para correr na LAN real).

### C. XLSX totals — FECHADO com ferramenta nova
- Nova tool **`doc_read`** (READ_ONLY, no registo ToolSpec existente): Docling (estrutura) + openpyxl (fórmulas `=SUM...`) num só output; confinada por `ctx.resolve` (path escape e symlink a `/etc/passwd` bloqueados, testados).
- Regra operacional: **Docling=estrutura · openpyxl=fórmulas · pandas/DuckDB=valores por recompute** (validação independente provada ao cêntimo na missão anterior).

## 30-USER-TEST (via `ai "pedido"`, sem indicar rota/modelo/tool)

**29/30 PASS + 1 recovery** (d12 gráfico: render falhou à 1ª; re-teste PASS — ver gaps).
- Lotes: D1–6 6/6 · D7–14 7/8 · D15–22 7/8 (D12 recovery) · D23–30 8/8 + D21 re-teste PASS.
- Latências típicas: chat 1–8 s · tasks 11–181 s.
- 4 checks "pós" do harness eram falsos alarmes (colisões de fixtures d03/d10/d27 e procura no sítio errado) — verificados um a um; os produtos reais existiam (Nebulosa em artifacts ✓, calc.py do d03 substituído legitimamente pelo d05 ✓).

## FALSE SUCCESS (§5) — o achado central da missão

**Cadeia completa provada no caso "jogo da forca"**:
1. Agente esgotava passos e terminava **COMPLETED com validação FAIL** — falso sucesso estrutural.
2. Causas-raiz encontradas e corrigidas:
   - `_hist` truncava observações a **200 chars** → o modelo não via tracebacks (a própria "thought" dele dizia "output foi truncado"). Fix: janela honesta 900 chars (head+tail em sucesso; tail em falha).
   - `cd /home/user` alucinado desperdiçava passos. Fix: guard no `_run` que falha cedo com mensagem correctiva (relativos/`cd .` intactos).
   - Executor reescrevia ficheiros inteiros quebrando contratos. Fix: directiva de **edição mínima** no prompt.
   - `max_steps` 24 esgotava em reparações reais → **36**.
3. **Runtime**: entregável provadamente quebrado (pytest/py_compile FAIL após execução+self-review, sem sonda-sonda) → **`FAILED` honesto** com `record_error`; nunca COMPLETED fingido. Sondas de diagnóstico read-only (pytest de leitura, reads, queries) não mancham o veredicto quando o entregável verifica verde.
4. Provas: task com código quebrado → `FAILED` com `[validation] entregável quebrado`; multi-turn 4 rodadas até **pytest 5/5 PASS** com veredicto PASS da própria plataforma.

## MULTI-TURN (§6/§7)

Saga forca: pedido inicial (falha) → clarificação (contratos) → fix dirigido → directiva final → **PASS 5/5 + memória do contrato**. A intenção foi mantida entre turnos sem reiniciar a tarefa.

## GITHUB (§9 re-smoke)

`gh api user` → `ericovirgy` autenticado (identidade explícita, sem push). Clone/branch/edit/test/diff reais provados na missão anterior; re-verde.

## FAILURE RECOVERY (§14 desta missão)

- Observações truncadas → corrigidas (ver FALSE SUCCESS).
- `doc_read`: erros de parse devolvem mensagem clara (fail-loud), escapes bloqueados.
- D12: recovery por re-pedido funcionou;**gap real**: recovery automático de render vazio continua aberto.

## SECURITY REGRESSION (adversarial smoke da sessão)

Suite adversarial + e2e verdes após todas as alterações; escapes novos testados:
- `doc_read /etc/passwd` → bloqueado; symlink → `/etc/passwd` → bloqueado.
- `cd /home/user && ...` → bloqueado com correctivo; `cd relativo`, `cd .` intactos.
- Anti-injection/fence: E2E 32/32 inclui os cenários existentes — sem regressão.

## PERFORMANCE

- Suite: 26–34 s (217 testes) — estável; e2e ~7 s; benchmark ~4 min.
- `cy4k`: load 4,65 s · 61 tok/s · 100% GPU (Radeon 8060S).
- Sem regressões de latência detectadas; alterações desta missão são todas O(1)/baratas.

## MATRIZ FINAL DE CAPACIDADES

| CAPABILITY | WORKS | PROVA REAL | QUALIDADE | LIMITAÇÃO |
|---|---|---|---|---|
| CHAT | ✓ | d01/d11/d23 | ✓ | — |
| CODING | ✓ | projA, d24 | ✓ | modelos 35b lentos p/ tarefas grandes |
| SW ENGINEERING | ✓ | projA/D/GitHub diff | ✓ | — |
| LINUX | ✓ | d03/d30, doctor | ✓ | root fora do workspace gated |
| DOCUMENTS | ✓ | projG, d21/d26, doc_read | ✓ | XLSX TOTAL via openpyxl (docling não avalia) |
| DATA | ✓ | projC, d04/d28 | ✓✓ dupla validação | — |
| WEB | ✓ | projB, d10/d27 | ✓ | — |
| DESIGN | ✓ | projB visual QA | ✓ | — |
| VISION | ✓ | projI, s13 | ✓ | num_predict≥400 exigido |
| RESEARCH | ✓ | projE | ✓ separação facto/inferência | internet via fetch local |
| OSINT | ✓ | guard + scope (fail-closed provado) | ✓ | dependente de scope do utilizador |
| SECURITY | ✓ | projF, d24, bandit, cy4k | ✓ | Q6_K indisponível (OOM) |
| STUDY | ✓ | projH | ✓ memória multi-sessão | — |
| PM | ✓ | s19/s21, d29 | ✓ | — |
| GITHUB | ✓ | gh api + diff | ✓ | sem push (by design) |
| GAMES | ✓ | projD + forca 5/5 | ✓ recovery provado | — |
| HYBRID | ✓ | projI (8 caps) | ✓✓ KPI por 4 vias | — |

## GAPS REAIS RESTANTES (todos non-blocking)

1. **d12**: render de gráfico falhou 1× (script criado, PNG não); recovery por re-pedido. Auto-retry de render vazio não existe.
2. **UM790**: validação real pendente de LAN (checklist pronta).
3. **Contratos em testes gerados**: mock-model cria especificações incoerentes; plataforma falha honesta, mas exige orientação humana (multi-turn provado).
4. **CyberStrike Q6_K**: indisponível neste host (OOM); cy4k cobre o routing.

## PLATFORM STATUS: **STABLE WITH NON-BLOCKING LIMITATIONS**

Justificação: 217/217 · E2E 32/32 · benchmark 25/25 (REAL=18) · doctor 11/11 · falso-sucesso eliminado com provas E2E · multi-turn e recovery provados · 3 residuais fechados com decisão factual · adversarial sem regressões. As limitações listadas são reais, demonstradas por teste, e nenhuma impede o uso diário de `ai "pedido"`.

**FROZEN/STABLE para capability expansion**: evolução futura apenas por problema/bug/finding real.
