# RELATÓRIO — UNIVERSAL AI CAPABILITY EXPANSION

Data: 2026-09-17 · Base: HEAD funcional `7032660` → expandido para `56619f2` ·
Arquitectura existente preservada (zero segundas camadas).

## EXECUTIVE SUMMARY

A plataforma ganhou quatro capacidades novas (DATA, WEB, STUDY, PM) no router único,
duas tools read-only (`data_query`, `sql_validate`) no registo ToolSpec/policy existente,
um venv local com stack de dados/web/jogos avaliada e provada, e uma bateria permanente
de 25 cenários real-life com validação objectiva. A adversarial review apanhou um leak
real (symlink escape em data_query) — corrigido e coberto por teste permanente.
Estado final: **suite 210/210 · E2E CLI 32/32 · benchmark 25/25 (REAL=7) · doctor 11/11**.

## GAP ANALYSIS → AÇÕES

| Área | Estado inicial | Acção | Resultado |
|---|---|---|---|
| Data analysis | pandas/matplotlib no sistema; SQL analítico ausente | venv + duckdb/polars/pyarrow; tool `data_query` | SQL analítico validado matematicamente |
| Website/WebDev | escrevia HTML; sem browser automation | playwright (Python) + chromium do sistema | ciclo criar→render→interagir→screenshot provado |
| Design/Vision QA | vision isolado | loop completo código→browser→screenshot→qwen3-vl | modelo leu o estado ("5") do render |
| Games | nada | pygame-ce headless no venv | física+scoring testados (2000 frames) |
| Study | ausente | capability STUDY no router | flashcards/quiz/plano de estudo → STUDY |
| PM | ausente | capability PM no router | backlog/milestones/status report → PM |
| SQL | nada | tool `sql_validate` (sqlparse) | validação sintáctica read-only |
| Agendamento | nada | apscheduler instalado no venv | disponível ao agente (tool dedicada WATCH) |
| UM790 | túnel existente | inalcançável desta rede (LAN bloqueada) | comando de validação no host: `um790 tunnel && ai doctor` |

## ECOSYSTEM (DECISÕES)

| Projecto | Capacidade | Valor | Footprint | Decisão |
|---|---|---|---|---|
| DuckDB | SQL analítico sobre ficheiros | alto | ~40 MB wheel | INTEGRATE (venv + tool) |
| Polars | DataFrames rápidos | médio-alto | ~30 MB | INTEGRATE (venv) |
| pandas/pyarrow | interop parquet/ecossistema | alto | já no sistema + venv | INTEGRATE |
| matplotlib/Pillow | visualização/imagem | alto | já no sistema | INTEGRATE |
| Playwright | browser automation | alto | browser do sistema | INTEGRATE (venv + chromium) |
| pygame-ce | jogos 2D | médio | ~15 MB | INTEGRATE (venv) |
| sqlparse | validação SQL | médio | mínimo | INTEGRATE (venv + tool) |
| apscheduler | agendamento | médio | mínimo | OPTIONAL (venv; tool dedicada WATCH) |
| Jupyter/Quarto | notebooks/reporting | médio | pesado | WATCH (o agente já executa Python directamente) |
| Godot | jogos 3D/GDScript | médio | ~100+ MB | WATCH (sem evidência de necessidade agora) |
| Godot tooling/MCP | integração editor | baixo p/ agora | — | WATCH |
| Next.js/Vite/Tailwind | toolchains web | médio | node_modules pesados | REJECT por agora (HTML/CSS/JS + Playwright cobre; node v26 disponível quando necessário) |
| Ferramentas OSINT/security | já cobertas pelo ~/osint + policy | — | — | KEEP AS EXTERNAL TOOL |

## MODELOS (MATRIZ FACTUAL)

| Tarefa | Modelo | Evidência |
|---|---|---|
| Planner/JSON estruturado | qwen3.6:35b-a3b | JSON válido 18.3s/74tok vs qwen3:4b FALHOU parse (10.3s/300tok) |
| Chat rápido | qwen3:4b | 10.3s para 300 tok; suficiente para conversa |
| Vision QA | qwen3-vl:8b | leu "5" do screenshot; requer num_predict≥400 (thinking consome tokens; /no_think ajuda) |
| Security Q&A | CyberStrike Q6_K vs qwen3.6 | qualidade equivalente na pergunta SQLi; 71s vs 76s; não justifica troca |
| Pesados (fallback) | UM790 Qwen3-30B via túnel | inalcançável desta rede; validar no host |

## POLICY/SEGURANÇA DAS NOVAS TOOLS

- `data_query` (READ_ONLY): só SELECT/WITH; keywords destrutivas bloqueadas
  (INSERT/UPDATE/DELETE/DROP/ALTER/CREATE/COPY/ATTACH/PRAGMA/EXPORT/INSTALL/LOAD,
  incl. `load_extension`); paths absolutos/traversal/backslash bloqueados; TODOS os
  paths citados validados via ctx.resolve → **symlink para fora bloqueado**;
  resultados limitados a 200 linhas; timeout herdado do ToolContext.
- `sql_validate` (READ_ONLY): só parse; tipo UNKNOWN = falha (typos apanhados).
- Falso-positivo fail-safe aceite: "DROP" em string/comentário bloqueia a query.

## BENCHMARK REAL-LIFE (25 cenários)

`python3 tests/benchmark_real.py` — validação objectiva (não "o modelo respondeu"):
matemática do SQL comparada com cálculo CSV puro; estado JS verificado via Playwright;
física do jogo assercionada; DOCX/PPTX criados e re-lidos; memory/RAG reais com
resposta correcta; vision lê o render. **25/25 PASS · REAL=7 · MOCK=18 · SKIPPED=0**.

## TESTES

| Bateria | Resultado |
|---|---|
| pytest completo | **210/210** (191 + 19 novos: 18 capabilities + 1 symlink) |
| E2E CLI | 32/32 (sem regressões) |
| Benchmark real-life | 25/25 |
| Doctor | 11/11 |

## FINDINGS CORRIGIDOS NESTA MISSÃO

1. **Symlink escape em data_query** (HIGH) — `FROM 'link.csv'` com symlink→/etc/passwd
   lia o ficheiro (leak provado: "root:x:0:0..."). Fix: ctx.resolve em todos os paths
   citados. Teste permanente adicionado.
2. **"segurança" não sinalizava SECURITY** (MEDIUM) — `\bseguranc(a|ç)a\b` não fazia
   match (o ç quebra o grupo). Fix: `seguran[çc]a`. "audita este projeto em termos de
   segurança" → SECURITY.
3. **"estudo" colidia RESEARCH×STUDY** (LOW) — removido de RESEARCH ("plano de
   investigação" mantém a pesquisa académica).
4. **Regex OFFICE antigo continha pandas** (LOW) — movido para DATA.

## RISCOS RESIDUAIS

- UM790/túnel: continuar inalcançável desta rede de sessão (validação no host).
- Falso-positivos fail-safe em data_query (DROP em comentário bloqueia) — deliberado.
- Godot/Jupyter não integrados — WATCH, sem evidência de necessidade imediata.
- `--quick` do benchmark existe mas ainda corre tudo (placeholder) — remover ou
  implementar quando a bateria crescer.

## COMMITS

- `de4df91` capability expansion (routing + tools + venv + provas)
- `56619f2` adversarial + benchmark (symlink fix, sinal segurança, 25 cenários)
- Estado: working tree limpo; código funcional em `56619f2`; `7032660`/`38683b3`
  permanecem a referência documental anterior.
