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
python3 -m pytest tests/ -q            # 216 passed
python3 tests/battery_orchestration.py # decisões do orquestrador 116/116
python3 tests/e2e_cli.py               # 32/32

# projectos A–I: /tmp/wb/{projA..projI,ghproj,sandbox,study}
# user tests consolidados: /tmp/wb/user_tests_final.json
```

### Orquestração — verificação do fio de decisão (missão ORCHESTRATION)
```bash
# a decisão da UI tem de ser a MESMA persistida na task:
ai --agent --cwd <proj> "lê o calc.py e diz qual é o bug"    # nota [exec: ...]
python3 -c "import json,glob,os; f=max(glob.glob('$HOME/ai/state/tasks/*.json'),key=os.path.getmtime); t=json.load(open(f))['task']; print(t['model'], t['agents'], t['context']['exec_plan'])"
# superfície hack: cap SECURITY + surface=hack → modelo cy4k, DEEP garantido
AI_SURFACE=hack ai --agent --cap security --cwd <proj> "audita este projecto"
# evento auditável da decisão:
grep plan_decided $HOME/ai/state/logs/<task_id>.jsonl
```
- **Netns em sandbox**: os serviços reais (Ollama/Qdrant/TEI) podem correr noutro netns;
  aceder com `sudo nsenter -t <pid-ollama> -n ...` (ver RELATORIO-ORCHESTRATION-FINAL.md).
  UM790 inalcançável em sandbox por blackhole 192.168.0.0/16 — topologia, não configuração.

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

### Media e compreensão de vídeo (activação no host, 2026-09-18)
```bash
# inspeccionar / converter / amostrar frames / ler frames / transcrever
ai --agent --cwd <proj> "descreve o que acontece neste vídeo aula.mp4"
# as tools por trás (registo aditivo, agent/mediatools.py):
#   media_probe  media_convert  media_frames  image_describe  media_transcribe
```
- `media_transcribe` usa `small` por omissão: medido a 0.28x tempo-real e o único
  modelo que acertou a frase completa. `tiny`/`base` são mais rápidos e erram palavras.
- `image_describe` usa o slot vision (`qwen3-vl:8b`) e envia a imagem para
  `AI_LLM_ENDPOINT`. Enquanto for local, nada sai da máquina.
- Geração de imagem/vídeo/3D continua sem backend: ComfyUI não instalado e sem ROCm.

### Jobs em background — ciclo completo
```bash
content "converte o clipe.mp4 para mp3"      # devolve JOB <id>, o chat fica livre
ai job list | show <id> | logs <id>
ai job pause <id>
ai job resume <id>     # relança o worker; entra pelo TaskManager.resume()
ai job approve <id>    # job parado em WAITING_CONFIRMATION
ai job cancel <id>
```

### Bateria next-generation (o que o host faz HOJE)
```bash
./.venv/bin/python tests/next_generation_benchmark/run.py            # tudo
./.venv/bin/python tests/next_generation_benchmark/run.py video data # por domínio
```
Cada caso imprime REAL / MOCK / SKIPPED / FAIL e guarda
`state/next_generation_benchmark.json`. SKIPPED diz sempre o porquê.

### Quality gates: o que "sucesso" quer dizer
```bash
python3 tests/baseline.py             # baseline reproduzível (pytest + 3 baterias)
python3 tests/baseline.py --sem-llm   # sem a bateria que carrega modelos
```
- `PASS` só existe quando houve verificação de **conteúdo** (testes que correm, media
  que decodifica, transcrição comparada com referência).
- `EXECUTED` é o veredicto honesto de "correu bem, ninguém provou o conteúdo".
- Para provar uma transcrição, dar a referência:
  `media_transcribe path=aula.mp4 expect="frase conhecida"` falha se não bater.
- Skips têm categoria obrigatória (NOT AVAILABLE, NOT APPLICABLE, INTENTIONALLY
  SKIPPED, ENVIRONMENT-DEPENDENT, BROKEN TEST). As sondas vivem em `tests/_env.py`.
