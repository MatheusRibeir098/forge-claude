"""Papel de um agente do Forge a partir do `agent_type` (SubagentStop) ou do `subagent_type`
(PostToolUse do `Agent`).

Vale só o agente do PRÓPRIO Forge: o nome puro (`tester`), com o namespace do plugin
(`forge:tester`, `plugin:forge:tester`) ou na forma com hífen (`forge-tester`), sem diferenciar
caixa nem espaço nas pontas. Namespace de outro plugin (`outro:tester`) e namespace vazio
(`:tester`) não têm papel: para quem APROVA entrega, um agente alheio dizendo "PASSOU" não é
o `tester` do Forge.

A `guarda-tester.py` usa uma regra mais larga (qualquer `*:tester`) de propósito: lá o papel
RESTRINGE ferramentas, e errar para o lado de restringir é o lado seguro.

Duas réguas, uma por direção do erro:
  - `papel_do_forge` é LENIENTE (variantes de caixa, espaço, `plugin:forge:`, `forge-`). Serve
    a quem RESTRINGE (scout, dev): variante a mais só aumenta a restrição.
  - `eh_tester_do_forge` é ESTRITA: só `tester` e `forge:tester`, exatos (sem caixa, sem espaço,
    sem `forge-tester`, sem `plugin:forge:tester`, sem `:tester`). Serve a quem LIBERA: o
    veredito do tester apaga entrega pendente e conta como "tester em andamento", então
    aceitar variante dava a um agente alheio o poder de aprovar.
"""

NAMESPACES_DO_FORGE = ("forge", "plugin:forge")
PREFIXO_COM_HIFEN = "forge-"


def papel_do_forge(tipo) -> str:
    """`dev`, `tester`, `scout`... do Forge; "" para tipo alheio, vazio ou que não é texto."""
    if not isinstance(tipo, str):
        return ""
    normal = tipo.strip().lower()
    namespace, separador, papel = normal.rpartition(":")
    if separador:
        return papel if namespace in NAMESPACES_DO_FORGE else ""
    if normal.startswith(PREFIXO_COM_HIFEN):
        return normal[len(PREFIXO_COM_HIFEN):]
    return normal


TIPOS_ESTRITOS_DO_TESTER = ("tester", "forge:tester")


def eh_tester_do_forge(tipo) -> bool:
    """Casamento estrito, para as checagens que LIBERAM: só `tester` e `forge:tester` exatos."""
    return isinstance(tipo, str) and tipo in TIPOS_ESTRITOS_DO_TESTER
