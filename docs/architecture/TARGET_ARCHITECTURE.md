# TARGET ARCHITECTURE — LUNA (2026-09-21)

Base: o que existe (módulos citados são reais, auditados) + os deltas da GAP_ANALYSIS
[entre colchetes]. Quatro planos, contratos explícitos entre eles — nenhum plano fala
directamente com o interior de outro.

```
══════════════════════ CONTROL PLANE ══════════════════════════════════════
  MISSION (operator)  [NOVO: mission_id, alvos, âmbito rede/dados/credenciais,
        │              expiração, escalada — machine-enforced]
        ▼
  routing.py (intenções, 0ms) ──► catalog.py+broker.py (Plan FAST/DEEP,
        │                          placement, exec_class, agents)
        ▼                          ▼
  hierarchy.py (M28: subgoals/ │  executive.py (M10: goal, critérios)
  dependências/replan)         │  world.py (M11: estado do mundo, TTL)
        │                      │  adaptive_planner.py (M16, M34 em curso)
        ▼                      ▼
  execution_controller.py (M17 budgets)  policy.py+contracts.py (PolicyEngine:
        │                                 ÚNICA autoridade ALLOW/CONFIRM/DENY)
        ▼
  runtime.py (loop: planner → tool → policy → validation → self-review)
        │   team.py (TeamCoordinator: PLANNER/SPECIALIST/RESEARCHER/OPERATOR/CRITIC)
══════════════════════ INTELLIGENCE PLANE ═════════════════════════════════
  LLM slots (config/catalog): general=qwen3.6:35b · security=cy4k · vision ·
  embed=bge-m3 · stt · tts — via llm.py (OpenAI-compat → Ollama Vulkan iGPU)
  epistemic.py (M12: FACT→CONFLICTING, TTL por tipo) ◄── evidência de TUDO
  research.py (M25: pergunta→fonte→evidência→claim→verificação) [web provider
    sob Mission: único caminho externo de investigação]
  knowledge.py+memory.py+memory_governance.py (M14): Qdrant ÚNICO (kb_hybrid,
    ai_memory, ai_documents, ai_skills) — UM790 via túnel, degradação provada
  world model entities.json · outcome_learning (M20) · failure_intelligence (M19)
══════════════════════ CAPABILITY PLANE ═══════════════════════════════════
  tools.py FROZEN core (10) · mediatools.py (percepção 6) · sectools.py (26:
    RECON/ENUM/WEB/OSINT/IDENTITY/WIFI/FORENSICS/MALWARE/RE/TI) · MCP overlay
    (registry.json default-deny; activação por Missão) · [futuros: lab tools,
    impacket/volatility/radare2 quando instalados]
  Cada tool: ToolSpec(risk, read_only, schema, preview/postcondition, idempotent)
══════════════════════ EXECUTION PLANE ════════════════════════════════════
  HOST laptop (única máquina de execução real) · jobs.py (bg tasks, mesmo runtime)
  netns clearnet + sandboxes por-app (veth; RFC1918 blackhole) · Tor · WG surfshark
  [NOVO lab fabric: podman rootless + netns descartável; KVM/VMs em fase posterior]
  UM790: SÓ conhecimento (Qdrant/sparse/rerank) + heavy batch futuro — nunca execução
  de missão · USB Tails/arsenal (fora do plano de execução)
```

## Fluxos explícitos
- **Missão**: MISSION → authorize(scope) → plan → [prepare/preview (M18 simulation)] →
  policy → execute → observe (EventLog) → verify (validation execution/content) →
  adapt (M17 replan/M19 repair) → complete → reflect (Executive/M20) → report.
- **Modelo**: runtime → set_model_overrides(catalog) → llm.model_for(task) → Ollama.
  Uma só fonte efectiva de verdade (circuito fechado no HEAD).
- **Tool**: next_action lê _tools_doc(registry completo, 42) → ToolSpec.run(argv) →
  ctx.emit(structured) → policy decide SEMPRE antes, pelo effective_risk.
- **Evidência**: tool output/fonte → epistemic (tipo, observed_at, TTL) → claims →
  memory_governance gates → ai_memory (nunca auto-write directo do LLM).
- **Lab** [alvo]: Mission(network scope=lab netns) → create → targets → health →
  test (sectools) → collect → destroy → verify. Reproduzível por manifest.

## Fronteiras de segurança (invioláveis)
1. PolicyEngine é a única autoridade; Mission RESTINGE, nunca expande.
2. EXTERNAL/PRIVILEGED/DESTRUCTIVE → CONFIRM no STANDARD; Mission não salta gates,
   só define o âmbito dentro do qual a confirmação fricção-zero é legítima.
3. Segredos nunca entram em memória/RAG/ficheiros (looks_secret + redact, simétrico).
4. UM790 = dados de conhecimento, nunca segredos de missão; túnel fechado = degradação,
   nunca erro.
5. Lab nunca partilha netns com clearnet; alvos externos exigem Mission com alvos
   nomeados + expiração.

## Caminhos de falha → recuperação
| Falha | Detecção | Recuperação |
|---|---|---|
| LLM indisponível | doctor/LLM check | task FAILED honesta; retry do operador (nunca degrada para modelo invisível) |
| Túnel UM790 | doctor/TUNEL WARN | RAG denso-só (provado); aviso no EventLog; `um790 tunnel` |
| Tool repetidamente falha | M19 (2/capacidade) + M17 (3 consecutivas) | repair → replan → escala → abort honesto |
| Claim contraditório | team conflicts + epistemic CONFLICTING | _round_verifier resolve por validate(), nunca voto |
| Worker de job morre | worker-lock PID:starttime | job resolve FAILED(worker_lost), nunca RUNNING eterno |
| Proposta de evolução | M31-M33 gates anexados | shadow → experiências controladas → reversão |

## Caminhos de benchmark
tests/ (2602+) por PR · benchmark_m24..m33 por missão · next_generation_benchmark
(qualidade) · bench_model.sh (modelos, PRIMARY exige) · [alvo: runner único L0-L5,
nunca self-assigned].

---

**LUNA 2.0:** este documento é histórico (2026-09-21). A especificação corrente, com
mission binding, monólito modular, Model Gateway, maturidade e fases, está em
`docs/architecture/LUNA-2.0-SPEC.md`; decisões em `docs/adr/`.
