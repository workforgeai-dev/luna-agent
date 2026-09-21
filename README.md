# AI Workstation — plataforma local universal

Nove superfícies sobre UM só backend (missão NEXT GENERATION 2026-09-18):

```bash
ai "..."        # universal: auto-routing entre todas as capabilities
code "..."      # software engineering (sites são CODE)
content "..."   # image/video/audio/speech/3D — jobs de longa duração
data "..."      # CSV/Parquet/SQL/análise ("analisa este Excel" -> data)
docs "..."      # PDF/DOCX/PPTX/OCR/formatação de documentos
research "..."  # investigação geral e estudo
ops "..."       # Linux/systemd/containers/rede/diagnóstico
osint "..."     # investigação de fontes públicas (scope autorizado)
hack "..."      # security autorizado (labs/CTFs)
```

Todas partilham o MESMO router/policy/tools/validação/TaskManager; só a
capability e a superfície mudam. Aliases legados (web/linux/office/documents)
continuam aceites em `--cap`.

## `ai` vs `ia`

- **`ai`** — interface/router universal de sempre: auto-routing por capability,
  não-interactivo, é o que os exemplos acima usam.
- **`ia`** — launcher interactivo *sobre* o mesmo `ai`: mostra os modelos locais
  do `MODEL-CATALOG.json` (instalados/não instalados, PRIMARY/SECONDARY,
  capabilities), deixa escolher um antes de começar. Não é um router novo — só
  decide que variável `AI_MODEL_*` definir para a sessão actual, do mesmo jeito
  que já se podia fazer à mão.

```bash
ia                                  # menu interactivo (↑↓ Enter, ou fallback numérico)
ia --auto                           # mesmo comportamento do router automático
ia --model qwen3.6:35b-a3b          # escolhe um modelo directamente pelo id do catálogo
ia --context vision                 # filtra o menu por contexto (general/coding/security/vision/...)
ia --list-models                    # lista o catálogo com estado instalado/não instalado
```

A escolha em `ia` é **só da sessão**: nunca escreve `AI_MODEL_*` persistente,
nunca toca em PRIMARY/SECONDARY do catálogo, nunca faz `pull` de modelo. Fecha a
sessão (`sair`/Ctrl-D) e o próximo `ai`/`ia` volta ao comportamento normal.
Modelos do catálogo que não estão instalados aparecem em "OTHER CATALOG
MODELS" — visíveis, não seleccionáveis.

## Background jobs (media/batch)

```bash
ai job submit "transcreve e resume este vídeo"  # devolve JOB id; chat continua livre
ai job list | ai job show <id> | ai job logs <id>
ai job cancel <id> | ai job approve <id>        # aprovação de confirmações pendentes
```

Um job É uma Task do sistema único (mesma policy/validação), executada por
worker desanexado, sempre **local**: transcodificar, transcrever, extrair
frames. A LUNA lê media, não a gera — a geração foi retirada do core na M23.2
(`docs/LUNA-MEDIA-GENERATION-RETIREMENT.md`). Catálogo de modelos: `MODEL-CATALOG.md`
(+ `MODEL-CATALOG.json`, fonte do broker). Candidatos testam-se em
`experiments/` antes de entrarem em produção.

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
cd ~/ai && python3 -m pytest tests/ -q     # suite completa (387 testes)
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
