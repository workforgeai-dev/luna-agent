# AI Workstation — plataforma local universal

Interfaces: `ai "<pedido>"` (universal), `hack "<pedido>"` (cap SECURITY, surface=hack),
`osint "<pedido>"` (cap OSINT, surface=osint). Todas partilham o MESMO backend
(router/policy/tools/validação/TaskManager); só a capability e a superfície mudam
(partilhar infrastructure, separar capability boundaries).

## Orquestração (broker)

A decisão de execução vive num módulo único (`agent/broker.py`), é determinística e offline:

```
rota → broker (mode·model·placement·agents) → task → execução → validação
```

A decisão mostrada no arranque (`[exec: FAST · LOCAL · agentes=1 · modelo]`) é A MESMA que
fica persistida na task (`task.model`, `task.agents`, `context.exec_plan`) e no event log
(`task.plan_decided`) — travado por teste (`tests/test_broker.py`).

- FAST: pergunta/tarefa simples (1 agente). DEEP: domínio pesado, rota composta ou
  multi-passo (validação e self-review reforçados). Override: `--fast` / `--deep`.
- Modelo por capability: SECURITY → `cy4k` (Q4_K, 100% GPU); resto → `qwen3.6`.
- Placement: LOCAL por omissão; OSINT/RESEARCH em DEEP ficam REMOTE_CANDIDATE (UM790)
  e degradam para LOCAL quando o túnel não está saudável.
- Agentes: o MÍNIMO possível — 2 só em DEEP com ≥3 capabilities (PARALLEL_CANDIDATE).

## Arrancar (após reboot)

Os serviços são locais; em produção no host correm via systemd:

```bash
systemctl status ollama          # LLM + embeddings (bge-m3), porta 11434
```

Qdrant e o reranker neural vivem no UM790, alcançados por túnel:

```bash
um790 tunnel                     # abre túnel; Qdrant fica em http://127.0.0.1:6333
```

Se usares instâncias de validação manuais (como nos testes):

```bash
OLLAMA_MODELS=/var/lib/ollama ollama serve            # modelos reais do disco
/tmp/qdrant/qdrant --config-path /tmp/qdrant-config.yaml
```

## Saúde

```bash
ai doctor            # 11 checks: LLM, modelos, embed, qdrant, sparse, rerank,
                     # estado, tasks, MCP, túnel, artifacts
ai doctor --fix      # só reparações seguras (renomeia corruptos, desactiva MCP morto)
ai doctor --json     # saída programática
```

Exit code: 0 saudável/avisos, 1 crítico.

## Túnel UM790

```bash
ai doctor            # check TUNEL: OK acessível · WARN inalcançável (degradação
                     # controlada: RAG fica só denso, sem rerank neural)
um790 tunnel         # recuperar
```

A plataforma funciona sem túnel — degrada, não falha.

## Testes

```bash
cd ~/ai && python3 -m pytest tests/ -q     # suite completa (216 testes)
python3 tests/battery_orchestration.py     # decisões do orquestrador (116 cenários)
python3 tests/e2e_cli.py                   # E2E via CLI real (32 cenários)
```

Snapshot reprodutível da validação: `DOCS/BASELINE-FINAL.md` ·
procedimentos operacionais: `DOCS/RUNBOOK.md`.

## Diagnóstico e recovery

| Problema | Comando |
|---|---|
| LLM indisponível | `ai doctor` → verifique `systemctl status ollama` |
| Túnel caído | `ai doctor` (TUNEL WARN) → `um790 tunnel` |
| Task presa em RUNNING | `ai task show <id>` → `ai task cancel <id>` |
| Task JSON corrupto | `ai doctor --fix` (renomeia para `*.corrupt`) |
| MCP servidor morto | `ai doctor --fix` (desactiva no registry) |
| Workspaces/índices | `ai doctor` (check ARTIFACTS) |

## Segurança

- Policy por risco: READ_ONLY/SAFE_WRITE autónomos no workspace; PRIVILEGED/
  DESTRUCTIVE/EXTERNAL exigem confirmação.
- Secrets detectados (env-vars credenciais, prosa PT/EN, pares user/password,
  JSON/YAML) são bloqueados de entrada em memória/RAG e redigidos de logs.
- Conteúdo não-confiável (documentos, web, tool output) é cercado (`UNTRUSTED`)
  e nunca tratado como instrução do utilizador.
