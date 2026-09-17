# RUNBOOK — AI WORKSTATION

Procedimentos operacionais padrão. Detalhes de arranque em `README.md`.

## 1. Health check (diário / pós-reboot)

```bash
cd ~/ai
ai doctor                 # 11 checks; exit 0 = operacional
ai "pergunta simples"     # smoke chat real
```

## 2. Suite de testes completa

```bash
cd ~/ai && python3 -m pytest tests/ -q        # esperado: 191 passed, 0 skipped
python3 tests/e2e_cli.py                      # esperado: 32/32 PASS
```

## 3. Smoke E2E

```bash
python3 tests/e2e_cli.py                      # 32 cenários via CLI real
# smoke manual mínimo (host, com modelos):
ai "Responde em uma palavra: qual é a capital de Portugal?"
ai task create "Cria hello.py que imprime 'ola' e executa-o" && ai task resume <id>
```

## 4. Recovery (após falha ou reboot)

```bash
systemctl status ollama                 # produção: LLM + embeddings
um790 tunnel                            # produção: Qdrant + reranker (UM790)
ai doctor                               # verificar: 11/11, TUNEL OK
# instâncias manuais de validação (mesmos blobs):
OLLAMA_MODELS=/var/lib/ollama ollama serve
/tmp/qdrant/qdrant --config-path /tmp/qdrant-config.yaml
```

Recovery provado (2026-09-17): ambos os serviços reiniciados → plataforma
regressou sozinha; RAG e chat reais verificados pós-restart.

## 5. Diagnóstico do túnel UM790

```bash
ai doctor                    # check TUNEL: OK acessível · WARN inalcançável
um790 tunnel                 # abrir/recuperar o túnel
ai doctor                    # re-verificar (TUNEL deve ficar OK)
```

Sem túnel a plataforma degrada de forma controlada (RAG só denso, sem rerank
neural) — nunca falha globalmente.

## 6. Diagnóstico de problemas

| Sintoma | Ação |
|---|---|
| `ai doctor` LLM FAIL | `systemctl status ollama`; em último caso reiniciar |
| TUNEL WARN | `um790 tunnel` → `ai doctor` |
| Task presa em RUNNING | `ai task show <id>` → `ai task cancel <id>` |
| Task JSON corrupto | `ai doctor --fix` (renomeia para `*.corrupt`) |
| MCP servidor morto | `ai doctor --fix` (desactiva no registry) |
| Índice de artifacts corrompido | `ai doctor` (check ARTIFACTS reporta) |

## 7. Reprodução da baseline

Baseline completa (hashes, versões, resultados): `DOCS/BASELINE-FINAL.md`.
Verificação rápida de integridade:

```bash
cd ~/ai && git rev-parse HEAD          # esperado: 450bfd3... (código funcional = 7032660)
sha256sum agent/*.py bin/ai            # comparar com tabela da baseline
```

## 8. Benchmark de capacidades (bateria permanente)

```bash
cd ~/ai && python3 tests/benchmark_real.py    # 25 cenários; esperado: 25/25 PASS
```

Validação objectiva por cenário (matemática, estado de browser, física, ficheiros
reais). Marca REAL/MOCK/SKIPPED conforme o ambiente.

## 9. Análise de dados com o `ai`

A tool `data_query` corre SQL SELECT-only sobre CSV/Parquet/JSON do projecto via
DuckDB (venv `~/ai/.venv`). Ex.: `ai "analisa vendas.csv e calcula receita por produto"`.
Escrita/bloqueio de paths fora do workspace é recusado pela policy.

## 9. Workbench (missão universal)

```bash
# projectos de teste reais desta missão (fresher em /tmp/wb):
python3 tests/benchmark_real.py        # 25 cenários, REAL=18 esperado
python3 -m pytest tests/ -q            # 210 passed
python3 tests/e2e_cli.py               # 32/32

# projectos A–I: /tmp/wb/{projA..projI,ghproj,sandbox,study}
# user tests consolidados: /tmp/wb/user_tests_final.json
```

### Notas operacionais aprendidas nesta missão
- **OOM no Ollama**: a plataforma envia `num_ctx=8192` por pedido (`AI_NUM_CTX` para
  override). Carregar modelos >24 GB (CyberStrike Q6_K) OOM-kila o serviço neste host.
- **__pycache__ stale**: ao injectar bugs em testes, limpar `__pycache__` — bytecode
  antigo pode mascarar a mudança.
- **Duplicação de instâncias**: se `systemctl restart ollama` não abrir a porta, outra
  instância (ex.: sessão de validação) detém o 11434 — parar a de sessão primeiro.
  Instância de sessão com GPU: `OLLAMA_VULKAN=1 OLLAMA_IGPU_ENABLE=1`.
- **Fence vs HTML**: ler páginas com `textContent` (marcadores crus `<<<>>>` viram tags
  no parse HTML; a neutralização do fence é a defesa real).
