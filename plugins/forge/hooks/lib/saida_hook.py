"""Saída comum das guardas de segurança: negação com o `hookEventName` do próprio evento e o
padrão único de FALHA FECHADA.

POR QUE EXISTE: guarda que engole exceção e sai com 0 libera a chamada, e o `onFailure: block`
do `hooks.json` não vê nada (o processo terminou bem). O padrão das guardas do Forge é:
  1. decidir ANTES do `try` se o payload é da guarda (JSON ilegível, ferramenta ou papel de
     fora saem em silêncio, sem exceção envolvida);
  2. analisar dentro do `try`; qualquer exceção vira negação explícita com o motivo
     `guarda falhou ao analisar: <erro curto>` (`motivo_de_falha`), nunca liberação.

`hookEventName`: a doc oficial (code.claude.com/docs/en/hooks, seção PreSkillShellCommand) aceita
`PreToolUse` para script compartilhado entre os dois eventos e `PreSkillShellCommand` para o
evento de skill. A resposta ecoa o `hook_event_name` do payload quando é um desses dois.
"""
import json

EVENTOS_DE_NEGACAO = ("PreToolUse", "PreSkillShellCommand")
EVENTO_PADRAO = "PreToolUse"
_TAMANHO_MAXIMO_DO_ERRO = 160


def evento_de_resposta(payload):
    """`hook_event_name` do payload quando é evento que aceita negação; senão `PreToolUse`."""
    evento = payload.get("hook_event_name") if isinstance(payload, dict) else None
    return evento if evento in EVENTOS_DE_NEGACAO else EVENTO_PADRAO


def comando_do_payload(payload):
    """`tool_input.command` quando é texto (inclusive vazio); senão None."""
    entrada = payload.get("tool_input") if isinstance(payload, dict) else None
    comando = entrada.get("command") if isinstance(entrada, dict) else None
    return comando if isinstance(comando, str) else None


def nega(payload, motivo):
    """Imprime a negação no formato do PreToolUse, com o evento coerente com o payload."""
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": evento_de_resposta(payload),
        "permissionDecision": "deny",
        "permissionDecisionReason": motivo,
    }}, ensure_ascii=False))


def bloqueia(motivo):
    """Bloqueio de evento sem permissão (Stop, SubagentStop, PostToolUse): `decision: block`."""
    print(json.dumps({"decision": "block", "reason": motivo}, ensure_ascii=False))


def motivo_de_falha(erro):
    """`guarda falhou ao analisar: <Tipo: mensagem>`, curto."""
    texto = f"{type(erro).__name__}: {erro}".strip()
    return "guarda falhou ao analisar: " + texto[:_TAMANHO_MAXIMO_DO_ERRO]
