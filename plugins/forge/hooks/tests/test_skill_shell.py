#!/usr/bin/env python3
"""Guardas no comando injetado por skill (`!`cmd`` no SKILL.md), evento PreSkillShellCommand.

O Claude Code (2.1.332+) não dispara PreToolUse para esse comando: dispara PreSkillShellCommand,
com o mesmo `tool_input.command`, `tool_name` Bash e campos próprios (`command_name`,
`command_source`, `invoked_by`). Cada guarda de shell tem de decidir igual nos dois eventos, e o
hooks.json tem de registrá-las lá com `onFailure: "block"`.

Roda com: python3 hooks/tests/test_skill_shell.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASOS = []
GUARDAS_DE_SHELL = ("deny-orchestrator-bash-writes.py", "guarda-scout.sh",
                    "git-identidade-local.py", "guarda-dev-servidor.sh")
GUARDAS_QUE_FALHAM_FECHADAS = GUARDAS_DE_SHELL + ("deny-orchestrator-code-edits.sh",
                                                  "guarda-tester.py")
HOOKS_DE_CONFORTO = ("rtk-root.sh", "volta-pasta-base.py", "largura-despacho.py",
                     "delega-varredura.py", "subagent-turn-budget.sh")
CAMPOS_DA_SKILL = {"command_name": "forge:exemplo", "command_source": "plugin",
                   "invoked_by": "claude", "tool_use_id": "skill-shell-1"}


def caso(nome):
    def registra(fn):
        CASOS.append((nome, fn))
        return fn
    return registra


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def _projeto(base):
    """Repo git sem identidade local, com HOME vazio (sem identidade global)."""
    projeto = os.path.join(base, "projeto")
    os.makedirs(os.path.join(projeto, "src"))
    subprocess.run(["git", "init", "-q", projeto], check=True, env=_env(base))
    return projeto


def _env(base, **extra):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CLAUDE_", "GIT_")) and k != "HOME"}
    home = os.path.join(base, "home")
    os.makedirs(home, exist_ok=True)
    env.update(HOME=home, GIT_CONFIG_NOSYSTEM="1", FORGE_STATE_DIR=os.path.join(base, "estado"))
    env.update(extra)
    return env


def _roda(script, payload, env):
    interprete = "bash" if script.endswith(".sh") else "python3"
    r = subprocess.run([interprete, os.path.join(HOOKS, script)], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=30)
    saida = json.loads(r.stdout) if r.stdout.strip() else {}
    decisao = (saida.get("hookSpecificOutput") or {}).get("permissionDecision")
    return r.returncode, decisao or ("deny" if r.returncode == 2 else "allow")


def _payload(evento, comando, cwd, papel=None):
    p = {"session_id": "s-skill", "hook_event_name": evento, "tool_name": "Bash", "cwd": cwd,
         "tool_input": {"command": comando}}
    if evento == "PreSkillShellCommand":
        p.update(CAMPOS_DA_SKILL)
    if papel:
        p.update(agent_id=f"a-{papel}", agent_type=f"forge:{papel}")
    return p


def _mesma_decisao(script, papel, barrado, liberado, env_extra=None):
    """Nega `barrado` e libera `liberado` em PreSkillShellCommand, igual ao PreToolUse."""
    base = tempfile.mkdtemp(prefix="forge-skill-shell-")
    try:
        projeto = _projeto(base)
        env = _env(base, CLAUDE_PROJECT_DIR=projeto, **(env_extra or {}))
        for comando, esperado in ((barrado, "deny"), (liberado, "allow")):
            comando = comando.format(projeto=projeto)
            decisoes = {ev: _roda(script, _payload(ev, comando, projeto, papel), env)
                        for ev in ("PreToolUse", "PreSkillShellCommand")}
            ok(decisoes["PreSkillShellCommand"] == decisoes["PreToolUse"],
               f"{script}: {comando!r} decide diferente nos eventos: {decisoes}")
            ok(decisoes["PreSkillShellCommand"][1] == esperado,
               f"{script}: {comando!r} devia dar {esperado}: {decisoes}")
    finally:
        shutil.rmtree(base, ignore_errors=True)


@caso("raiz: escrita de código por comando de skill é negada")
def _a():
    _mesma_decisao("deny-orchestrator-bash-writes.py", None,
                   "echo x > {projeto}/src/app.ts", "git status")


@caso("scout: gravar no projeto por comando de skill é negado")
def _b():
    _mesma_decisao("guarda-scout.sh", "scout", "touch {projeto}/notas.txt", "git status")


@caso("identidade: commit sem identidade local por comando de skill é negado")
def _c():
    _mesma_decisao("git-identidade-local.py", None, "git commit -m x", "git status")


@caso("dev: subir a app por comando de skill é negado")
def _d():
    _mesma_decisao("guarda-dev-servidor.sh", "dev", "pnpm dev", "pnpm build")


def _handlers(evento):
    with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as f:
        dados = json.load(f)
    for grupo in dados["hooks"].get(evento, []):
        for h in grupo["hooks"]:
            yield grupo.get("matcher"), os.path.basename(h["command"].rstrip('"')), h


@caso("hooks.json registra as quatro guardas em PreSkillShellCommand (Bash|PowerShell, block)")
def _e():
    registrados = {nome: (m, h.get("onFailure")) for m, nome, h in _handlers("PreSkillShellCommand")}
    for nome in GUARDAS_DE_SHELL:
        ok(registrados.get(nome) == ("Bash|PowerShell", "block"), f"{nome}: {registrados.get(nome)}")


GUARDAS_CALADAS_NO_POWERSHELL = GUARDAS_DE_SHELL
# Comando que cada guarda NEGA em bash; no PowerShell todas devem sair em silêncio (LIMITE).
_BARRADO_POR_GUARDA = {
    "deny-orchestrator-bash-writes.py": (None, "echo x > {p}/src/app.ts"),
    "guarda-scout.sh": ("scout", "touch {p}/notas.txt"),
    "git-identidade-local.py": (None, "git commit -m x"),
    "guarda-dev-servidor.sh": ("dev", "pnpm dev"),
}


@caso("PowerShell em PreSkillShellCommand: as 4 guardas de shell saem em silêncio (LIMITE)")
def _g():
    ok(set(GUARDAS_CALADAS_NO_POWERSHELL) == set(_BARRADO_POR_GUARDA) == set(GUARDAS_DE_SHELL),
       "o teste precisa cobrir as 4 guardas de shell")
    base = tempfile.mkdtemp(prefix="forge-skill-shell-")
    try:
        projeto = _projeto(base)
        env = _env(base, CLAUDE_PROJECT_DIR=projeto)
        for script in GUARDAS_CALADAS_NO_POWERSHELL:
            papel, comando = _BARRADO_POR_GUARDA[script]
            p = _payload("PreSkillShellCommand", comando.format(p=projeto), projeto, papel)
            bash = _roda(script, p, env)
            ok(bash[1] == "deny", f"{script}: o comando devia ser negado em Bash: {bash}")
            p["tool_name"] = "PowerShell"
            ok(_roda(script, p, env) == (0, "allow"), f"{script} não ficou calado no PowerShell")
    finally:
        shutil.rmtree(base, ignore_errors=True)


@caso("onFailure block só nas guardas de segurança; conforto segue com falha aberta")
def _f():
    for evento in ("PreToolUse", "PreSkillShellCommand", "PostToolUse", "UserPromptSubmit"):
        for _, nome, h in _handlers(evento):
            if nome in HOOKS_DE_CONFORTO:
                ok("onFailure" not in h, f"{evento}/{nome} não pode falhar fechado")
    pre = {nome: h.get("onFailure") for _, nome, h in _handlers("PreToolUse")}
    for nome in GUARDAS_QUE_FALHAM_FECHADAS:
        ok(pre.get(nome) == "block", f"PreToolUse/{nome}: onFailure={pre.get(nome)}")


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
    print(f"\n{len(CASOS) - falhas}/{len(CASOS)} casos passaram")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
