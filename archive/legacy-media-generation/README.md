# archive/legacy-media-generation — código retirado, não código activo

Isto é o plano de execução remota de MEDIA da LUNA (M22 → M23 → M23.1),
**retirado do core activo em 2026-09-21 (M23.2)**. Nada aqui é importado,
registado, testado ou executado pela LUNA. O pacote activo é `agent/`; esta
pasta não tem `__init__.py` de propósito e não é importável.

Racional completo, o que ficou no core e como reverter:
**`docs/LUNA-MEDIA-GENERATION-RETIREMENT.md`**.

## Conteúdo

```
agent/remote_worker.py           gate de worker, dispatch, verificação de
                                 resultado (nonce/hash/tamanho), ledger de
                                 replay, GC remoto, cancelamento autenticado
agent/remote_media_tools.py      tool `image_generate` (RiskLevel.EXTERNAL)
remote_workers/registry.json     registo explícito do UM790 (nunca descoberta
                                 automática de rede)
remote_workers/um790/job_wrapper.sh    wrapper executado no worker
remote_workers/um790/setup_runbook.md  provisionamento e endurecimento da
                                 conta luna-media, com as divergências
                                 deliberadas documentadas
tests/benchmark_m23_worker_hardening.py   12 categorias A-L (mock + --live)
tests/benchmark_remote_worker.py          benchmark M22
```

Os 166 testes unitários (`test_remote_worker.py`, `test_m22_security.py`,
`test_m23_security.py`) **não estão aqui**: ficariam a ser recolhidos por
`pytest -q` na raiz e a falhar, o que é pior do que não os ter no tree. Estão
no histórico:

```bash
git checkout 518a00c -- tests/test_remote_worker.py \
                        tests/test_m22_security.py \
                        tests/test_m23_security.py
```

## Estado quando foi retirado

Funcionava, validado ao vivo contra hardware real (M23.1, `518a00c`):
compliance/health/resource/remote gates PASS, E2E MEDIA real 512×512 em 24.4 s,
sha256 e nonce verificados ponta-a-ponta, PIL a decodificar, staging remoto
limpo, isolamento DAC confirmado (`/home/erico`, `/root`, `/etc/shadow`,
`/var/lib/docker` inacessíveis à conta do worker).

Não foi retirado por estar partido. Foi retirado por não pertencer ao núcleo:
era a única funcionalidade que abria SSH para outra máquina e enviava dados
para fora, e gerar imagens não alimenta o ciclo
`entrada → raciocínio → plano → execução → verificação → aprendizagem`.

## Os benchmarks não correm como estão

Importam `agent.remote_worker`, que já não existe no pacote activo. Para os
correr é preciso restaurar primeiro (ver o documento de retirada). Uma nota
específica, para não se perder: a categoria `B.NonCompliantAccountRejected` em
modo `--live` ficou semanticamente obsoleta na M23.1 — assere que a conta real
**não** é conforme, o que deixou de ser verdade quando a conta dedicada
`luna-media` passou a existir. Em mock (o caminho por omissão) continua
correcta. Quem restaurar isto tem de decidir o que o modo live deve provar.
