# Contrato de fallback de modelos (PRIMARY → SECONDARY)

Estado: contrato verificado por testes determinísticos; integração real com um SECONDARY
instalado **BLOCKED** (não existe SECONDARY instalado nesta máquina).

## 1. Candidatos

`agent/catalog.py` + `MODEL-CATALOG.json` (fonte única) e `agent/broker.py` (placement).

| Slot | Papel | Modelo | Instalado |
|---|---|---|---|
| GENERAL | PRIMARY | `qwen3.6:35b-a3b` | sim |
| GENERAL | SECONDARY | `gpt-oss:20b` | não |
| GENERAL | SECONDARY | `qwen3:4b` | não |
| GENERAL | RETIRED | `qwen3.8:27b` | sim (não elegível) |

`AI_MODEL_*` explícito tem precedência sobre o catálogo. Um modelo fixado pelo operador
(`pinned_by_operator`) não é substituído.

## 2. Contrato observável

1. **Nunca há fallback silencioso.** Cada troca de modelo é registada com a razão; o modelo
   efetivamente usado aparece no log da task (`MODEL <id>`) e no `LUNA EXECUTIVE`.
2. **Só falhas recuperáveis** (timeout, 5xx, modelo indisponível) permitem tentar o próximo
   candidato. Erros permanentes (4xx, orçamento, policy, scope, approve/human-only) **não**
   fazem fallback: passam a erro explícito.
3. **Sem A→B→A** na mesma tentativa; a mesma falha sem progresso tem tecto.
4. **Modelo rejeitado por memória nunca é escolhido**; sem candidato que caiba, o resultado é
   `NO_FALLBACK_AVAILABLE`, com a lista de rejeições e a razão de cada uma.
5. **Budget e scope não se expandem** por fallback; um `deny` continua `deny`.
6. **`NO_FALLBACK_AVAILABLE` é estado explícito**, não sucesso e não silêncio.

## 3. Prova

### Determinística (executada nesta missão)

```
pytest tests/test_l4_4_fallback.py tests/test_l4_2_placement.py tests/test_model_failure_fallback.py
70 passed, 8 subtests passed in 2.59s
```

Cobre: indisponível → alternativa; timeout/5xx recuperáveis; não-recuperáveis sem fallback;
todos inválidos → `NO_FALLBACK_AVAILABLE`; sem A→B→A; tecto por falha repetida; rejeitado por
memória nunca escolhido; memória insuficiente; placement recalculado com exclusão; pin do
operador; budget esgotado não tenta outro modelo; fallback não gasta replans nem chama o
planner; scope/deny/human-only preservados.

**Limitação dos testes:** usam um placement/LLM de teste; provam a lógica, não a troca real de
processo/modelo no Ollama.

### Real

- **PRIMARY disponível:** provado em três execuções reais (`resposta.txt`, `prova.txt`,
  `equipa.txt`, `alfa/beta.txt`), com `MODEL qwen3.6:35b-a3b`.
- **PRIMARY indisponível (todos os candidatos):** observado em 2026-11-02 —
  `NO_FALLBACK_AVAILABLE: nenhum candidato GENERAL válido (qwen3.6:35b-a3b: failed_this_task
  (timeout); qwen3:4b: rejected_by_placement (not_installed); gpt-oss:20b:
  rejected_by_placement (not_installed))`. Explicito e seguro.
- **PRIMARY indisponível com SECONDARY instalado:** **BLOCKED** — nenhum SECONDARY GENERAL
  está instalado. Não foi simulado nem substituído por mock no relatório.

## 4. O que falta para fechar

1. Autorizar `ollama pull qwen3:4b` (3 GB; cold 5,7 s; 72 tok/s no bench do catálogo).
2. Repetir o teste com o PRIMARY forçado a falhar (ex.: `AI_MODEL_GENERAL=qwen3:4b` e timeout
   artificial do PRIMARY) e confirmar no log: modelo usado, razão da troca, resultado.
3. Confirmar que o SECONDARY não é escolhido quando o PRIMARY está saudável.
