#!/usr/bin/env python3
"""PreToolUse (Bash, sessão-raiz): se o shell da sessão principal ficou fora da pasta base do
projeto, reescreve o comando para `cd "<raiz>" && <comando original>`.

POR QUE EXISTE: a cwd do shell persiste entre chamadas de Bash. Quando o orquestrador roda um
`cd /outra/pasta` solto para ler algo e não volta, as chamadas seguintes rodam fora da raiz e
as regras/arquivos de `.claude/` da pasta base deixam de valer.

COMPOSIÇÃO COM `rtk-root.sh` — decisão: UM ÚNICO escritor de `updatedInput`.
Hooks PreToolUse do mesmo evento rodam em paralelo e recebem o MESMO comando original; se os
dois reescrevessem, a resposta que terminasse por último venceria e uma reescrita anularia a
outra (a ordem em hooks.json não resolve). Então, quando a cwd está fora da raiz, o
`rtk-root.sh` fica calado e ESTE hook chama o `rtk-root.sh` (com FORGE_VOLTA_COMPOSE=1) só para
descobrir se o rtk reescreveria o comando, e emite `cd "<raiz>" && <comando já com rtk>`. Com a
cwd na raiz este hook não faz nada e o `rtk-root.sh` age sozinho. Do veredito do
rtk só o comando é aproveitado: o `permissionDecision` dele é descartado de propósito — este
hook nunca devolve `permissionDecision`, para não pular o sistema de permissões.

PASTA BASE EM WORKTREE: quando a cwd está numa worktree ligada ao repo da raiz (EnterWorktree,
`<raiz>/.claude/worktrees/<nome>` ou `git worktree add ../x`), a pasta base é a raiz DA WORKTREE
(lib/pasta_base.py). Reescrever para `cd <raiz>` mandaria o git para a raiz principal e, em sessão
de fundo, o guarda de isolamento do Claude Code recusaria todo git.

COMANDO COM `&` (segundo plano): `cd raiz && sleep 1 &` roda o `cd` no subshell de fundo e o shell
não volta. Nesse caso o comando vai agrupado: `cd raiz && { cmd\n}`, e o `cd` roda no shell.

NUNCA QUEBRA A CHAMADA: qualquer exceção ou payload estranho => exit 0 sem saída.

MONITOR FICA DE FORA (decisão): o hooks.json liga este hook e o `rtk-root.sh` só ao Bash. O
Monitor roda o comando num processo de fundo próprio, que não muda a cwd do shell (não causa a
deriva que este hook corrige), e o rtk compactaria a saída que o Monitor transmite linha a linha
como eventos, quebrando a espera (`until ...; do sleep 1; done`) e o filtro de quem monitora.
As guardas que só LEEM o comando (escrita do orquestrador, identidade git, guarda do dev) valem
para Bash e Monitor.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from pasta_base import destino_da_volta  # noqa: E402
from shell_tokens import tokeniza  # noqa: E402

RTK_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rtk-root.sh")
RTK_TIMEOUT_SEGUNDOS = 10


def _entre_aspas(caminho: str) -> str:
    """Aspas duplas do shell, escapando o que ainda é especial dentro delas."""
    for especial in ("\\", '"', "$", "`"):
        caminho = caminho.replace(especial, "\\" + especial)
    return f'"{caminho}"'


def _comando_via_rtk(payload: dict, comando: str) -> str:
    """Comando reescrito pelo rtk-root.sh, ou o original se o rtk não agiu/falhou."""
    try:
        env = dict(os.environ, FORGE_VOLTA_COMPOSE="1")
        resultado = subprocess.run(
            ["bash", RTK_ROOT], input=json.dumps(payload), env=env,
            capture_output=True, text=True, timeout=RTK_TIMEOUT_SEGUNDOS,
        )
        saida = json.loads(resultado.stdout)
        novo = saida["hookSpecificOutput"]["updatedInput"]["command"]
        return novo if isinstance(novo, str) and novo.strip() else comando
    except Exception:
        return comando


def _vai_ao_fundo(comando: str) -> bool:
    try:
        return "&" in tokeniza(comando)
    except ValueError:
        return False


def _com_prefixo_cd(destino: str, comando: str) -> str:
    """`cd destino && comando`, agrupado se o comando tiver `&` para o `cd` valer no shell."""
    if _vai_ao_fundo(comando):
        return f"cd {_entre_aspas(destino)} && {{ {comando}\n}}"
    return f"cd {_entre_aspas(destino)} && {comando}"


def _aviso(cwd: str, raiz: str) -> str:
    return (
        f"[pasta base] o shell estava em {cwd}; voltei para {raiz}. "
        "Use `cd x && cmd` ou caminhos absolutos, não `cd` solto."
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict) or payload.get("tool_name") != "Bash":
            return 0
        # Mesmo critério dos outros hooks: a raiz é quem não tem agent_id. Com `claude --agent X`
        # a raiz traz agent_type sem agent_id, e por isso agent_type não conta como subagente.
        if payload.get("agent_id"):
            return 0

        raiz = os.environ.get("CLAUDE_PROJECT_DIR")
        cwd = payload.get("cwd")
        tool_input = payload.get("tool_input")
        if not raiz or not isinstance(cwd, str) or not cwd or not isinstance(tool_input, dict):
            return 0
        comando = tool_input.get("command")
        if not isinstance(comando, str) or not comando.strip():
            return 0
        destino = destino_da_volta(cwd, raiz)
        if destino is None:
            return 0

        base = _comando_via_rtk(payload, comando)
        novo_input = dict(tool_input, command=_com_prefixo_cd(destino, base))
        print(json.dumps({
            "systemMessage": _aviso(cwd, destino),
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "updatedInput": novo_input,
            },
        }, ensure_ascii=False))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
