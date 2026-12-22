#!/usr/bin/env python3
"""Testes da delegação ao rtk (`lib/rtk-bash-delegate.sh`, usada por rtk-root.sh e por
subagent-turn-budget.sh) — só stdlib.

    python3 plugins/forge/hooks/tests/test_rtk_delegate.py

Foco: o rtk reescreve TODOS os segmentos de um comando composto, então a delegação só vale para
comando simples. Senão `git status && git push` vira `rtk git status && rtk git push` e o push
escapa da regra `ask Bash(git push:*)` (RK11/RK16 do ataque T2). O binário é o `fake-rtk.sh` (que
sempre responde `rtk git status`: qualquer saída = "delegou"). Se houver um rtk real instalado,
um caso extra confere o texto que ele de fato produz.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

AQUI = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.dirname(AQUI)
LIB = os.path.join(HOOKS, "lib", "rtk-bash-delegate.sh")
RTK_ROOT = os.path.join(HOOKS, "rtk-root.sh")
FAKE_RTK = os.path.join(AQUI, "fixtures", "fake-rtk.sh")
RTK_REAL = shutil.which("rtk") or os.path.expanduser("~/.local/bin/rtk")

CASOS = []

DELEGA = [
    "git status", "git diff --stat", "git show HEAD", "git branch", "git branch -a -v", "git branch --merged main",
    "git branch --sort=-committerdate", "ls -la", "tree src",
    "find . -name '*.py'", "pytest -q tests", "npx vitest run", "uv run ruff check .",
]
NAO_DELEGA = [
    "git status && git push origin main",           # RK11
    "git branch -D x && git status",                # RK16
    "git diff; git push --force",
    "ls; rm -rf x",
    "git status | git push",
    "git status || git push",
    "git status & git push",
    "ls $(git push origin main)",
    "ls `git push origin main`",
    "git status\ngit push origin main",
    "ls > saida.txt",
    "find . -delete",
    "find . -name x -exec rm {} +",
    "git branch -D x", "git branch -d x", "git branch -m velho novo", "git branch -M novo",
    "git branch --delete x", "git branch --move a b", "git branch -vD x",
    "cat arquivo",                                   # fora da allowlist, sempre
]


def caso(nome):
    def deco(fn):
        CASOS.append((nome, fn))
        return fn
    return deco


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def payload(comando, cwd="/proj/base", **extra):
    d = {"tool_name": "Bash", "cwd": cwd, "tool_input": {"command": comando}}
    d.update(extra)
    return d


def delega(comando, rtk_bin=FAKE_RTK):
    """Saída da lib (vazia = não delegou ao rtk)."""
    env = dict(os.environ, FORGE_PAYLOAD=json.dumps(payload(comando)), FORGE_RTK=rtk_bin)
    script = f'source "{LIB}"; rtk_delegate_if_allowed "$FORGE_PAYLOAD" "$FORGE_RTK"'
    return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True,
                          timeout=30).stdout


def novo_comando(saida):
    return json.loads(saida)["hookSpecificOutput"]["updatedInput"]["command"]


@caso("comando simples da allowlist continua delegado ao rtk")
def _(tmp):
    for c in DELEGA:
        ok(delega(c) != "", f"deveria delegar: {c!r}")


@caso("comando composto, substituição, redirecionamento, find perigoso ou fora da allowlist: não delega")
def _(tmp):
    for c in NAO_DELEGA:
        saida = delega(c)
        ok(saida == "", f"não deveria delegar: {c!r} -> {saida!r}")


@caso("rtk-root.sh (cwd na raiz) segue a mesma regra: push encadeado fica intacto")
def _(tmp):
    env = dict(os.environ, CLAUDE_PROJECT_DIR="/proj/base", FORGE_RTK_BIN=FAKE_RTK)
    env.pop("FORGE_VOLTA_COMPOSE", None)

    def roda(c):
        return subprocess.run(["bash", RTK_ROOT], input=json.dumps(payload(c)), env=env,
                              capture_output=True, text=True, timeout=30).stdout
    ok(roda("git status") != "", "git status simples deve ser delegado")
    ok(roda("git status && git push origin main") == "", "composto não pode ser delegado")


def _rtk_real_disponivel():
    return os.access(RTK_REAL, os.X_OK)


@caso("rtk REAL (se instalado): composto nunca vira `rtk git push`/`rtk git branch -D`")
def _(tmp):
    if not _rtk_real_disponivel():
        print("     (rtk real ausente: caso pulado)")
        return
    for c in ("git status && git push origin main", "git branch -D x && git status",
              "git diff; git push --force", "ls $(git push origin main)"):
        ok(delega(c, RTK_REAL) == "", f"rtk real não deveria ser chamado para {c!r}")
    ok(novo_comando(delega("git status", RTK_REAL)) == "rtk git status", "simples ainda reescreve")


def main():
    falhas = 0
    for nome, fn in CASOS:
        tmp = tempfile.mkdtemp(prefix="rtk-delegate-", dir=os.environ.get("FORGE_TEST_TMPDIR"))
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
