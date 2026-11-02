# P1-B — revisão integrada de segurança (2026-11-02)

## Estado da revisão

Revisão integrada de P1-B.1a, P1-B.1b, P1-B.1c e P1-B.1d.

- P1-B.1d: **VERIFIED** no contrato CONNECT/túnel definido.
- P1-B global: **PARTIALLY VERIFIED**; os riscos residuais e as limitações
  de compatibilidade estão explícitos abaixo.
- P1-B não deve ser apresentado como security closure universal.

## Matriz de garantias

| Área | Garantia | Estado | Evidência |
|---|---|---|---|
| P1-B.1a | Authority/URL canónico; Host reescrito; ambiguidades rejeitadas | VERIFIED | 14 testes; `P1-B1a-evidence.json` |
| P1-B.1b | Request framing HTTP/1.1 estrito; CL/TE; hop-by-hop; um pedido | VERIFIED | 26 testes; `P1-B1b-evidence.json` |
| P1-B.1c | Response framing estrito; CL/TE; HEAD/204/304; 1xx/101; hop-by-hop | VERIFIED | 19 testes; `P1-B1c-evidence.json` |
| P1-B.1d | CONNECT authority, DNS/connect alignment, relay opaco, limites, cancelamento | VERIFIED | 20 testes; `P1-B1d-evidence.json` |
| P1-B global | Cobertura integrada e ausência de bypass conhecido no âmbito | PARTIALLY VERIFIED | suites + esta revisão |
| P1-A | Filesystem/workspace; exclusividade não demonstrada | PARTIALLY VERIFIED | fases P1-A anteriores |
| P1-C | Seccomp/cgroups e hardening restante | NOT VERIFIED | não iniciado |
| P1-D | Revogação/rotação | NOT VERIFIED | não iniciado |
| P2 | Arquitetura agentic | NOT VERIFIED | não iniciado |

## Incompatibilidades e caminhos alternativos

- Requests HTTP normais, respostas HTTP e CONNECT são caminhos separados.
  CONNECT não usa o parser HTTP após os headers nem depois do 200.
- O parser de requests P1-B.1b mantém Host authority; o CONNECT usa a
  authority do request-target e, se existir Host, exige correspondência.
- O parser de respostas P1-B.1c não é aplicado ao tráfego do túnel.
- CONNECT usa o mesmo `EgressPolicy` e o mesmo `_resolve`/`_ip_ok`; não há
  nova allowlist nem bypass por redirect (redirects são apenas bytes HTTP
  no caminho normal e continuam sujeitos à allowlist no pedido seguinte).
- DNS é resolvido uma vez; o connect usa um `sockaddr` validado e não há
  re-resolução entre autorização e ligação.
- Nenhum `200` CONNECT é enviado antes de `_connect` confirmar o upstream.
- Erros antes do estabelecimento devolvem 403; depois do 200, o túnel só
  fecha, sem injetar respostas HTTP.

## Riscos residuais aceites/documentados

1. **Sinergia de recursos:** `max_conns` é global; não há quotas por agente
   ou tarefa. O túnel tem 300 s totais, 30 s de inatividade e 64 MiB por
   default.
2. **DNS:** a confiança no resolver permanece. A validação impede rebinding
   entre resolução e connect, mas não impede um resolver comprometido de
   devolver um IP público permitido.
3. **TLS:** permanece opaco; não há inspeção, MITM ou autenticação de
   certificados pelo proxy.
4. **Compatibilidade CONNECT:** porta explícita obrigatória, IPv6 com
   brackets, Host opcional mas coincidente, `CL`/`TE`/`Expect` rejeitados.
5. **HTTP:** respostas close-delimited, `1xx`, `101`, extensões/trailers de
   chunk e headers multi-valor além de `Set-Cookie` são rejeitados.
6. **Upgrade/WebSocket:** não suportado; deny-by-default.
7. **Limites de memória:** relay e respostas são bufferizados/limitados;
   não há streaming para corpos grandes.
8. **Allowlist literais IPv6:** `parse_egress` continua a rejeitar IPs
   literais (incluindo IPv6) na configuração; fail-closed, limitação
   funcional documentada.
9. **Suites completas:** `full-1` e `full-2` tiveram falhas temporais SQLi
   e/ou live Ollama, reproduzidas na base ou isoladas; não são falhas dos
   testes P1-B. Não houve uma execução integralmente verde sem ambiente
   favorável.

## Revisão adversarial

- P1-B.1d passou revisão independente com um achado HIGH: o limite de bytes
  não cobria buffers em voo. Corrigido com teto simultâneo de `total`,
  `to_up`, `to_client`, `total+buffered` e limite de cada `recv` por `room`.
- Re-revisão do achado: **SEM BLOQUEIOS**.
- Revisão integrada: **SEM BLOQUEIOS** nos caminhos CONNECT, request e
  response; riscos acima são limitações, não bypass conhecido.

## Conclusão

O âmbito P1-B tem agora garantias verificáveis para authority, framing de
pedido, framing de resposta e túneis CONNECT no subconjunto documentado.
Contudo, P1-B global fica **PARTIALLY VERIFIED** enquanto os riscos de
recursos/DNS/TLS e as limitações de compatibilidade não forem aceites
operacionalmente e enquanto não existir uma suite integralmente verde num
ambiente estável.
