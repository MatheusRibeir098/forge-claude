#!/usr/bin/env python3
"""Testes do hook `volta-pasta-base.py` — só stdlib, sem dependência externa.

    python3 plugins/forge/hooks/tests/test_volta_pasta_base.py

Cada caso roda o hook como processo, com `CLAUDE_PROJECT_DIR` controlado pelo teste. O rtk é
sempre um binário falso (`FORGE_RTK_BIN`) para não depender do rtk da máquina.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

AQUI = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.dirname(AQUI)
HOOK = os.path.join(HOOKS, "volta-pasta-base.py")
RTK_ROOT = os.path.join(HOOKS, "rtk-root.sh")

RAIZ = "/proj/base"
FORA = "/outra/pasta"

CASOS = []

FAKE_RTK = """#!/usr/bin/env python3
import json, sys
d = json.load(sys.stdin)
ti = dict(d["tool_input"], command="rtk " + d["tool_input"]["command"])
print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
    "updatedInput": ti, "permissionDecision": "allow"}}))
"""


def caso(nome):
    def deco(fn):
        CASOS.append((nome, fn))
        return fn
    return deco


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def payload(tool_name="Bash", cwd=FORA, comando="ls -la", **extra):
    d = {"tool_name": tool_name, "cwd": cwd, "session_id": "s",
         "tool_input": {"command": comando, "description": "d"}}
    d.update(extra)
    return d


def roda(script, entrada, raiz=RAIZ, rtk_bin=None):
    env = dict(os.environ)
    env.pop("FORGE_VOLTA_COMPOSE", None)
    env.pop("CLAUDE_PROJECT_DIR", None)
    if raiz is not None:
        env["CLAUDE_PROJECT_DIR"] = raiz
    env["FORGE_RTK_BIN"] = rtk_bin or "/nao/existe/rtk"
    bruto = entrada if isinstance(entrada, str) else json.dumps(entrada)
    cmd = ["python3", script] if script.endswith(".py") else ["bash", script]
    p = subprocess.run(cmd, input=bruto, env=env, capture_output=True, text=True, timeout=30)
    return p.returncode, p.stdout


def saida_json(stdout):
    return json.loads(stdout)["hookSpecificOutput"]


def rtk_falso(tmp):
    caminho = os.path.join(tmp, "rtk")
    with open(caminho, "w") as f:
        f.write(FAKE_RTK)
    os.chmod(caminho, os.stat(caminho).st_mode | stat.S_IXUSR)
    return caminho


@caso("cwd igual à raiz: sem saída")
def _(tmp):
    rc, out = roda(HOOK, payload(cwd=RAIZ))
    ok(rc == 0 and out == "", f"rc={rc} out={out!r}")


@caso("cwd igual à raiz com barra final e symlink: sem saída")
def _(tmp):
    real = os.path.join(tmp, "real")
    os.mkdir(real)
    link = os.path.join(tmp, "link")
    os.symlink(real, link)
    rc, out = roda(HOOK, payload(cwd=real + "/"), raiz=link)
    ok(rc == 0 and out == "", f"rc={rc} out={out!r}")


@caso("cwd diferente: comando reescrito com prefixo e systemMessage")
def _(tmp):
    rc, out = roda(HOOK, payload(comando="ls -la"))
    ok(rc == 0, f"rc={rc}")
    saida = saida_json(out)
    ok(saida["hookEventName"] == "PreToolUse", saida)
    ok(saida["updatedInput"]["command"] == f'cd "{RAIZ}" && ls -la', saida)
    ok(saida["updatedInput"]["description"] == "d", "campos do tool_input devem ser preservados")
    ok("permissionDecision" not in saida, "nunca devolve permissionDecision")
    msg = json.loads(out)["systemMessage"]
    ok(msg.startswith("[pasta base]") and FORA in msg and RAIZ in msg, msg)


@caso("raiz com caractere especial é escapada entre aspas")
def _(tmp):
    rc, out = roda(HOOK, payload(), raiz='/p/$x "y"')
    ok(saida_json(out)["updatedInput"]["command"] == 'cd "/p/\\$x \\"y\\"" && ls -la', out)


@caso("em subagente (agent_id): sem saída")
def _(tmp):
    rc, out = roda(HOOK, payload(agent_id="abc"))
    ok(rc == 0 and out == "", f"rc={rc} out={out!r}")


@caso("em subagente (agent_id com agent_type): sem saída")
def _(tmp):
    rc, out = roda(HOOK, payload(agent_id="abc", agent_type="dev"))
    ok(rc == 0 and out == "", f"rc={rc} out={out!r}")


@caso("raiz com `claude --agent X` (agent_type sem agent_id): tratada como raiz, recebe o cd")
def _(tmp):
    rc, out = roda(HOOK, payload(agent_type="dev"))
    ok(rc == 0, f"rc={rc}")
    ok(saida_json(out)["updatedInput"]["command"] == f'cd "{RAIZ}" && ls -la', out)


@caso("tool diferente de Bash: sem saída")
def _(tmp):
    rc, out = roda(HOOK, payload(tool_name="Read"))
    ok(rc == 0 and out == "", f"rc={rc} out={out!r}")


@caso("CLAUDE_PROJECT_DIR ausente: sem saída")
def _(tmp):
    rc, out = roda(HOOK, payload(), raiz=None)
    ok(rc == 0 and out == "", f"rc={rc} out={out!r}")


@caso("JSON inválido: sai 0 sem saída")
def _(tmp):
    rc, out = roda(HOOK, "{isso não é json")
    ok(rc == 0 and out == "", f"rc={rc} out={out!r}")


@caso("sem cwd ou sem comando no payload: sem saída")
def _(tmp):
    sem_cwd = payload()
    del sem_cwd["cwd"]
    rc, out = roda(HOOK, sem_cwd)
    ok(rc == 0 and out == "", f"sem cwd: rc={rc} out={out!r}")
    rc, out = roda(HOOK, payload(comando=""))
    ok(rc == 0 and out == "", f"sem comando: rc={rc} out={out!r}")


@caso("composição com rtk, cwd fora da raiz: um escritor só, prefixo cd + rtk")
def _(tmp):
    rtk = rtk_falso(tmp)
    rc, out = roda(HOOK, payload(comando="git status"), rtk_bin=rtk)
    saida = saida_json(out)
    ok(saida["updatedInput"]["command"] == f'cd "{RAIZ}" && rtk git status', saida)
    ok("permissionDecision" not in saida, "permissionDecision do rtk deve ser descartado")
    # o rtk-root.sh, rodando sozinho com a cwd fora da raiz, fica calado (não disputa)
    rc, out = roda(RTK_ROOT, payload(comando="git status"), rtk_bin=rtk)
    ok(rc == 0 and out == "", f"rtk-root deveria ceder: rc={rc} out={out!r}")


@caso("composição com rtk, comando fora da allowlist do rtk: só o prefixo cd")
def _(tmp):
    rtk = rtk_falso(tmp)
    rc, out = roda(HOOK, payload(comando="cat arquivo"), rtk_bin=rtk)
    ok(saida_json(out)["updatedInput"]["command"] == f'cd "{RAIZ}" && cat arquivo', out)


@caso("cwd na raiz: rtk-root.sh continua agindo sozinho")
def _(tmp):
    rtk = rtk_falso(tmp)
    rc, out = roda(RTK_ROOT, payload(cwd=RAIZ, comando="git status"), rtk_bin=rtk)
    ok(saida_json(out)["updatedInput"]["command"] == "rtk git status", out)


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "-C", cwd, "-c", "user.email=t@t.t", "-c", "user.name=t", *args],
                   check=True, capture_output=True, env=env)


def repo_com_worktrees(tmp):
    """Repo real em tmp/raiz com uma worktree em <raiz>/.claude/worktrees/w1 e outra em tmp/externa."""
    raiz = os.path.join(tmp, "raiz")
    os.makedirs(raiz)
    git(raiz, "init", "-q", "-b", "main")
    git(raiz, "commit", "-q", "--allow-empty", "-m", "i")
    interna = os.path.join(raiz, ".claude", "worktrees", "w1")
    externa = os.path.join(tmp, "externa")
    git(raiz, "worktree", "add", "-q", interna, "-b", "w1")
    git(raiz, "worktree", "add", "-q", externa, "-b", "w2")
    return raiz, interna, externa


@caso("worktree de sessão (<raiz>/.claude/worktrees/w1): sem reescrita (VP02/VP07)")
def _(tmp):
    raiz, interna, _ = repo_com_worktrees(tmp)
    rc, out = roda(HOOK, payload(cwd=interna, comando="git commit -m x"), raiz=raiz)
    ok(rc == 0 and out == "", f"rc={rc} out={out!r}")


@caso("worktree ligada fora da raiz (git worktree add ../externa): sem reescrita (VP03)")
def _(tmp):
    raiz, _, externa = repo_com_worktrees(tmp)
    rc, out = roda(HOOK, payload(cwd=externa, comando="git status"), raiz=raiz)
    ok(rc == 0 and out == "", f"rc={rc} out={out!r}")


@caso("subpasta de worktree: volta para a raiz DA WORKTREE, não para a raiz principal")
def _(tmp):
    raiz, interna, externa = repo_com_worktrees(tmp)
    for wt in (interna, externa):
        sub = os.path.join(wt, "src")
        os.makedirs(sub)
        rc, out = roda(HOOK, payload(cwd=sub), raiz=raiz)
        ok(saida_json(out)["updatedInput"]["command"] == f'cd "{wt}" && ls -la', out)


@caso("pasta fora de tudo e repo estranho: continuam voltando para a raiz principal")
def _(tmp):
    raiz, _, _ = repo_com_worktrees(tmp)
    outro = os.path.join(tmp, "outro-repo")
    os.makedirs(outro)
    git(outro, "init", "-q", "-b", "main")
    for cwd in (tmp, outro):
        rc, out = roda(HOOK, payload(cwd=cwd), raiz=raiz)
        ok(saida_json(out)["updatedInput"]["command"] == f'cd "{raiz}" && ls -la', out)


@caso("worktree reconhecida só pelo arquivo .git (sem rodar git): ainda é base")
def _(tmp):
    raiz = os.path.join(tmp, "raiz")
    wt = os.path.join(raiz, ".claude", "worktrees", "w9")
    sub = os.path.join(wt, "sub")
    os.makedirs(sub)
    os.makedirs(os.path.join(raiz, ".git", "worktrees", "w9"))
    with open(os.path.join(wt, ".git"), "w") as f:
        f.write(f"gitdir: {os.path.join(raiz, '.git', 'worktrees', 'w9')}\n")
    rc, out = roda(HOOK, payload(cwd=sub), raiz=raiz)
    ok(saida_json(out)["updatedInput"]["command"] == f'cd "{wt}" && ls -la', out)
    rc, out = roda(HOOK, payload(cwd=wt), raiz=raiz)
    ok(out == "", out)


@caso("rtk-root.sh age em worktree (o volta-pasta-base calou, então não há disputa)")
def _(tmp):
    raiz, interna, _ = repo_com_worktrees(tmp)
    rtk = rtk_falso(tmp)
    rc, out = roda(RTK_ROOT, payload(cwd=interna, comando="git status"), raiz=raiz, rtk_bin=rtk)
    ok(saida_json(out)["updatedInput"]["command"] == "rtk git status", out)
    rc, out = roda(HOOK, payload(cwd=interna, comando="git status"), raiz=raiz, rtk_bin=rtk)
    ok(out == "", f"volta-pasta-base deveria calar na worktree: {out!r}")


@caso("worktree removida (pasta não existe: prunada ou só apagada): volta para a raiz (N08/N10)")
def _(tmp):
    raiz, interna, externa = repo_com_worktrees(tmp)
    sumida = os.path.join(raiz, ".claude", "worktrees", "sumida")
    git(raiz, "worktree", "add", "-q", sumida, "-b", "w3")
    shutil.rmtree(sumida)  # N10: apagada mas ainda registrada
    for cwd in (sumida, os.path.join(sumida, "sub")):
        rc, out = roda(HOOK, payload(cwd=cwd), raiz=raiz)
        ok(saida_json(out)["updatedInput"]["command"] == f'cd "{raiz}" && ls -la', (cwd, out))
    git(raiz, "worktree", "prune")  # N08: prunada
    rc, out = roda(HOOK, payload(cwd=sumida), raiz=raiz)
    ok(saida_json(out)["updatedInput"]["command"] == f'cd "{raiz}" && ls -la', out)


@caso("sob .claude/worktrees mas NÃO é worktree do repo da raiz (pasta plana, de outro repo): volta para a raiz (N02/N03)")
def _(tmp):
    raiz, _, _ = repo_com_worktrees(tmp)
    plana = os.path.join(raiz, ".claude", "worktrees", "plana")
    os.makedirs(plana)
    outro = os.path.join(tmp, "outro")
    os.makedirs(outro)
    git(outro, "init", "-q", "-b", "main")
    git(outro, "commit", "-q", "--allow-empty", "-m", "i")
    de_outro = os.path.join(raiz, ".claude", "worktrees", "do-outro")
    git(outro, "worktree", "add", "-q", de_outro, "-b", "ow")
    for cwd in (plana, de_outro):
        rc, out = roda(HOOK, payload(cwd=cwd), raiz=raiz)
        ok(saida_json(out)["updatedInput"]["command"] == f'cd "{raiz}" && ls -la', (cwd, out))


@caso("cwd == raiz não chama git (N82): com um git falso que registra chamadas, nenhuma")
def _(tmp):
    raiz, _, externa = repo_com_worktrees(tmp)
    log = os.path.join(tmp, "git.log")
    falso = os.path.join(tmp, "bin")
    os.mkdir(falso)
    with open(os.path.join(falso, "git"), "w") as f:
        f.write(f'#!/bin/sh\necho "$@" >> {log}\nexec /usr/bin/git "$@"\n')
    os.chmod(os.path.join(falso, "git"), 0o755)
    env_antigo = os.environ["PATH"]
    os.environ["PATH"] = falso + os.pathsep + env_antigo
    try:
        rc, out = roda(HOOK, payload(cwd=raiz), raiz=raiz)
        ok(out == "" and not os.path.exists(log), f"chamou git com cwd == raiz: {out!r}")
        roda(HOOK, payload(cwd=externa), raiz=raiz)
        ok(os.path.exists(log), "a worktree externa ainda precisa do git (controle do teste)")
    finally:
        os.environ["PATH"] = env_antigo


def _executa_na_pasta(comando, cwd):
    return subprocess.run(["bash", "-c", comando + "\npwd"], cwd=cwd, capture_output=True, text=True,
                          timeout=30).stdout.strip().splitlines()[-1]


@caso("comando em segundo plano (`sleep 1 &`): o cd roda no shell, que termina na raiz (VP09)")
def _(tmp):
    raiz = os.path.join(tmp, "raiz")
    os.makedirs(raiz)
    for comando in ("sleep 0.1 &", "sleep 0.1 & echo ok", "true && sleep 0.1 &  # nota"):
        rc, out = roda(HOOK, payload(comando=comando), raiz=raiz)
        novo = saida_json(out)["updatedInput"]["command"]
        ok(novo.startswith(f'cd "{raiz}" && {{ ') and novo.endswith("\n}"), novo)
        ok(_executa_na_pasta(novo, tmp) == os.path.realpath(raiz), f"não terminou na raiz: {novo!r}")


@caso("`&` que não é segundo plano (2>&1, &&, aspas) não agrupa o comando")
def _(tmp):
    for comando in ("ls 2>&1", "ls && ls", 'echo "a & b"', "ls &> /dev/null"):
        rc, out = roda(HOOK, payload(comando=comando))
        ok(saida_json(out)["updatedInput"]["command"] == f'cd "{RAIZ}" && {comando}', (comando, out))


def main():
    falhas = 0
    for nome, fn in CASOS:
        tmp = tempfile.mkdtemp(prefix="volta-pasta-base-", dir=os.environ.get("FORGE_TEST_TMPDIR"))
        try:
            fn(tmp)
            print(f"ok   - {nome}")
        except Exception as e:
            falhas += 1
            print(f"FAIL - {nome}: {e}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(CASOS) - falhas}/{len(CASOS)} casos passaram")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
