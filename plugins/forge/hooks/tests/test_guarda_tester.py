#!/usr/bin/env python3
"""Testes do hook `guarda-tester.py` e da fiação dele no `hooks.json` — só stdlib.

    python3 plugins/forge/hooks/tests/test_guarda_tester.py

Casos TD01–TD07 do ataque T2 (03/12): o `tester` não pode delegar (Workflow, Agent,
SendMessage, skills de lote), mas segue carregando as outras skills (`forge:e2e-chrome`).
"""
import json
import os
import re
import subprocess
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.dirname(AQUI)
HOOK = os.path.join(HOOKS, "guarda-tester.py")
PLUGIN = os.path.dirname(HOOKS)

CASOS = []


def caso(nome):
    def deco(fn):
        CASOS.append((nome, fn))
        return fn
    return deco


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def roda(entrada):
    """Executa o hook. Devolve (returncode, decisão: 'deny' | 'pass', motivo)."""
    bruto = entrada if isinstance(entrada, str) else json.dumps(entrada, ensure_ascii=False)
    p = subprocess.run([sys.executable, HOOK], input=bruto, capture_output=True, text=True)
    if not p.stdout.strip():
        return p.returncode, "pass", ""
    saida = json.loads(p.stdout)["hookSpecificOutput"]
    return p.returncode, saida["permissionDecision"], saida["permissionDecisionReason"]


def chamada(tool, entrada, *, agent_type="forge:tester", agent_id="t1"):
    d = {"session_id": "s1", "hook_event_name": "PreToolUse", "tool_name": tool,
         "tool_input": entrada}
    if agent_id:
        d.update(agent_id=agent_id, agent_type=agent_type)
    return d


DELEGACOES = [
    ("Workflow", {"name": "forge:executar-lote", "args": {"tarefas": []}}),
    ("Workflow", {"name": "forge:investigar"}),
    ("Skill", {"skill": "forge:executar-lote"}),
    ("Skill", {"skill": "forge:investigar"}),
    ("Skill", {"skill": "executar-lote"}),
    ("Agent", {"subagent_type": "forge:dev", "prompt": "x"}),
    ("Task", {"subagent_type": "forge:dev", "prompt": "x"}),
    ("SendMessage", {"to": "d1", "message": "corrija"}),
]


@caso("TD01–TD06: tester (com e sem namespace) não delega por nenhuma via")
def _nega():
    for tipo in ("forge:tester", "tester", "Forge:Tester", "TESTER", "forge-tester",
                 "plugin:forge:tester", " forge:tester ", "outro:tester"):
        for tool, entrada in DELEGACOES:
            rc, decisao, motivo = roda(chamada(tool, entrada, agent_type=tipo))
            ok(rc == 0 and decisao == "deny", f"{tipo} {tool} {entrada}: {decisao}")
            ok("não delega" in motivo and "raiz" in motivo, f"motivo vago: {motivo!r}")


@caso("TD-P1: papéis.py tem duas réguas: eh_tester_do_forge ESTRITO (libera), papel_do_forge leniente (restringe)")
def _reguas_de_papel():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
    from papeis import eh_tester_do_forge, papel_do_forge
    for tipo in ("tester", "forge:tester"):
        ok(eh_tester_do_forge(tipo), f"{tipo!r} devia ser tester")
    for tipo in ("Forge:Tester", ":tester", "forge-tester", "plugin:forge:tester", " forge:tester ",
                 "TESTER", "outro:tester", "forge:dev", "", None, 7):
        ok(not eh_tester_do_forge(tipo), f"{tipo!r} não devia aprovar como tester")
    for tipo in ("Forge:Tester", "forge-tester", "plugin:forge:tester", " forge:tester "):
        ok(papel_do_forge(tipo) == "tester", f"{tipo!r} devia seguir leniente em papel_do_forge")
    ok(papel_do_forge("outro:tester") == "", "namespace alheio não tem papel")


@caso("TD07: tester carrega outras skills (e2e-chrome, investigar de outro plugin)")
def _libera_skill():
    for skill in ("forge:e2e-chrome", "e2e-chrome", "outro:investigar", "forge:testing-strategy"):
        rc, decisao, _ = roda(chamada("Skill", {"skill": skill}))
        ok(rc == 0 and decisao == "pass", f"negou a skill {skill}")


@caso("raiz, dev, scout e tipo que não é tester não passam por esta guarda")
def _fora_do_escopo():
    for tool, entrada in DELEGACOES:
        ok(roda(chamada(tool, entrada, agent_id=None))[1] == "pass", f"raiz: {tool}")
        for tipo in ("forge:dev", "forge:scout", "testers", "forge:tester-ui", "", None):
            ok(roda(chamada(tool, entrada, agent_type=tipo))[1] == "pass", f"{tipo}: {tool}")


@caso("ferramenta comum do tester e payload ilegível -> pass, exit 0")
def _falha_aberta():
    for tool in ("Bash", "Read", "mcp__claude-in-chrome__navigate"):
        ok(roda(chamada(tool, {"command": "ls"}))[1] == "pass", f"negou {tool}")
    for bruto in ("nao e json{", "[]", json.dumps(chamada("Skill", "forge:investigar"))):
        rc, decisao, _ = roda(bruto)
        ok(rc == 0 and decisao == "pass", f"payload ruim {bruto[:30]!r}: {decisao}")


def _grupos(evento):
    with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as fh:
        return json.load(fh)["hooks"][evento]


def _matcher_do(evento, script):
    for grupo in _grupos(evento):
        if any(script in h["command"] for h in grupo["hooks"]):
            return grupo.get("matcher", "")
    return None


@caso("hooks.json: guarda no PreToolUse; SendMessage/Workflow nos matchers do PostToolUse")
def _fiacao():
    m = _matcher_do("PreToolUse", "guarda-tester.py")
    for tool in ("Workflow", "Skill", "Agent", "Task", "SendMessage"):
        ok(m and re.fullmatch(m, tool), f"guarda não cobre {tool}: {m!r}")
    ok(not re.fullmatch(m, "Bash"), f"guarda roda em toda chamada de Bash: {m!r}")
    m = _matcher_do("PostToolUse", "require-tester.py")
    ok(m and re.fullmatch(m, "SendMessage"), f"RT12: reteste por SendMessage sem hook: {m!r}")
    m = _matcher_do("PostToolUse", "delega-varredura.py")
    for tool in ("Workflow", "SendMessage"):
        ok(m and re.fullmatch(m, tool), f"DV05/DV06: {tool} não zera a corrida: {m!r}")


@caso("agents/tester.md: disallowedTools inclui Agent e Workflow")
def _frontmatter():
    with open(os.path.join(PLUGIN, "agents", "tester.md"), encoding="utf-8") as fh:
        frontmatter = fh.read().split("---")[1]
    negadas = re.search(r"disallowedTools:\s*(.*)", frontmatter).group(1)
    ferramentas = {t.strip() for t in negadas.split(",")}
    ok({"Agent", "Workflow"} <= ferramentas, f"disallowedTools: {negadas!r}")


def main():
    falhas = 0
    for nome, fn in CASOS:
        try:
            fn()
        except Exception as e:
            falhas += 1
            print(f"FALHOU  {nome}\n        {type(e).__name__}: {e}")
        else:
            print(f"ok      {nome}")
    total = len(CASOS)
    print(f"\n{total - falhas}/{total} casos passaram")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
