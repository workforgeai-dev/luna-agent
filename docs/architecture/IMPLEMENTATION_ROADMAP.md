# IMPLEMENTATION ROADMAP — 2026-09-21

Ordem por dependência. Cada fase segue IMPLEMENT→TEST→SECURITY→BENCHMARK→REGRESSION→
DOCUMENT. Estado inicial: M-A FEITO (sectools), tudo o resto por fazer.

## F0 — Verificação no host (M-D) · P1 · ~30 min, zero código
- OBJECTIVE: fechar a incógnita do sandbox; baseline verde é pré-condição de tudo o resto.
- BASELINE: 2602 passed / 3 failed (sandbox-only, provado por stash).
- CHANGES: nenhum código. Correr no shell do host: pytest completo; `ai doctor` (LLM/EMBED
  OK esperados); inspect nft ruleset (read-only, com sudo); `bench_model.sh` re-bench.
- TESTS: 2605/2605 esperado (3 flaky LLM-dependent incluídos).
- SECURITY: regras de firewall documentadas em OS_SECURITY_AUDIT.md (§ pendente).
- BENCHMARK: refresh PRIMARY do catálogo se números divergirem >10%.
- ROLLBACK: n/a (nenhuma mutação).
- DoD: nota em CURRENT_STATE §"Verificação de testes" com resultado do host.

## F1 — Mission authorization + session zero (M-C/G3+G4) · P1
- OBJECTIVE: fronteira de autorização machine-enforced; teardown verificável.
- BASELINE: policy por-tool só; sem objeto missão; sem session begin/end.
- CHANGES: `agent/missions.py` (NOVO: MissionSpec — mission_id, operator, targets,
  allowed/excluded ops, network/data/credential scope, start/expiration, escalation;
  store JSON atómico em state/missions/); gate em `policy.py::decide` (sectools EXTERNAL
  exige Mission compatível — alvo dentro do scope e dentro da validade; fora → CONFIRM
  mesmo em AUTONOMOUS); `ai session begin|end|verify` (teardown: swap clear? logs?
  netns? /tmp? relatório do que FOI verificado vs. o que NÃO é destrutível — honesto).
- FILES: contracts.py (MissionSpec), missions.py (novo), policy.py (1 gate), cli.py,
  bin/ai; EventLog para `mission.checked`.
- INTERFACES: MissionSpec TypedDict/dataclass; policy.decide recebe mission opcional
  (kwargs, compatível com chamadas existentes).
- MIGRATION: aditivo; sem mission definida o comportamento actual mantém-se exacto
  (sectools EXTERNAL → CONFIRM como hoje).
- TESTS: mission expirada → DENY; alvo fora do scope → CONFIRM; AUTONOMOUS sem mission
  NÃO salta gate; session verify produz itens verificados.
- SECURITY TESTS: tentativa de expansão de scope programática; mission compartilhada
  entre tasks; credenciais fora de scope.
- BENCHMARK: cenários de autorização no next_generation_benchmark.
- ROLLBACK: kill-switch AI_MISSIONS=0 → gate inerte (comportamento actual).
- DoD: EXTERNAL sem mission = CONFIRM (testado); session end imprime verificação real.

## F2 — Lab fabric MVP (M-B/G2) · P1
- OBJECTIVE: cenário descartável reproduzível: create→health→test→collect→destroy→verify.
- BASELINE: podman 6.1.2 rootless, netns, KVM — zero ciclos.
- CHANGES: `agent/lab.py` (NOVO) + `ai lab up|status|down|verify --scenario <f>`:
  manifest YAML/JSON (rede podman + alvos container + serviços + checks); alvos locais
  (DVWA-like/Juice-Shop container rootless, sem cloud pull por omissão); sectools contra
  os alvos; destruição + verificação (containers/redes/volumes zero, no netns certo).
- FILES: lab.py, cli.py, scenarios/*.json, tests/test_lab.py.
- INTERFACES: LabScenario dataclass; usa ToolSpec registry (alvo é alvo local → policy
  EXTERNAL mesmo assim,Mission do F1 com network scope do lab).
- MIGRATION: nenhum (novo subsistema fora do core).
- TESTS: e2e up→health→file_id/net_scan(container)→down→verify; fuga de rede bloqueada.
- SECURITY: lab nunca em clearnet netns; podman rootless; sem privileged containers.
- BENCHMARK: tempo up→health; verificação de isolamento 100%.
- ROLLBACK: `ai lab down --all`; AI_LAB=0 kill-switch.
- DoD: um cenário corre e destrói com verificação verde, 2× consecutivas.

## F3 — Provedor web do OSINT (G8) · P2
- OBJECTIVE: research.py sai de slot vazio: fetch externo UNICA saída de rede da
  investigação, sob Mission + allowlist + proveniência.
- CHANGES: provider concreto em `agent/research.py::web_providers()` (urllib, timeout,
  allowlist de domínios, User-Agent fixo, tamanho máx, cache local); conteúdo entra como
  WEB_SOURCE (observed_at=data publicação se conhecida, nunca FRESH por download).
- TESTS: provider fake; HTML hostil com instruções → DADOS não instrução; domínio fora
  da allowlist → recusa; sem Mission → CONFIRM.
- SECURITY: injection de HTML; SSRF (nenhum IP privado na allowlist); secrets no HTML
  nunca promovem.
- ROLLBACK: allowlist vazia = comportamento actual (slot vazio).
- DoD: uma pergunta de investigação corre fim-a-fim com fontes agrupadas por
  independência (M25) e tecto EVIDENCE_SUPPORTED (nunca FACT).

## F4 — Higiene pendente (G6/G7) · P2
- doctor: docstring honesto ou implementar resto do --fix; ligar/rejeitar _fix_corrupt
  explicitamente. MODELOS check estendido ao catálogo (detecta drift VISION).
- Confinamento-ao-workspace: consolidar 1 implementação (ou documentar as 3 com testes
  que fixam a equivalência).
- Catalog drift: pull qwen3-vl:30b-a3b + bench, ou rebaixar entrada com justificação.

## F5 — P3 (após F0-F4)
Benchmark runner L0-L5 · UM790 watchdog no proactive (M24) · activação MCP 1-a-1 ·
instalar volatility3/radare2/binwalk/impacket e registar em sectools · KVM VMs (Windows
eval + AD lab) só quando podman-MVP for insuficiente.

## Regra transversal
Nenhuma fase toca: LUKS/boot, netns topology, FROZEN core sem testes, state/ existente,
MODEL-CATALOG sem BENCH, trabalho M34 da outra sessão (adaptive_planner.py).
