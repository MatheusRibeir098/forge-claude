#!/usr/bin/env python3
"""Corpo do deny-orchestrator-code-edits.sh (ver o comentário de lá): o orquestrador não escreve
código de produto; subagente (com agent_id) escreve livre.

O payload chega pelo STDIN. Não passe por variável de ambiente: um Write/Edit acima de ~128 KiB
estoura MAX_ARG_STRLEN no execve, o hook sai com 126 e, com `onFailure: block`, toda escrita
grande ficaria bloqueada (regressão da 0.5.0).
"""
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from decisao_escrita import (  # noqa: E402
    DECISAO_ESTADO, Decisao, alias_de_proc, avalia_escrita, raiz_do_payload, toca_estado,
)
from saida_hook import motivo_de_falha, nega  # noqa: E402


def _candidatos(file_path, cwd):
    """Relativo: a ferramenta o resolve contra o cwd do payload, não contra a raiz (com cwd em
    <repo>/src, `../src/a.ts` é <repo>/src/a.ts). Avalia também contra a raiz; basta uma negar."""
    candidatos = [file_path]
    if isinstance(file_path, str) and file_path and not os.path.isabs(file_path) \
            and isinstance(cwd, str) and cwd:
        candidatos.insert(0, os.path.join(os.path.abspath(cwd), file_path))
    return candidatos


def _candidatos_absolutos(file_path, cwd):
    """`file_path` como caminho absoluto normalizado (relativo contra o cwd do payload; o
    `/proc/<x>/cwd|root` trocado pelo alvo real)."""
    if not file_path:
        return []
    base = os.path.abspath(cwd) if isinstance(cwd, str) and cwd else os.getcwd()
    caminho = alias_de_proc(file_path, base)
    return [os.path.normpath(os.path.join(base, caminho))]


def _decisao_de_caminho_invalido(d):
    """`file_path` que não é texto (número, lista...): o alvo não dá para avaliar. Subagente
    escreve livre (liberado); a raiz é negada com motivo, não por exceção."""
    if d.get("agent_id"):
        return None
    return Decisao(False, modo="caminho de escrita inválido",
                   permitido_desc="um `file_path` de texto: a escrita é avaliada pelo caminho")


def _decisao(d):
    """Primeira decisão que nega, ou None se a escrita está liberada."""
    # NotebookEdit traz o alvo em notebook_path; Write/Edit, em file_path.
    tool_input = d.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    file_path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    if not isinstance(file_path, str):
        return _decisao_de_caminho_invalido(d)
    if any(toca_estado(c) for c in _candidatos_absolutos(file_path, d.get("cwd"))):
        return DECISAO_ESTADO  # a pasta de estado dos hooks é de TODOS os papéis, subagente incluso
    raiz = raiz_do_payload(d)
    subagente = bool(d.get("agent_id"))  # dev/tester: livre (avalia_escrita já o libera)
    return next((x for x in (avalia_escrita(c, raiz, subagente=subagente)
                             for c in _candidatos(file_path, d.get("cwd")))
                 if not x.liberado), None)


def main():
    try:
        d = json.loads(sys.stdin.read())
    except ValueError:
        return  # payload ilegível: não bloqueia
    if not isinstance(d, dict):
        return
    # Falha fechada: análise que quebra nega (o `onFailure: block` não vê exceção engolida).
    try:
        decisao = _decisao(d)
    except Exception as erro:
        nega(d, motivo_de_falha(erro))
        return
    if decisao is None:
        return
    if decisao is DECISAO_ESTADO:
        nega(d, "Nada grava, apaga ou move sob a pasta de estado dos hooks do Forge, para nenhum "
                f"papel (orquestrador, dev, tester...). Permitido: {decisao.permitido_desc}.")
        return
    reason = (
        f"O Forge (orquestrador) não escreve código de produto. Modo detectado: {decisao.modo}. "
        f"Permitido neste modo: {decisao.permitido_desc}. Monte um briefing e invoque o subagente "
        "dev via ferramenta Agent."
    )
    nega(d, reason)


if __name__ == "__main__":
    main()
