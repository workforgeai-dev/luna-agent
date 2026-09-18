# NOTAS — ~/ai (estado durável)

## Invariantes (não violar)
- **Um só core.** router, broker, TaskManager, AgentRuntime, policy, RAG, memória,
  MCP e validação são únicos. Capacidades novas entram por **registo aditivo**
  (ver `agent/mediatools.py::register_media_tools`), nunca por camada paralela.
- **Superfícies** (`ai code content data docs research ops osint hack`) são wrappers
  sobre o mesmo backend. `bin/hack` e `bin/osint` ainda não usam `bin/_surface.sh` —
  dívida conhecida.
- **PRIMARY exige BENCH no host.** Candidato sem medição fica EXPERIMENTAL, por mais
  promissor que pareça. `MODEL-CATALOG.md` é gerado a partir do `.json`.
- **Sucesso não é ficheiro criado nem modelo a dizer que sim.** Todo o output de
  benchmark é validado contra conteúdo conhecido.
- **Execução e conteúdo são veredictos diferentes.** `EXECUTED` = correu sem erros e
  não havia verificação de conteúdo aplicável. `PASS` só quando existe pelo menos um
  check de nível conteúdo. Nunca alargar PASS para tapar buracos.
- **Um teste nunca assume que um pacote está ausente.** Sonda-se (`tests/_env.py`) e
  a razão do skip declara a categoria (NOT AVAILABLE, NOT APPLICABLE, ...).

## Quality gates (2026-09-18, segunda parte)

O que cada tool considera sucesso, e o que fica por provar:

| Tool | Execução | Conteúdo verificável | Fica por provar |
|---|---|---|---|
| `media_probe` | ffprobe devolve JSON | metadados são o próprio conteúdo | nada relevante |
| `media_convert` | ffmpeg rc=0 e ficheiro não-vazio | saída decodifica, tem streams, duração bate com o stream homólogo da origem | se o resultado *soa/parece* bem |
| `media_transcribe` | whisper corre e devolve JSON | só com `expect=<texto conhecido>`: compara palavras e FALHA se não bater | exactidão sem referência: indetectável, e é dito |
| `image_describe` | modelo responde | nada | a descrição pode estar errada |

Sinais do whisper que DETECTAM problema (medidos hoje): idioma com probabilidade
baixa (fala real 0.87-0.94; áudio mau 0.30-0.57), `avg_logprob < -1.0`,
`compression_ratio > 2.4`, `no_speech_prob > 0.6`, zero segmentos.
Sinal que NÃO detecta: palavra trocada com confiança normal (medido: "jumps" lido
como "dumps" com logprob -0.46, indistinguível de uma transcrição correcta).

## Estado em 2026-09-18 (activação no host real)
- Suites: pytest 296 · orquestração 116/116 · E2E 32/32 · bateria next-gen
  13 REAL / 3 MOCK / 5 SKIPPED / 0 FAIL.
- **UM790 fora da rede** (prova em `DOCS/UM790-CHECKLIST.md`): o IP 192.168.1.199 foi
  reatribuído a um dispositivo LG. Bloqueia media worker, modelos grandes e todo o
  eixo distribuído. A ponte `~/osint/bin/um790` está correcta — não a "arranjar".
- Geração de imagem/vídeo/3D: **sem backend** (ComfyUI ausente, sem torch/ROCm).
  Decisão: não instalar às cegas; benchmark primeiro.
- Compreensão de vídeo **funciona hoje**: `media_frames` + `image_describe` +
  `media_transcribe` (3/3 frames lidos correctamente num clipe de conteúdo conhecido).
- `ai job resume` e `ai job approve` passaram a existir (o `pause` não tinha retorno).
- Baseline reproduzível num comando: `python3 tests/baseline.py` (`--sem-llm` salta a
  bateria que precisa de modelos). Escreve `state/baseline.json`.
- 326 pytest passed · 20 skipped, todos NOT AVAILABLE por falta de Qdrant. Estável em
  5 corridas seguidas.
- Endurecimento da fila de jobs: aprovação de **uso único e âmbito fixo** (tool+args da
  acção pendente, com fingerprint), `AI_JOB_APPROVE` nunca herdada pelo ambiente, e
  **lock por job com PID** (dois `resume` já não põem dois runtimes na mesma task).
- `image_describe` só envia imagens para endpoint LLM local (`AI_ALLOW_EXTERNAL=1` para
  abrir), e o texto lido de imagens entra marcado como DADOS, não instruções.

## Becos e armadilhas
- `espeak-ng` serve para gerar áudio de teste em **inglês**; em PT-PT o whisper não o
  entende. Não usar como TTS de entregável.
- **[corrigido 2026-09-18]** A validação dava PASS a tarefas onde só a execução tinha
  sido verificada. Um job de transcrição ficou COMPLETED/PASS com o texto errado.
  Agora esse caso dá `EXECUTED (correu sem erros; conteúdo não verificado)`.
  O que continua verdade: sem referência conhecida, ninguém consegue provar que uma
  transcrição está certa. O sistema diz isso em vez de fingir.
- O executor escolhe argumentos das tools: a defesa prática é pôr o custo medido na
  **descrição** da tool, não adicionar guardas.
- Testes de segurança valem pouco sem mutação: desligar o fix e confirmar que o teste
  falha (feito para a aprovação de uso único).
- `requires_confirmation` nas ToolSpec está morto — a decisão vem só de
  `effective_risk()`. Não confiar no campo ao ler código.
- **Sonda tem uma definição só** (`agent/validation.py::is_probe_step`). Estava
  duplicada no runtime numa versão mais frouxa e isso deixava passar falso sucesso.
  Se precisares dela num terceiro sítio, importa; não reescrevas.
- `_run()` em `validation.py` **trunca a saída** aos últimos 2000 chars. Serve para
  logs, destrói JSON. Não a uses para parse.
- Um agente pode ignorar a tool e fazer o trabalho com `run` + ffmpeg. Qualquer
  verificação que só olhe para os passos da tool tem um buraco por desenho.
