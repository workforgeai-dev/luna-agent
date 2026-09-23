# LUNA-SECTOOLS — Bridge capacidade→ferramenta (M-A)

Data: 2026-09-21. Base: auditoria read-only de `docs/architecture/CURRENT_STATE.md` (gap G1).
Estado: **IMPLEMENTED_AND_VERIFIED** (21 testes novos, 2602 passed na suíte total).

## Problema
O agente razoava sobre capacidades mas só executava as tools do core (ficheiros, shell,
media). As ~33 ferramentas de segurança/OSINT já instaladas no host (nmap, nuclei, msf à
parte, spiderfoot, hashcat, …) eram invisíveis ao planner: ou não eram usadas, ou eram
usadas por `run` com risco classificado por regex de comando genérico — pior classificação
do que a declaração por efeito real.

## Desenho (composição, não substituição — §3 do brief)
- `agent/sectools.py`: catálogo declarativo (`SecToolDef`) + `_run_sectool()` genérico +
  `register_sectools(registry)` + `sectool_status()`. Mesmo padrão de
  `mediatools.register_media_tools`: registo ADITIVO, core FROZEN intacto.
- Nomes VERBAIS por capacidade (`net_scan`, `osint_usernames`, `yara_scan`), nunca o
  executável — o binário é detalhe trocável.
- Risco por efeito: falar à rede = `EXTERNAL` (confirma no STANDARD); análise local de
  ficheiro = `READ_ONLY`; crack local (escreve potfile fora do workspace) = `SAFE_WRITE`.
  A decisão contínua a ser do `PolicyEngine` — nada aqui atalha policy.
- `subprocess` argv directo, SEM shell; ficheiros confinados ao `ToolContext` (fuga =
  `ToolError`); wordlists de sistema só lidas; `extra` aceita flags livres (um elemento =
  um argv, sem injecção possível).
- Ausente no sistema = NÃO registado (ausência honesta; nunca erro a meio de task).
  REPLs interactivos (msfconsole, gdb) e tools que exigem root (tcpdump, responder) não
  são registadas — ToolSpec é one-shot com timeout. Ficam no inventário do doctor como
  disponíveis-manuais.
- Exit codes especiais declarados (ex.: `clamscan` exit 1 = ameaças = scan OK, nota
  prefixada — nunca um falso-fail que o planner aprenderia a ignorar).
- Canal estruturado: `ctx.emit("sectool", tool, capability, exit)` — evidência que o
  runtime já sabe drenar (mesmo canal do M26.1).

## Superfície
- 26 ToolSpecs em 10 capacidades: RECON, ENUMERATION, WEB, OSINT, IDENTITY, WIFI,
  FORENSICS, MALWARE_ANALYSIS, REVERSE_ENGINEERING, THREAT_INTELLIGENCE.
- `AI_SECTOOLS=0` = kill-switch do operador (nenhum registo; as ferramentas continuam no
  PATH como sempre estiveram).
- `ai doctor` ganhou o check `SECTOOLS` (presentes por capacidade + ausentes).

## O que NÃO é (limites honestos)
- Não é automação de missões ofensivas: cada tool é gated por policy e nenhuma noção de
  alvo autorizado existe ainda (isso é a missão M-C, mission authorization).
- Não é garantia de qualidade de output: o resultado da ferramenta é EVIDÊNCIA — a camada
  epistémica (M12) é quem classifica.
- Não instala nada: `sectool_status()` lista o que falta (hoje: zero ausentes neste host).

## Testes (tests/test_sectools.py, 21)
Contrato de registo (presente-only, nunca sobrescreve, unicidade, read_only⟺READ_ONLY,
idempotent só em read-only, `[CAPABILITY]` na descrição) · semântica de policy
(STANDARD: ALLOW read-only / CONFIRM EXTERNAL; CAUTIOUS: confirma tudo não-read-only) ·
comportamento com binário fake (stdout/stderr, exit inesperado, exit esperado com nota,
timeout, binário ausente, arg obrigatório, fuga de workspace, emit estruturado, mode
inválido do gobuster, extra) · integração no runtime real + kill-switch + `file` real.

## Verificação executada (não assumida)
- `pytest tests/test_sectools.py`: 21/21.
- Suíte total com AI_STATE isolado: 2602 passed / 3 failed / 21 skipped; os 3 falhados
  (m17 ×1, m20 ×2) falham IGUALMENTE sem este wiring (provado por `git stash` push/run/
  pop) — pré-existentes, dependentes de LLM loopback inacessível do sandbox de auditoria.
- `ai doctor` no host: `✓ SECTOOLS OK — 26 ferramentas (10 capacidades)`.
- Runtime real: 42 tools no registo combinado (10 core + 6 media + 26 sectools); o doc do
  planner lista todas com risco e capacidade.
