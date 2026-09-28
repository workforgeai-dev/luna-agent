# STACK ROUTING — que agente para quê (auditoria 2026-09-22,
# actualizado 2026-09-28)

Fonte da evidência: auditoria da stack (configs em ~/.claude, ~/ai; consumo
medido em ~/brain/journal/usage-*.md).

**Alteração 2026-09-28**: OpenCode, Codex, OmniRoute, Codebuff, Freebuff e
Antigravity foram removidos do sistema (ecosystem cleanup; backup em
~/ai-cleanup-backup-20260928/). As linhas abaixo que os nomeavam passam a
apontar para o que existe: LUNA local (`ai`) e Claude Code. A adenda no fim
do documento é registo histórico da auditoria de 2026-09-22 e mantém-se como
tal — não descreve ferramentas instaladas.
Regra de decisão: **qualidade × custo × velocidade × segurança**, um único
ponto de entrada continua a ser `ai`.

## Ordem de resolução (o código decide primeiro)

1. **Determinístico** — regex/heurística (routing.py, wants_chat, broker):
   0 ms, 0 custo. Já implementado na LUNA: é o padrão a manter.
2. **Local (Ollama)** — qwen3.6:35b-a3b (22 GB, ~75 tok/s) para tudo o que é
   raciocínio/coding normal; cy4k (29 GB) para segurança; qwen3-vl:30b-a3b
   para visão. Custo marginal 0.
3. **Claude Code (pago)** — só o que exige raciocínio de topo: arquitectura
   difícil, debugging complexo, refactors multi-ficheiro, review de alto
   risco. Sonnet por defeito, Opus sobe por mérito.
4. **Subagentes do Claude Code** (`researcher`, `scout`, `librarian`,
   `browser`) para investigação e leitura ampla, ao modelo de cada agente.

## Tabela por tarefa

| Tarefa | Ferramenta | Modelo | Porquê |
|---|---|---|---|
| Exploração do repo | LUNA `ai` (rg/fd determinístico) | nenhum | 0 ms, 0 tokens |
| Localizar ficheiros/símbolos | LUNA ou subagente `scout` (haiku) | haiku | haiku custa cêntimos; LUNA se offline |
| Chat/explicações | `ai chat` (aichat, qwen3.6 local) | local | 0 custo |
| Coding normal | LUNA `ai` (rota CODING) | qwen3.6 local | 0 custo, ~75 tok/s medidos |
| Coding complexo | Claude Code | sonnet | melhor qualidade/tok pago |
| Refactoring multi-ficheiro | Claude Code | opus (se o sonnet falhar) | janela + raciocínio |
| Debugging difícil | Claude Code | opus | onde erros custam mais |
| Testes (correr) | hook `stop-run-tests` (determinístico) | nenhum | já automático |
| Security review | subagente `sec-review` (claude) ou LUNA `ai hack` (local) | opus quando há exposição real; cy4k para triagem local | risco-proportionate |
| OSINT/pentest (autorizado) | LUNA `ai osint` (cy4k local) | local | scope-gated, offline |
| Arquitectura | Claude Code (plano) | opus | decisão de topo |
| Documentação | LUNA `ai` (rota DOCS) | local | tarefa de formato |
| Git | subagentes/hooks determinísticos | nenhum | já implementado |
| Research web | subagente `researcher` | sonnet | fontes verificadas, fora da janela principal |
| Planning | LUNA `ai` (planner) ou subagente `Plan` | qwen3.6 local / sonnet | local primeiro |
| Implementation | LUNA `ai` (local), Claude Code se crítica | — | subir só se falhar |
| Final review | subagente `verifier` (obrigatório no CLAUDE.md) | sonnet | independente do autor |

## Limites e guardrails (existentes, mantidos)

- Tecto diário de Claude Code: $25 (hook `budget-guard.sh` existe mas está
  DESACTIVADO a pedido em 2026-09-22; reactivar removendo a linha `exit 0`).
- Auto-compact a 160k (era 400k): menos cache-read pago, mesmo trabalho.
- MCPs: a LUNA tem overlay próprio (~/ai/mcp/registry.json) com risk-levels
  por tool — fonte única de política.
- O que NÃO mudar: policy de risco da LUNA (READ_ONLY→DESTRUCTIVE),
  guard-big-read/guard-bash-bomb/stop-run-tests, subagentes do Claude Code,
  overlay MCP da LUNA, e o princípio "um só core" de ~/ai/NOTAS.md.

---

# ADENDA — auditoria do ecossistema (2026-09-22, 2.ª missão)

> HISTÓRICO. As entradas de Codex e OpenCode descrevem ferramentas removidas
> em 2026-09-28; ficam pelo raciocínio, não como instruções operacionais.

- **Serena**: corrigida a entrada MCP de `~/.claude.json` (projecto `/home/elromeu`):
  `start-mcp-server --context claude-code` (antes: sem context → 53 tools duplicando
  nativas). Dashboard deixa de abrir browser no arranque (`serena_config.yml`).
  Fonte: docs oficiais oraios.github.io/serena (contexto claude-code desactiva
  duplicações; versões recentes de CC/Opus têm viés contra tools Serena — iniciar
  sessões Serena com "activa o projecto com Serena" quando quiseres usá-la).
- **Claude Code**: 2.1.227 instalado vs 2.1.278 no npm (51 patches atrás,
  auto-update off). Actualizar quando conveniente: `claude update` ou npm i -g.
- **Codex 0.154**: suporta subagentes explorer (leitura)/worker (escrita) desde
  2026-03 e agents TOML — não configurados; usar quando tarefa justificar
  (exploração paralela com tokens locais OmniRoute). Cuidado: subagentes aumentam
  consumo; escrita paralela exige supervisão.
- **OpenCode 1.18.30 vs 1.18.32**: quase actual. `skill.paths` adicionado para
  partilhar skills de ~/.claude/skills (se a chave não for reconhecida, sem efeito).
- **Jev (TypeSafe AI)**: modelo decisão-only (choice/score/noul com probabilidade
  calibrada), 70-500 ms, $0.042/MTok, output grátis. VEREDICTO 2026-09-22:
  PROPOSTO, NÃO INSTALADO — cloud (envia contexto para fora, contra local-first),
  7 dias de vida, docs/comparações MCP ainda immature. Candidatos MCP: jev-mcp
  (Brainwires, MIT, quality A) ou jev-use (shitianfang). Casos com valor potencial
  FUTURO: triage de tool-calls (estilo pi-warden), reranking, diff-review gate.
  Onde a LUNA já resolve isto SEM custo/cloud: routing.py regex + policy.py +
  decision_policy/outcome_learning — não instalar Jev só por novidade.
- **Claude Desktop 2.2553.1 (AUR)**: MCP local via ~/.config/Claude/
  claude_desktop_config.json (vazio); Cowork concede pastas por sessão
  (remoteFolderConsentMemory). Uso recomendado: workflows multi-etapa/gráficos/
  artefactos; não substituir sessões longas de coding do Claude Code.
- **Plugins Claude Code**: só `security-guidance@claude-plugins-official` 2.0.7
  (activo, útil). Serena no marketplace NÃO instalada como plugin — a entrada
  MCP manual é a única via activa.
