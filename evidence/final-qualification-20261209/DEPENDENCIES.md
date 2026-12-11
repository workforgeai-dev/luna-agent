# Dependências e modelos (2026-12-09)

## Presentes

| Item | Versão/ID | Tamanho | Uso |
|---|---|---|---|
| Ollama | 0.40.21 | — | servidor local |
| `qwen4:35b-a3b` | Q4_K_M | 36,98 GB (22,39 GB carregado) | general/planner/tools; live VERIFIED |
| `ornith-1.5:35b` | Q4_K_M | 22,62 GB | opcional; não avaliado live |
| `qwen4-heretic:smx4_l` | Q4_K_M | 42,18 GB | opcional; não avaliado live |
| Qdrant image | `dd57172b…` / `sha256:12364fe8…` | ~651 MB store | presente; runtime BLOCKED |
| Podman | 6.2.1 | — | storage global overlay/Btrfs falha |
| crun | 1.31 | — | runtime OCI |
| bwrap | 0.13.1 | — | sandbox |

## Ausentes / por decidir

| Dependência | Estado | Tamanho estimado | Compatibilidade | Testes | Necessidade |
|---|---|---|---|---|---|
| `bge-m3` (Ollama) | ausente | ~1,2 GB (confirmar tag) | 1024 dims, contrato `embedding-v1` | 5b5 task4, freeze_a4, live 5b5/5b6/5c2/5d/5e | **alta** para RAG/memória live |
| Modelos Docling PDF | ausente no cache HF | centenas de MB (layout+tableformer) | Docling 2.124.0; `HF_HUB_OFFLINE=1` | 2 testes PDF | **média** (PDF) |
| `cy4k:latest` | ausente | 29 GB (catálogo) | Q4_K, ctx 262144 | team E2E | **média** (slot SECURITY) |
| Gateway live | não configurado | modelo `qwen3:4b` (~2,4 GB) | OpenAI-compatible | `test_model_gateway_live` | **baixa** (opcional) |
| `ornith-1.5:35b` | presente | 22,62 GB | tools/vision/thinking | benchmark opcional | **opcional** |
| `qwen4-heretic:smx4_l` | presente | 42,18 GB | tools/vision/thinking | benchmark opcional | **opcional** |

## Comandos de instalação (NÃO executados)

- `bge-m3`: `ollama pull bge-m3` — download; requer autorização. Verificar
  `ollama show bge-m3` (capability embedding, 1024).
- Docling: primeira execução com rede (ou copiar o cache HF de uma cópia local
  autorizada) — download; requer autorização. Modelos
  `docling-project/docling-layout-heron` e TableFormer.
- `cy4k`: obter o GGUF/`ollama pull` conforme fonte original; 29 GB; requer
  autorização e espaço. Alternativa: decidir um SECURITY local com benchmark
  (não fazer em silêncio).
- Gateway: `AI_GATEWAY_LIVE=1 AI_GATEWAY_LIVE_MODEL=<modelo> pytest …`; não é
  requisito do core local.

## Regras

Não se descarregou nada. Não se alterou configuração global. Os dois modelos
opcionais não são requisito de conclusão; só seriam medidos com autorização e
sem carregar vários em simultâneo.
