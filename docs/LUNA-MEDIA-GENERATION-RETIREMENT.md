# LUNA M23.2 — Retirada da geração de media do core activo

> **Estado: a geração de media NÃO faz parte do runtime activo da LUNA.**
> Não há tool de geração registada, não há worker remoto, não há SSH a partir
> do core, não há modelo de geração no caminho de selecção. A implementação
> anterior está inteira no histórico Git (`518a00c`) e em
> `archive/legacy-media-generation/`.

Data: 2026-09-21 · antecessores: M22 (primeiro plano de execução remota),
M23 (`77ad0ec`, endurecimento), M23.1 (`518a00c`, worker real provisionado e
validado ao vivo).

## Porquê

A M23.1 fechou com a prova completa a funcionar: `LAPTOP → UM790 → MEDIA →
sd.cpp → PNG → verificação`, 512×512 em 24 s, hash e nonce verificados,
isolamento DAC confirmado. Funcionava. A decisão de a retirar não é sobre
qualidade de execução, é sobre **o que pertence ao núcleo**.

O núcleo da LUNA é: `entrada → raciocínio → plano → execução → verificação →
aprendizagem`. Gerar imagens não alimenta nenhum destes passos — é uma saída
terminal, opcional, e paga um preço fixo em todas as sessões em que existe:

- **Superfície de ataque**: a única funcionalidade do sistema que abria SSH
  para outra máquina, enviava dados para fora e aceitava bytes de volta. Toda
  a maquinaria de confiança que isso exigiu (gate de compliance, nonce, ledger
  de replay, verificação de hash, GC remoto, cancelamento autenticado, conta
  dedicada sem privilégios) existia só para tornar seguro um recurso que não é
  primitivo de inteligência.
- **Código e manutenção**: ~2350 linhas entre implementação e testes, todas a
  manter em cada refactor futuro do broker, do runtime e da policy.
- **Configuração**: sete variáveis `AI_REMOTE_*` mais `AI_MODEL_MEDIA`, todas
  a serem lidas em cada arranque do `AgentConfig`.
- **Infraestrutura**: uma segunda máquina, um modelo de 2 GB fora do home
  pessoal, uma conta de sistema, uma chave SSH, e um runbook de provisionamento
  a manter sincronizado com a realidade dessa máquina.
- **Routing morto**: `CONTENT`/superfície `content` eram classificados
  `REMOTE_CANDIDATE` só porque o worker de geração era "o alvo natural" — e o
  runtime abria SSH (health + compliance) só para decidir a *etiqueta* de
  placement, ainda antes de qualquer dispatch.

## O que foi removido

| Componente | Destino |
|---|---|
| `agent/remote_media_tools.py` (tool `image_generate`) | `archive/legacy-media-generation/agent/` |
| `agent/remote_worker.py` (800 linhas: gate, dispatch, verificação, ledger, GC, cancel) | `archive/legacy-media-generation/agent/` |
| `remote_workers/registry.json`, `um790/job_wrapper.sh`, `um790/setup_runbook.md` | `archive/legacy-media-generation/remote_workers/` |
| `tests/benchmark_m23_worker_hardening.py`, `tests/benchmark_remote_worker.py` | `archive/legacy-media-generation/tests/` |
| `tests/test_remote_worker.py`, `test_m22_security.py`, `test_m23_security.py` (166 testes) | histórico Git (`518a00c`) |
| registo condicional da tool em `agent/runtime.py` | removido |
| promoção `REMOTE_CANDIDATE → REMOTE` em `agent/runtime.py` (health + compliance por SSH) | removido |
| `image_generate` no registo de artefactos do `runtime.py` | removido |
| `broker.remote_effective_placement()` | removido (sem consumidor) |
| `broker`: `CONTENT`/`content` → `REMOTE_CANDIDATE` | removido — passa a `LOCAL` |
| `broker.model_for(media=)` e `broker.decide(media=)` | removidos |
| `AgentConfig.model_media` (`AI_MODEL_MEDIA`) | removido |
| `AgentConfig.remote_*` — 7 campos (`AI_REMOTE_EXECUTION`, `_WORKER_REGISTRY`, `_CONNECT_TIMEOUT`, `_DISPATCH_TIMEOUT`, `_LEDGER`, `_GC_MAX_AGE_S`, `_CANCEL_GRACE_S`) | removidos |
| catálogo: `CONTENT-IMAGE` (5 modelos), `CONTENT-VIDEO` (1), `IMAGE-EDIT` | `status: RETIRED` |

**As flags não ficaram deprecated, ficaram removidas.** Uma flag morta que o
`AgentConfig` ainda lê é precisamente o mecanismo por onde uma capacidade
retirada volta a aparecer por acidente. Definir `AI_REMOTE_EXECUTION=1` hoje
não tem efeito nenhum, e há um teste a fixar isso.

## O que ficou (e porquê)

**Toda a percepção.** A LUNA continua a VER media; deixou de a CRIAR.

| Capacidade | Onde | Estado |
|---|---|---|
| `image_describe` — ler/descrever imagem com modelo de visão local | `agent/mediatools.py` | activa |
| `media_probe` / `media_convert` / `media_frames` / `media_transcribe` | `agent/mediatools.py` | activas |
| VISION `qwen3-vl:30b-a3b` (PRIMARY), `qwen3-vl:8b` (SECONDARY) | `MODEL-CATALOG.json` | intactos |
| CONTENT-STT `faster-whisper` (PRIMARY) | `MODEL-CATALOG.json` | intacto |
| Ingestão documental / PDF / RAG / ArtifactStore | `agent/documents.py`, `agent/artifacts.py` | intactos |
| `exec_class = MEDIA` (job de fundo) | `agent/broker.py` | **mantida** |
| `REMOTE_CANDIDATE` para OSINT/RESEARCH em DEEP | `agent/broker.py` | **mantida** |
| classe de falha `REMOTE` | `agent/failure_intelligence.py` | **mantida** |

Três decisões de fronteira que exigem justificação, porque a tentação era
apagá-las por associação:

1. **`exec_class = MEDIA` fica.** Não era uma classe de geração: é a classe de
   *job longo de media*. Transcodificar um ficheiro de 2 GB ou transcrever uma
   hora de áudio continua a ser trabalho de fundo que não pode bloquear o chat
   — é isso que `agent/cli.py` faz com ela (`ai job submit`). O que mudou é o
   placement: esse trabalho é local, nunca candidato remoto.
2. **`REMOTE_CANDIDATE` fica.** Não era generation-specific: OSINT e RESEARCH
   em modo DEEP continuam a produzi-lo (`_REMOTE_PREF`), e `bin/osint` depende
   disso. O que saiu foi `CONTENT` dessa preferência. Nenhum plano é hoje
   promovido a `REMOTE` — a promoção era feita pelo código que se foi embora.
3. **A classe de falha `REMOTE` fica**, embora tenha ficado sem produtor no
   core. É taxonomia genérica (qualquer execução fora desta máquina, incluindo
   MCP) e há registos históricos em `state/` já classificados assim, que
   deixariam de ser legíveis se a classe desaparecesse.

## Geração de vídeo

`VIDEO_GENERATION = NOT IMPLEMENTED / NOT ACTIVE`.

Auditado: nunca houve implementação. O que existia eram duas entradas de
catálogo por testar (`wan2.2-5b-ti2v-gguf`, `ltx-2`, ambas `node=UM790`, ambas
sem backend real) e dois casos de benchmark que já devolviam `SKIPPED` por
falta de worker. Não foi inventada limpeza para funcionalidade inexistente: as
entradas de catálogo passaram a `RETIRED` e nada mais havia para remover.

A geração de **áudio** (`CONTENT-TTS`: piper EXPERIMENTAL, kokoro RETIRED) e de
**3D** (`CONTENT-3D`: trellis.cpp EXPERIMENTAL) ficaram como estavam — fora do
âmbito desta retirada, e já fora do caminho de selecção por serem
EXPERIMENTAL/RETIRED. Se a intenção for retirar toda a síntese, é uma decisão
separada e explícita.

## UM790 — estado final

```
UM790
  produção LUNA (execução)   = OFF
  geração de MEDIA           = RETIRADA
  worker SSH                 = RETIRADO DO CORE ACTIVO
  implementação histórica    = 518a00c + archive/legacy-media-generation/
  conta luna-media           = existe, sem uso, sem privilégios (uid 1001,
                               grupos video+render, sem sudo, password bloqueada)
  chave ~/.ssh/luna_um790_media  = existe no laptop, sem consumidor no core
  alias SSH um790-media      = existe no ~/.ssh/config, sem consumidor no core
  modelo /srv/luna-media/models/ = 2 GB em disco no UM790, sem consumidor
  conta erico / alias um790  = intactos (túnel Qdrant/Ollama/TEI continua a ser
                               usado pelo RAG — isso nunca foi geração de media)
```

A conta remota **não foi apagada**: nada a executa, não tem privilégios, e
apagá-la seria uma alteração de infraestrutura remota sem benefício
operacional. Se a quiseres remover mais tarde, o procedimento está no runbook
arquivado. O túnel SSH para o UM790 (Qdrant, sparse, rerank, Ollama) continua
a ser parte normal da plataforma — é RAG, não media.

## Como reverter

O commit `518a00c` contém a implementação completa, validada ao vivo:

```bash
# ver o que lá está
git show 518a00c --stat
git show 518a00c:agent/remote_worker.py | less

# restaurar o código de produção (está em archive/, basta mover)
git mv archive/legacy-media-generation/agent/remote_worker.py agent/
git mv archive/legacy-media-generation/agent/remote_media_tools.py agent/
git mv archive/legacy-media-generation/remote_workers ./

# restaurar os 166 testes (só no histórico)
git checkout 518a00c -- tests/test_remote_worker.py \
                        tests/test_m22_security.py \
                        tests/test_m23_security.py
```

Isto devolve os ficheiros, não a integração. É preciso repor também, à mão:
`AgentConfig.remote_*` + `model_media`, o registo condicional da tool e a
promoção de placement em `agent/runtime.py`, o ramo `CONTENT →
REMOTE_CANDIDATE` e `remote_effective_placement()` em `agent/broker.py`, e o
status `EXPERIMENTAL` das entradas de catálogo. O diff exacto de tudo isto é o
commit da M23.2.

`tests/test_m23_2_media_retirement.py` falhará nesse momento — como deve: é
essa a sua função. Reverter a retirada é uma decisão explícita, e os testes
obrigam a que seja tomada explicitamente.

## O que este documento não apaga

As lições de segurança da M22/M23/M23.1 continuam válidas e continuam
documentadas em `docs/LUNA-REMOTE-WORKER-SECURITY.md` e
`docs/LUNA-UM790-SECURE-WORKER-SETUP.md` (ambos marcados como **históricos**).
Valem para qualquer futura execução fora desta máquina, media ou não:

- marcador de falha próprio (`[REMOTE_FAILED]`) em vez de inferir de texto
  livre vindo da rede;
- nonce por job com verificação em dois pontos independentes;
- ledger de replay com chave `worker_id:job_id:nonce`, marcado só depois de
  toda a verificação passar;
- tamanho confirmado por `stat` remoto **antes** de transferir, porque o
  tamanho auto-reportado pelo worker é um vector de DoS;
- compliance da conta verificada a cada dispatch, nunca assumida;
- o prompt viaja como ficheiro e o argv remoto só leva identificadores de
  charset fixo — nenhum texto do utilizador entra numa string de comando;
- isolamento primário por DAC (conta sem privilégios), não por restrição de
  comando SSH, que se provou incompatível com um protocolo de múltiplos
  comandos.
