# Qualificação do LUNA 2.0 (infraestrutura de testes)

`run_qualification.sh <worktree> <dir-de-evidência-novo>` é o gate obrigatório. Corre sempre as duas etapas:

1. suite canónica (`pytest -q -rs`) sem `AI_QDRANT_URL` nem `LUNA_REQUIRE_SERVICES` (Qdrant não é exigido aos unitários);
2. `run_qdrant_gate.sh`: Qdrant **efémero** (`--rm`, `--pull=never`, imagem corrida por ID, sem volumes, só `127.0.0.1:26333`,
   telemetria off, `cap-drop=ALL`, `no-new-privileges`, 2 GB, 512 pids, storage em tmpfs), os testes do âmbito Qdrant (`collected` no `.result`) com
   `LUNA_REQUIRE_SERVICES=1`, 0 skips, `passed == coletados`, ambiente pytest limpo (`PYTEST_ADDOPTS`, `PYTEST_PLUGINS`, `PYTHONPATH`).

Depois confirma proveniência (HEAD, sha256 do script e dos testes, índice git e árvore), cleanup (contentor e porto), árvore inalterada
(inclui ficheiros novos não rastreados; excluídos só `.claude/NOTAS.md` e `evidence/`) e gera/verifica `MANIFEST.sha256`.
**Só o exit 0 qualifica** (o `QUALIFICATION.txt` faz parte do manifest e é escrito antes da verificação). Exit: 0 pass, 1 suite, 2 config,
3 bloqueado, 4 gate Qdrant, 5 resíduo/deriva, 6 manifest/cleanup, 7 não qualificante (`QDRANT_GATE_ALLOW_DIRTY=1`).

## Requisito de ambiente

O gate precisa de `podman` funcional, `/run/user/<uid>` e cgroup v2 do host. Não
corre dentro do sandbox bwrap do OpenCode (não tem `/run` nem `/sys/fs/cgroup`):
nesse caso sai com exit 3 `BLOQUEADO` e não qualifica. Correr num terminal do host.

### Storage do Podman (Btrfs)

Em CachyOS com `/home` em Btrfs, o driver `overlay` do Podman não abre o store
(`'overlay' is not supported over btrfs`). A imagem
`docker.io/qdrant/qdrant:latest` **existe** no store rootless local (não é
preciso descarregar), mas fica inacessível enquanto o store não abrir. O gate
distingue agora "storage indisponível" de "imagem ausente" e mostra o erro real.

Sem alterar a configuração global, o gate aceita um store isolado já preparado:

```bash
# uma vez, num store próprio (exige a imagem carregada nesse store)
export LUNA_QDRANT_GATE_STORAGE_DRIVER=vfs
export LUNA_QDRANT_GATE_PODMAN_ROOT="$HOME/.local/share/luna-podman-vfs"
bash qualification/run_qdrant_gate.sh "$PWD" /tmp/qdrant-gate.log
```

`LUNA_QDRANT_GATE_PODMAN_ROOT` acrescenta `--root/--runroot` e
`LUNA_QDRANT_GATE_STORAGE_DRIVER` acrescenta `--storage-driver` a todas as
chamadas `podman`; o driver **exige** um root isolado (recusa-se a aplicar-se ao
store global). Sem estas variáveis nada muda. Alternativa de sistema:
instalar `fuse-overlayfs` (não instalado) e usá-lo como `overlay.mount_program`.
Nenhuma das duas altera o store global nem descarrega imagens.

### Dependências live (etapa 1)

A suite canónica não exige serviços, mas os testes que precisam de um modelo ou
de modelos de parser já não assumem que o endpoint os tem:

- `bge-m3` ausente no Ollama: SKIP local com razão; FAIL com
  `LUNA_REQUIRE_SERVICES=1`.
- Modelos PDF do Docling ausentes do cache HuggingFace (o parser corre com
  `HF_HUB_OFFLINE=1`): SKIP local com razão; FAIL no estrito. Um erro real de
  parsing continua FAILED e nunca é classificado como dependência.
- Modelo do slot `SECURITY` (`cy4k:latest` por omissão) ausente: SKIP local;
  FAIL no estrito. Não se substitui por um modelo geral em silêncio.

### Jobs P1-C

Os testes de jobs exigem o user manager systemd, cgroup v2 e bwrap funcionais.
Para diagnosticar num host onde ficam `QUEUED`:

```bash
bash qualification/diagnose_jobs.sh "$PWD" /tmp/luna-jobs-diag
```

Recolhe `systemctl --user is-system-running`, `cgroup.controllers`, versão do
bwrap, um scope transiente descartável e os logs reais
`$TMPDIR/m512-job-*/state/logs/*` (o `--basetemp` do pytest não os contém).
Copia-os para `OUT/jobs/<dir>/`, regista `pytest_rc`, `collector_rc` e
`artefactos=N`, e devolve sempre o exit do pytest. Só recolhe directórios
criados nesta execução (snapshot antes/depois) e não segue symlinks.

## Proteção do Qdrant persistente
Sem `AI_QDRANT_URL` (ou vazio) o `tests/conftest.py` define um descarte (`http://127.0.0.1:9`): nenhum teste herda 127.0.0.1:6333.
Os testes que escrevem em Qdrant (`tests/_env.py: qdrant_gate`, `rag_state`, `qdrant_unsafe_reason`) só aceitam um alvo:
- `http` com IP **literal** loopback (127.0.0.1 ou ::1; `localhost` recusado), porto fora de 6333/6334;
- declarado efémero: `LUNA_QDRANT_EPHEMERAL=1` (local) ou, em modo estrito, `LUNA_QDRANT_GATE_CONTAINER` + `LUNA_QDRANT_GATE_URL == AI_QDRANT_URL` (só o gate).
Um túnel em porto alto (ex. 16333) sem declaração dá SKIP. É guarda contra acidentes, não contra quem forja variáveis.
`LUNA_REQUIRE_SERVICES` fora de `""|0|false|no|off` liga o modo estrito (fail-closed); `service_gate(strict=False)` não o anula.
O conftest também substitui qualquer `AI_QDRANT_URL` herdado que seja 6333/6334, fora do loopback ou não declarado efémero (protege os testes que usam `AgentConfig()` sem `_env`, como `test_freeze_a4`).
Protegidos por `_env`: 5b5, 5b reliability, `test_documents`, `test_knowledge`, `test_memory`, 5b6, 5d e 5e live. Estes três últimos e `test_knowledge/memory/documents` usam `skipUnless`: em modo estrito saltam em vez de falhar (fora do âmbito do gate).
Fora do alcance: benchmarks/experiments que constroem `AgentConfig()` fora do pytest, e `pytest --noconftest`.
Custo: quem corria estes testes contra o Qdrant em 6333 passa a ter SKIP (mesmo com modo estrito nos `skipUnless` antigos: `test_knowledge`,
`test_memory`, `test_documents` só saltam, não falham). Não há override para o porto persistente.

## Limites conhecidos
- A imagem `docker.io/qdrant/qdrant:latest` não está fixada por digest; o `image_id` fica registado mas não é comparado entre corridas.
- O gate prova `passed == coletados` do âmbito, não que cada teste exerce o Qdrant (as fixtures autouse e a execução real com o serviço é que o provam).
- O manifest tem integridade, não autenticidade (sem âncora externa).

Cenários adversariais: `tests/test_qdrant_gate_script.py` (podman/ss/curl falsos) e `tests/test_qdrant_target_protection.py`.
