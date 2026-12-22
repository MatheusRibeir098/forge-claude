#!/usr/bin/env python3
"""PreToolUse: o `tester` valida, não delega.

Quem coordena agentes é só a raiz. Um `tester` que dispara `Workflow`, `Agent`, `SendMessage`
ou carrega as skills que lançam lote (`forge:executar-lote`, `forge:investigar`) vira
orquestrador em causa própria: o veredito deixa de ser dele, e o `require-tester.py` passa a
contar como validação o trabalho de quem ele mandou fazer. O `disallowedTools` do
`agents/tester.md` cobre `Agent` e `Workflow`; este hook é a barreira que vale também para
`SendMessage` e para as skills de lote, que o frontmatter não alcança.

Só vale para subagente (payload com `agent_id`) cujo `agent_type` é `tester`, `forge-tester`
ou termina em `:tester` (`forge:tester`, `plugin:forge:tester`), sem diferenciar caixa. Qualquer outra skill segue liberada (o modo browser carrega
`forge:e2e-chrome`). Payload ilegível ou de outro papel sai em silêncio, decidido antes da
análise; erro na análise de uma chamada do tester nega (falha fechada,
`lib/saida_hook`).
Só stdlib.
"""
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))

from saida_hook import motivo_de_falha, nega  # noqa: E402

FERRAMENTAS_DE_DELEGACAO = frozenset({"Workflow", "Agent", "Task", "SendMessage"})  # Task = Agent antigo
SKILLS_DE_LOTE = frozenset({"executar-lote", "investigar"})

MOTIVO = (
    "O `tester` não delega: {o_que} é coordenação de agentes, e isso é só da raiz. Valide "
    "você mesmo com as ferramentas que tem e, se a tarefa pede outro agente (um `dev` para "
    "corrigir, outro lote), devolva o veredito com essa recomendação — o orquestrador decide."
)


def _skill_de_lote(nome) -> bool:
    """`forge:executar-lote`, `executar-lote` ou `/forge:investigar`; outro plugin não conta."""
    if not isinstance(nome, str):
        return False
    namespace, _, skill = nome.strip().lstrip("/").rpartition(":")
    return namespace in ("", "forge") and skill in SKILLS_DE_LOTE


def _eh_tester(agent_type) -> bool:
    if not isinstance(agent_type, str):
        return False
    tipo = agent_type.strip().lower()
    return tipo in ("tester", "forge-tester") or tipo.endswith(":tester")


def _o_que_nega(d: dict) -> str:
    """Descrição do que o `tester` tentou e não pode; "" quando a chamada é liberada."""
    if not d.get("agent_id") or not _eh_tester(d.get("agent_type")):
        return ""
    ferramenta = d.get("tool_name")
    if ferramenta in FERRAMENTAS_DE_DELEGACAO:
        return f"`{ferramenta}`"
    entrada = d.get("tool_input")
    if ferramenta == "Skill" and isinstance(entrada, dict) and _skill_de_lote(entrada.get("skill")):
        return f"a skill `{entrada.get('skill')}`"
    return ""


def main() -> int:
    try:
        d = json.load(sys.stdin)
    except ValueError:
        return 0  # payload ilegível: não é chamada a julgar
    if not (isinstance(d, dict) and d.get("agent_id") and _eh_tester(d.get("agent_type"))):
        return 0  # outros papéis seguem livres
    try:
        o_que = _o_que_nega(d)
    except Exception as erro:  # noqa: BLE001 — falha fechada: análise que quebra nega
        nega(d, motivo_de_falha(erro))
        return 0
    if o_que:
        nega(d, MOTIVO.format(o_que=o_que))
    return 0


if __name__ == "__main__":
    sys.exit(main())
