# Media Worker UM790 — PROTÓTIPO (não produção)

> **HISTÓRICO (2026-09-21, M23.2).** Este protótipo foi integrado em produção
> (M22/M23/M23.1) e essa integração foi depois **retirada do core activo**. Os
> scripts desta pasta continuam aqui como evidência de benchmark, não como
> caminho a seguir: nada no `agent/` os chama. Ver
> `docs/LUNA-MEDIA-GENERATION-RETIREMENT.md`.

Prova de round-trip real da arquitectura pedida na missão overnight (secção 8):

```
content (prompt) -> job dispatch (laptop) -> UM790 (sd.cpp/Vulkan) -> artifact -> laptop
```

**Não está ligado ao broker/registry de produção.** Corre fora do `agent/`, como
scripts isolados, exactamente para não alterar o FROZEN CORE sem evidência +
revisão de segurança primeiro (política da missão, secção 23).

## Como funciona

- `job_wrapper.sh` (deployado uma vez em `~/media/sd.cpp/` no UM790, conteúdo
  FIXO, nunca gerado por pedido): lê o prompt de um FICHEIRO (`$1`), corre
  `sd-cli` com esse conteúdo como variável de shell entre aspas (`"$prompt"`),
  nunca reavaliado como sintaxe de shell.
- `dispatch_media_job.py` (laptop): gera um `job_id` hex de 16 chars
  (`secrets.token_hex`, charset fixo `[0-9a-f]`), escreve o prompt num ficheiro
  local, transporta-o por `scp` (transferência de bytes, não invoca shell
  remoto), e corre UM ÚNICO comando remoto por `ssh` cujo único conteúdo
  interpolado é o `job_id` (nunca texto do utilizador). Recolhe o artefacto
  de volta por `scp`.

## Prova de round-trip real (2026-09-18)

```
prompt: "a small wooden boat on a lake, watercolor style"
job_id: 35b356dce68ad7df
s_remote_exec: 24.01s · s_total: 24.30s
artifact: artifacts/35b356dce68ad7df.png (687402 bytes, 512x512 RGB válido)
```

Validação de conteúdo (não só exit 0): `PIL.verify()` ok, stdev RGB 40.2 (não é
ruído/flat), `image_describe` (visão local) leu "uma pequena canoa... flutua
serenamente em um lago calmo" — corresponde ao prompt.

## Prova de segurança: injecção de shell bloqueada

Prompt hostil enviado deliberadamente:

```
x"; touch ~/media/sd.cpp/PWNED ; echo "y
```

Resultado: job correu normalmente (`ok: true`, artefacto gerado com esse texto
literal como prompt), **`~/media/sd.cpp/PWNED` nunca foi criado** — confirmado
por `ls` no UM790 depois do job. O design (prompt nunca entra numa string de
comando, viaja como ficheiro, só o `job_id` hex é interpolado) resiste a
injecção de shell por construção, não por sanitização de blacklist.

## Achado de failure recovery: `sd-cli` mente sobre o exit code

Testado deliberadamente: `sd-cli -m /caminho/inexistente.safetensors ...` imprime
`[ERROR] init model loader from file failed` e `new_sd_ctx_t failed`, **mas
termina com `EXIT=0`**. Isto significa:

- `job_wrapper.sh` (mesmo com `set -euo pipefail`) NÃO aborta nesse caso —
  `set -e` só reage a exit codes não-zero, e o sd-cli não dá um.
- O `echo WRAPPER_DONE` corre na mesma, mesmo sem imagem nenhuma gerada.
- `dispatch_media_job.py` só é salvo por acidente: a falha É apanhada no passo
  seguinte (`scp-download` falha porque o `.png` nunca foi criado) — mas isto
  é uma consequência lateral, não uma verificação deliberada de conteúdo.

**Implicação para produção**: nunca confiar no exit code do backend de
geração. Uma implementação real tem de verificar explicitamente (a) que o
ficheiro de saída existe, (b) que abre como imagem válida (`PIL.verify()`),
(c) idealmente uma variação de conteúdo mínima (stdev > 0, não é um PNG preto/
flat) — exactamente a distinção EXECUTED vs PASS já aplicada noutras tools do
core (`agent/validation.py`). Este protótipo NÃO faz essa validação
automaticamente ainda (foi feita à mão nos testes REAL desta sessão via
`image_describe`/PIL) — é a lacuna mais concreta antes de promover.

## Revisão de segurança (sec-review, 2026-09-19) — achados e o que foi corrigido

Corrigido nesta sessão:
- `validate_prompt()` só bloqueava NUL/controlo 1-8; deixava passar ESC (0x1B) e
  outros C0 — se o `sd-cli` remoto ecoar o prompt e alguém imprimir esse output
  num terminal, sequências ANSI/OSC no prompt podiam manipular esse terminal
  (spoofing, OSC 52). Corrigido: bloqueia todo o controlo exceto tab/newline.
- Falta de limite de tamanho em `media_convert`/`media_transcribe` (achado
  relacionado, no FROZEN CORE `agent/mediatools.py`, não neste protótipo) — ver
  secção "Achado de failure recovery" abaixo; `MEDIA_MAX_BYTES` adicionado com
  teste de regressão (`tests/test_quality_gates.py`).

Identificado e **não corrigido** (fica para quando/se isto for promovido):
- **Ciclo de vida remoto**: se o `ssh` do laptop atingir o timeout e matar a
  ligação, não há garantia de que o `sd-cli` no UM790 termine — pode ficar
  preso à sessão fechada, a consumir GPU/RAM. Combinado com zero garbage
  collection em `~/media/sd.cpp/jobs/`, isto acumula processos órfãos e
  ficheiros ao longo de várias sessões (DoS por esgotamento, não por ataque).
  Correcção: `job_wrapper.sh` devia lançar `sd-cli` com `setsid`/`timeout N` e
  havia de existir um `find jobs/ -mtime +1 -delete` agendado no UM790.
- **`ffmpeg`/`ffprobe` como superfície não confiada**: o confinamento de
  caminho (`ToolContext.resolve`) protege o filesystem, não o parser do
  binário — um ficheiro de media forjado pode explorar uma vulnerabilidade do
  próprio `ffmpeg`/`ffprobe` (histórico real de CVEs em demuxers). Mitigação
  correcta seria sandboxing do processo (`bwrap`/`firejail`), não código Python.
- **Downloads de modelo sem verificação de autenticidade**: o `sha256sum`
  calculado localmente prova só integridade pós-download, não que o ficheiro
  é o que o autor publicou — devia comparar contra o hash exposto pela API do
  Hugging Face (`GET /api/models/{repo}/tree/main`) ou do release do GitHub
  (Piper), não confiar só no hash calculado depois de já ter descarregado.
  `.safetensors` (usado aqui) mitiga o risco mais grave (não usa pickle).
- **Risco de integração ingénua em `agent/jobs.py`**: o `JobManager` assume
  "PID local vivo = trabalho a decorrer" (`_acquire_worker_lock`). Um worker
  remoto fire-and-forget faria o processo local de dispatch terminar antes do
  job remoto acabar — o lock seria reclamado enquanto o `sd-cli` remoto ainda
  corre, permitindo duplicar o mesmo `job_id`. Se o env fosse passado ao `ssh`
  em vez de por ficheiro/stdin, variáveis sensíveis ficavam visíveis via
  `ps aux` no UM790. Nenhum destes existe hoje (o protótipo não está wired ao
  `JobManager`) — é o principal motivo para NÃO integrar sem desenho dedicado.

## O que falta para promover a produção (não feito nesta sessão)

- Wiring real ao broker (`agent/broker.py`) e ao `JobManager` (`agent/jobs.py`)
  para que um Job possa ser executado *remotamente* em vez de localmente —
  hoje o `JobManager` só desanexa localmente (`setsid`); estender para
  "worker remoto" é uma alteração ao FROZEN CORE e exige a `sec-review` formal
  da missão (secção 18), não só este teste ad-hoc.
- Timeout/cleanup do lado do UM790 se o laptop cair a meio (o job remoto fica
  em `jobs/` — não há garbage collection; ver secção Failure Recovery no
  relatório final).
- Limite de tamanho/rate no `job_wrapper.sh` (hoje corre sem quota por chamada
  além do timeout do `ssh`/`subprocess`).
- Decisão do utilizador: vale a pena um segundo modo de execução (worker
  remoto) no `JobManager`, ou fica só para media (imagem/vídeo/3D) e tudo o
  resto continua local? A missão pede a arquitectura mas também pede para
  nunca promover sem decisão explícita.
