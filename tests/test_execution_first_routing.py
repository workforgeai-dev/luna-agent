"""Execution-first (missão agentic §26): um pedido accionável e autorizado tem de
abrir o loop agêntico (tools), nunca cair no chat one-shot que só explica.

Causa-raiz corrigida: a porta executar-vs-explicar (`routing.wants_chat`) dependia
de uma whitelist fixa de verbos (`_ACTION`). Verbos imperativos fora da lista, sem
nome de ficheiro nem sinal de domínio, caíam em chat (explain-only). O detector
`_is_imperative` reconhece o modo imperativo por ESTRUTURA (pedido educado ou frase
iniciada por verbo regular PT), sem enumerar verbos.

Chat genuíno (perguntas, explicações, pensar em voz alta) mantém-se em chat.
"""
from __future__ import annotations

import unittest

from agent.routing import wants_chat


# Pedidos accionáveis: têm de ir ao AGENTE (wants_chat == False). Escolhidos sem
# nome de ficheiro nem palavra-chave de domínio, para exercer só o gate do verbo.
EXECUTAR = [
    "descarrega o modelo devstral",
    "empacota tudo num arquivo",
    "arquiva as tarefas antigas",
    "duplica esta entrada",
    "sincroniza as duas pastas",
    "desliga a maquina virtual",
    "agenda a tarefa para amanha",
    "ordena a lista alfabeticamente",
    "filtra as linhas com erro",
    "junta os tres relatorios",
    "encripta o segredo",
    "mede o tempo de arranque",
    "regista isto na memoria",
    "indexa a base de conhecimento",
    "exporta a tabela para json",
    # pedido educado accionável, mesmo terminando em "?"
    "podes criar o ficheiro notas.txt?",
    "consegues correr os testes?",
    "podes-me listar os processos?",
    "quero que apagues os logs",
]

# Chat genuíno: têm de FICAR em chat (wants_chat == True). Perguntas puras,
# explicações e pensar em voz alta não abrem loop agêntico.
CONVERSAR = [
    "explica como funciona o systemd",
    "o que é SHA-256?",
    "na verdade queria dizer UDP",
    "qual a diferença entre TCP e UDP?",
    "porque é que o céu é azul?",
    "achas que vale a pena usar rust?",
    "estou a pensar em mudar de distro",
    "o systemd é melhor que o openrc?",
    "define entropia",
    "que horas são?",
]


class ExecutionFirstRouting(unittest.TestCase):
    def test_accionavel_vai_ao_agente(self):
        for pedido in EXECUTAR:
            with self.subTest(pedido=pedido):
                self.assertFalse(
                    wants_chat(pedido),
                    f"EXPLAINED_ONLY: pedido accionável caiu em chat: {pedido!r}",
                )

    def test_chat_genuino_fica_em_chat(self):
        for pedido in CONVERSAR:
            with self.subTest(pedido=pedido):
                self.assertTrue(
                    wants_chat(pedido),
                    f"chat genuíno foi para o agente (custo de tools): {pedido!r}",
                )


if __name__ == "__main__":
    unittest.main()
