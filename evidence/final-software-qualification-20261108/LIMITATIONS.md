# Limitations

- E2E real não foi executado com um modelo válido.
- Prova live STRICT 3/3 não foi executada.
- Suite canónica completa não foi executada num ambiente limpo.
- Não existem Task IDs, Run IDs, artefactos live, hashes de artefactos live ou
  resultados de oráculo novos.
- A causa histórica concreta da exceção do planner não foi recuperada.
- A validação determinística cobre o contrato, mas não substitui a integração
  real com o modelo e o transporte.
- O oráculo externo histórico não inclui Task ID no JSON; continua uma
  limitação formal.
- O teste E2E real foi tentado durante a verificação e falhou antes de qualquer
  inferência válida por `NO_FALLBACK_AVAILABLE`/Qdrant; essa tentativa não é
  contabilizada como prova live.
- A revisão independente é estática e de testes; não é uma auditoria live.
