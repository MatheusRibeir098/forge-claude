#!/usr/bin/env python3
"""Testes do deny-orchestrator-code-edits.sh — o hook que impõe o Invariante 1
(o orquestrador não escreve código de produto).

POR QUE ESTA SUÍTE EXISTE: este é o hook mais importante do plugin. Se ele barrasse o
`.claude/settings.json` que o próprio `/forge:setup` precisa criar, o agente poderia contornar
escrevendo por `Bash` — furando o invariante por um caminho que o hook não vê. A suíte fixa
essas bordas (o que o setup pode criar, o que continua barrado) para que uma regressão apareça
antes do usuário.
"""
import json, os, shutil, subprocess, sys, tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                    "deny-orchestrator-code-edits.sh")
casos, falhas = [], []


def caso(nome):
    def deco(fn):
        casos.append((nome, fn))
        return fn
    return deco


def roda(cwd, file_path, agent_type=None, tool="Write", env=None, raiz_agent_type=None,
         campo_caminho="file_path"):
    """`agent_type` simula subagente (agent_type + agent_id); `raiz_agent_type` simula a raiz de
    `claude --agent X` (agent_type SEM agent_id)."""
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": cwd,
               "tool_input": {campo_caminho: os.path.join(cwd, file_path)}}
    if agent_type:
        payload["agent_type"] = agent_type
        payload["agent_id"] = f"agent-{agent_type}"
    if raiz_agent_type:
        payload["agent_type"] = raiz_agent_type
    r = subprocess.run(["bash", HOOK], input=json.dumps(payload), capture_output=True,
                       text=True, env={**os.environ, **(env or {})})
    return '"deny"' in r.stdout


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def fabrica():
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "projects"))
    os.makedirs(os.path.join(d, "templates"))
    open(os.path.join(d, "templates", "prompt.template.md"), "w").close()
    return d


def repo():
    return tempfile.mkdtemp()


@caso("(a) fábrica: código de produto é negado")
def _a():
    d = fabrica()
    try:
        ok(roda(d, "projects/x/src/app.tsx"), "deveria negar .tsx")
        ok(roda(d, "src/app.py"), "deveria negar .py")
    finally:
        shutil.rmtree(d)


@caso("(b) fábrica: arquivos de controle são liberados")
def _b():
    d = fabrica()
    try:
        for f in ("projects/x/.forge/tasks.md", "projects/x/prompt.md", "CLAUDE.md",
                  "templates/.npmrc"):
            ok(not roda(d, f), f"deveria liberar {f}")
    finally:
        shutil.rmtree(d)


@caso("(c) o /forge:setup consegue criar o que precisa, na raiz")
def _c():
    for mk in (fabrica, repo):
        d = mk()
        try:
            for f in (".claude/settings.json", ".claude/settings.local.json", ".gitignore"):
                ok(not roda(d, f), f"o setup precisa escrever {f} em {mk.__name__}")
        finally:
            shutil.rmtree(d)
    d = fabrica()
    try:
        ok(not roda(d, "projects/.gitkeep"), "o setup precisa criar projects/.gitkeep")
    finally:
        shutil.rmtree(d)


@caso("(d) a exceção do setup não vaza para fora da raiz")
def _d():
    d = fabrica()
    try:
        ok(roda(d, "projects/x/.claude/settings.json"),
           "config de projeto filho não pode ser escrita pelo orquestrador")
        ok(roda(d, "sub/.gitignore"), ".gitignore fora da raiz não é exceção")
    finally:
        shutil.rmtree(d)


@caso("(d2) fábrica nova criada em subcaminho do repo atual: setup consegue escrever")
def _d2():
    d = repo()
    try:
        for f in ("forge/.gitignore", "forge/.claude/settings.json",
                  "forge/.claude/settings.local.json", "forge/projects/.gitkeep",
                  "forge/templates/.npmrc"):
            ok(not roda(d, f), f"o setup precisa criar {f} numa fábrica nova em subcaminho")
    finally:
        shutil.rmtree(d)


@caso("(e) repo atual: .forge/ e markdown liberados, código negado")
def _e():
    d = repo()
    try:
        ok(not roda(d, ".forge/tasks.md"), "deveria liberar .forge/")
        ok(not roda(d, "README.md"), "deveria liberar markdown")
        ok(roda(d, "src/index.ts"), "deveria negar código")
    finally:
        shutil.rmtree(d)


@caso("(f) subagente escreve o que quiser")
def _f():
    for mk in (fabrica, repo):
        d = mk()
        try:
            ok(not roda(d, "src/app.py", agent_type="dev"), "dev pode escrever código")
            ok(not roda(d, "e2e/spec.ts", agent_type="tester"), "tester pode escrever spec")
        finally:
            shutil.rmtree(d)


@caso("(f2) raiz com agent_type e SEM agent_id (claude --agent) continua barrada")
def _f2():
    for mk in (fabrica, repo):
        d = mk()
        try:
            ok(roda(d, "src/app.py", raiz_agent_type="forge"), "raiz --agent deve ser negada")
            ok(not roda(d, "README.md", raiz_agent_type="forge"), "raiz --agent: .md liberado")
            ok(not roda(d, "src/app.py", agent_type="dev"), "subagente com agent_id segue livre")
        finally:
            shutil.rmtree(d)


@caso("(f3) NotebookEdit lê notebook_path: negado em código, liberado em .md e no subagente")
def _f3():
    d = repo()
    try:
        nb = dict(tool="NotebookEdit", campo_caminho="notebook_path")
        ok(roda(d, "analise.ipynb", **nb), "notebook (.ipynb) da raiz deve ser negado")
        ok(roda(d, "src/app.py", **nb), "mesma decisão do Write")
        ok(not roda(d, ".forge/notas.md", **nb), "caminho liberado passa")
        ok(not roda(d, "analise.ipynb", agent_type="dev", **nb), "subagente escreve notebook")
    finally:
        shutil.rmtree(d)


@caso("(h) fora da raiz é livre (scratchpad, /tmp), nos dois modos")
def _h():
    for mk in (fabrica, repo):
        d = mk()
        try:
            for f in ("/tmp/claude-1000/x/scratchpad/c.py", "/tmp/solto.ts"):
                ok(not roda(d, f), f"deveria liberar {f} em {mk.__name__}")
        finally:
            shutil.rmtree(d)


@caso("(i) `..` que volta para dentro da raiz continua barrado")
def _i():
    for mk in (fabrica, repo):
        d = mk()
        try:
            volta = os.path.join("/tmp", "..", d.lstrip("/"), "src", "a.ts")
            ok(roda(d, volta), f"deveria negar {volta} em {mk.__name__}")
        finally:
            shutil.rmtree(d)


@caso("(j) artefatos .log/.patch/.diff/.out/.txt liberados; requirements*.txt barrado")
def _j():
    for mk in (fabrica, repo):
        d = mk()
        try:
            for f in ("build.log", "src/d.patch", "x.diff", "out.txt", "a/b/saida.out"):
                ok(not roda(d, f), f"deveria liberar {f} em {mk.__name__}")
            for f in ("requirements.txt", "requirements-dev.txt", "src/a.ts"):
                ok(roda(d, f), f"deveria negar {f} em {mk.__name__}")
        finally:
            shutil.rmtree(d)


@caso("(k) fábrica: projects/x/src/a.ts barrado, projects/x/.forge/estado.json liberado")
def _k():
    d = fabrica()
    try:
        ok(roda(d, "projects/x/src/a.ts"), "deveria negar código de projeto")
        ok(not roda(d, "projects/x/.forge/estado.json"), "deveria liberar .forge/")
    finally:
        shutil.rmtree(d)


# --- modo "projeto da fábrica": sessão aberta em <fábrica>/projects/<nome> -------------------
# A fábrica e o HOME falso ficam em /var/tmp (fora de /tmp) para que a exceção de /tmp não
# esconda a negação; um caso à parte cobre a fábrica dentro de /tmp.
BASE_FORA_DO_TMP = "/var/tmp" if os.path.isdir("/var/tmp") else None


def mundo(fn, base=BASE_FORA_DO_TMP):
    """Fábrica com projects/x e projects/y, HOME falso com ~/.claude e ~/.claude-empresa."""
    d = tempfile.mkdtemp(dir=base)
    home = tempfile.mkdtemp(dir=BASE_FORA_DO_TMP)
    try:
        os.makedirs(os.path.join(d, "projects"))
        os.makedirs(os.path.join(d, "templates"))
        open(os.path.join(d, "templates", "prompt.template.md"), "w").close()
        for projeto in ("x", "y"):
            os.makedirs(os.path.join(d, "projects", projeto, "sub"))
        for pasta in (".claude/projects/-x/memory", ".claude-empresa/plans", ".cache/algo"):
            os.makedirs(os.path.join(home, pasta))
        fn(d, home, {"HOME": home})
    finally:
        shutil.rmtree(d)
        shutil.rmtree(home)


@caso("(p1) projeto da fábrica, orquestrador: código negado, controle liberado")
def _p1():
    def corpo(d, home, env):
        x = os.path.join(d, "projects", "x")
        ok(roda(x, "src/a.ts", env=env), "deveria negar código em projects/x")
        for f in (".forge/progress.md", "README.md", "prompt.md", "build.log", ".gitignore",
                  ".claude/settings.json"):
            ok(not roda(x, f, env=env), f"deveria liberar {f} em projects/x")
        ok(roda(x, "requirements.txt", env=env), "requirements.txt é código")
        ok(roda(x, "sub/.gitignore", env=env), "config do setup só na raiz do projeto")
    mundo(corpo)


@caso("(p2) projeto da fábrica, orquestrador: fora do projeto, código negado e o que não é código liberado")
def _p2():
    def corpo(d, home, env):
        x = os.path.join(d, "projects", "x")
        for f in ("../y/src/a.ts", "../y/requirements.txt", "../y/.forgery/a.ts",
                  "../../plugins/a.py", "../../templates/x.py"):
            ok(roda(x, f, env=env), f"deveria negar código {f} (fora de projects/x)")
        ok(roda(x, os.path.join(home, ".cache", "algo", "a.ts"), env=env),
           "código no HOME fora de ~/.claude* é negado")
        for f in ("../y/README.md", "../y/notas.markdown", "../y/prompt.md",
                  "../y/.forge/progress.md", "../y/.forge/estado.json", "../y/saida.txt",
                  "../y/build.log", "../../CLAUDE.md", "../../templates/x.md"):
            ok(not roda(x, f, env=env), f"deveria liberar {f} (não é código)")
        ok(not roda(x, os.path.join(home, ".cache", "algo", "a.md"), env=env),
           "markdown no HOME é liberado")
    mundo(corpo)


@caso("(p3) projeto da fábrica: /tmp, $TMPDIR e ~/.claude* liberados fora do projeto")
def _p3():
    def corpo(d, home, env):
        x = os.path.join(d, "projects", "x")
        tmpdir = tempfile.mkdtemp(dir=BASE_FORA_DO_TMP)
        try:
            for ag in (None, "dev"):
                for f in ("/tmp/forge-teste-livre/a.ts", os.path.join(
                        home, ".claude/projects/-x/memory/a.md"),
                        os.path.join(home, ".claude-empresa/plans/p.md")):
                    ok(not roda(x, f, agent_type=ag, env=env), f"deveria liberar {f} ({ag})")
                sem_tmpdir = roda(x, os.path.join(tmpdir, "a.ts"), agent_type=ag, env=env)
                ok(sem_tmpdir == (ag is None), f"sem TMPDIR, {tmpdir}: só o orquestrador nega ({ag})")
                ok(not roda(x, os.path.join(tmpdir, "a.ts"), agent_type=ag,
                            env={**env, "TMPDIR": tmpdir}), f"com TMPDIR, {tmpdir} é livre ({ag})")
        finally:
            shutil.rmtree(tmpdir)
    mundo(corpo)


@caso("(p4) projeto da fábrica, subagente: livre em qualquer lugar")
def _p4():
    def corpo(d, home, env):
        x = os.path.join(d, "projects", "x")
        for ag in ("dev", "tester"):
            for f in ("src/a.ts", "../y/src/a.ts", "../y/README.md", "../../CLAUDE.md",
                      "../../plugins/a.py", "../../projects/novo/package.json"):
                ok(not roda(x, f, agent_type=ag, env=env), f"{ag} escreve {f}")
    mundo(corpo)


@caso("(p5) sessão numa subpasta do projeto: a raiz do projeto é P")
def _p5():
    def corpo(d, home, env):
        sub = os.path.join(d, "projects", "x", "sub")
        ok(roda(sub, "../src/a.ts", env=env), "orquestrador: código no projeto segue negado")
        ok(not roda(sub, "../.forge/progress.md", env=env), ".forge na raiz de x é liberado")
        ok(not roda(sub, "notas.md", env=env), "markdown na subpasta é liberado")
        ok(roda(sub, "../../y/a.ts", env=env), "código em y (fora de x) é negado")
        ok(not roda(sub, "../../y/README.md", env=env), "markdown em y é liberado")
        ok(not roda(sub, "../src/a.ts", agent_type="dev", env=env), "dev escreve em x")
        ok(not roda(sub, "../../y/a.ts", agent_type="dev", env=env), "dev escreve em y")
    mundo(corpo)


@caso("(p6) `..` e symlink que saem do projeto seguem a regra de fora do projeto")
def _p6():
    def corpo(d, home, env):
        x = os.path.join(d, "projects", "x")
        y = os.path.join(d, "projects", "y")
        os.symlink(y, os.path.join(x, "atalho"))
        os.symlink("/tmp", os.path.join(x, "para-tmp"))
        for ag in (None, "dev"):
            nega_codigo = ag is None
            ok(roda(x, os.path.join(x, "src", "..", "..", "y", "a.ts"), agent_type=ag,
                    env=env) == nega_codigo, f"`..` que sai de x, código ({ag})")
            ok(not roda(x, os.path.join(x, "src", "..", "..", "y", "README.md"), agent_type=ag,
                        env=env), f"`..` que sai de x, markdown ({ag})")
            ok(roda(x, "atalho/a.ts", agent_type=ag, env=env) == nega_codigo,
               f"symlink para y, código ({ag})")
            ok(not roda(x, "atalho/README.md", agent_type=ag, env=env),
               f"symlink para y, markdown ({ag})")
            ok(not roda(x, "para-tmp/a.ts", agent_type=ag, env=env),
               f"symlink para /tmp cai na exceção do /tmp ({ag})")
    mundo(corpo)


@caso("(p7) fábrica dentro de /tmp: a exceção de /tmp não vaza para a fábrica")
def _p7():
    def corpo(d, home, env):
        x = os.path.join(d, "projects", "x")
        ok(roda(x, "../y/src/a.ts", env=env), "código em y (na fábrica) segue negado")
        ok(roda(x, "../../plugins/a.py", env=env), "código na fábrica não é /tmp livre")
        ok(not roda(x, "../../plugins/a.py", agent_type="dev", env=env), "dev escreve na fábrica")
        ok(not roda(x, "/tmp/forge-teste-livre/a.ts", env=env), "o resto de /tmp segue livre")
    mundo(corpo, base=None)


@caso("(p8) código fora do projeto: mensagem manda delegar ao dev, sem texto de contenção")
def _p8():
    def corpo(d, home, env):
        x = os.path.join(d, "projects", "x")
        payload = {"tool_name": "Write", "cwd": x, "tool_input": {}}
        for alvo in (os.path.join(d, "projects", "y", "src", "a.ts"),
                     os.path.join(x, "src", "a.ts")):
            payload["tool_input"]["file_path"] = alvo
            r = subprocess.run(["bash", HOOK], input=json.dumps(payload), capture_output=True,
                               text=True, env={**os.environ, **env})
            razao = json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
            ok("subagente dev" in razao and "projeto da fábrica" in razao, razao)
            ok("fora da pasta do projeto" not in razao and "raiz da fábrica" not in razao, razao)
    mundo(corpo)


@caso("(p9) regressão: fábrica e repo atual seguem iguais (subagente livre, fora da raiz livre)")
def _p9():
    for mk in (fabrica, repo):
        d = mk()
        try:
            ok(not roda(d, "../outro/src/a.ts"), f"fora da raiz é livre em {mk.__name__}")
            ok(not roda(d, "src/a.ts", agent_type="dev"), f"dev livre em {mk.__name__}")
            ok(roda(d, "src/a.ts"), f"código negado em {mk.__name__}")
        finally:
            shutil.rmtree(d)
    d = fabrica()  # sessão em projects/y de uma fábrica SEM templates/prompt.template.md
    try:
        os.remove(os.path.join(d, "templates", "prompt.template.md"))
        y = os.path.join(d, "projects", "y")
        os.makedirs(y)
        ok(not roda(y, "../z/src/a.ts"), "projects/ sem ser fábrica = repo atual (fora livre)")
    finally:
        shutil.rmtree(d)


@caso("(g) payload ilegível não bloqueia nada")
def _g():
    r = subprocess.run(["bash", HOOK], input="isto não é json",
                       capture_output=True, text=True)
    ok(r.returncode == 0 and '"deny"' not in r.stdout, "payload ruim deveria passar calado")


@caso("D24a FP-1: Write de 140 KB e 1 MB, do dev e do orquestrador, sem crash e com a decisão certa")
def _payload_grande():
    d = tempfile.mkdtemp(dir=BASE_FORA_DO_TMP)
    try:
        subprocess.run(["git", "init", "-q", d], check=True)
        env = {**os.environ, "CLAUDE_PROJECT_DIR": d}
        for tamanho in (140 * 1024, 1024 * 1024):
            for alvo, agente, nega in (("src/a.ts", None, True), ("NOTAS.md", None, False),
                                       ("src/a.ts", "dev", False)):
                p = {"hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": d,
                     "tool_input": {"file_path": os.path.join(d, alvo), "content": "x" * tamanho}}
                if agente:
                    p.update(agent_id="agent-dev", agent_type=agente)
                r = subprocess.run(["bash", HOOK], input=json.dumps(p), capture_output=True,
                                   text=True, env=env)
                ok(r.returncode == 0 and not r.stderr, f"{tamanho} {alvo}: rc={r.returncode} {r.stderr[:120]}")
                ok(('"deny"' in r.stdout) == nega, f"{tamanho} {alvo} {agente}: {r.stdout[:80]}")
                for outro in ("subagent-turn-budget.sh", "rtk-root.sh"):
                    r = subprocess.run(["bash", os.path.join(os.path.dirname(HOOK), outro)],
                                       input=json.dumps(p), capture_output=True, text=True,
                                       env={**env, "FORGE_STATE_DIR": os.path.join(d, ".estado")})
                    ok(r.returncode == 0 and not r.stderr, f"{outro} {tamanho}: {r.returncode} {r.stderr[:120]}")
    finally:
        shutil.rmtree(d, ignore_errors=True)


@caso("(w) tool_input esquisito (W-esquisito-1102/1103): deny com motivo, sem traceback; subagente livre")
def _w():
    cwd = repo()
    formas = ({"file_path": 42}, {"file_path": ["src/a.ts"]}, {"file_path": None, "notebook_path": 7},
              "texto", ["x"], 42)
    for forma in formas:
        for agente in (None, "dev"):
            payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": cwd,
                       "tool_input": forma}
            if agente:
                payload.update(agent_type=agente, agent_id=f"agent-{agente}")
            r = subprocess.run(["bash", HOOK], input=json.dumps(payload), capture_output=True,
                               text=True)
            ok(r.returncode == 0 and "Traceback" not in r.stderr,
               f"{forma!r}/{agente}: rc={r.returncode} stderr={r.stderr[:200]}")
            if agente is None and isinstance(forma, dict) and isinstance(forma.get("file_path"), (int, list)):
                ok('"deny"' in r.stdout and "guarda falhou" not in r.stdout,
                   f"{forma!r}: devia negar com motivo próprio: {r.stdout[:200]}")
            if agente:
                ok(r.stdout.strip() == "", f"{forma!r}/dev: subagente devia ficar livre: {r.stdout}")


@caso("F-EST-1: Write/Edit/MultiEdit/NotebookEdit na pasta de estado são negados para todos")
def _estado_para_todos():
    d = repo()
    try:
        estado = os.path.join(d, "estado-forge")
        os.makedirs(estado)
        env = {"FORGE_STATE_DIR": estado}
        for papel in (None, "dev", "tester", "outro"):
            for ferramenta, campo in (("Write", "file_path"), ("Edit", "file_path"),
                                      ("MultiEdit", "file_path"), ("NotebookEdit", "notebook_path")):
                ok(roda(d, os.path.join(estado, "pendente"), agent_type=papel, tool=ferramenta,
                        env=env, campo_caminho=campo), f"{papel}/{ferramenta} deveria ser negado")
            ok(roda(d, os.path.join(estado, "x", "..", "pendente"), agent_type=papel, env=env),
               f"{papel}: `..` não escapa")
            ok(roda(d, "/proc/self/root" + os.path.join(estado, "pendente"), agent_type=papel,
                    env=env), f"{papel}: /proc/self/root não escapa")
        # controles: dev escreve código e orquestrador escreve markdown e /tmp, como antes
        ok(not roda(d, "src/a.ts", agent_type="dev", env=env), "dev escreve código")
        ok(not roda(d, "src/a.ts", agent_type="tester", env=env), "tester escreve")
        ok(not roda(d, "notas.md", env=env), "orquestrador escreve markdown")
        ok(not roda(d, os.path.join(tempfile.gettempdir(), "notas-f-est.md"), env=env), "/tmp livre")
        ok(roda(d, "src/a.ts", env=env), "orquestrador segue barrado no código")
    finally:
        shutil.rmtree(d)


if __name__ == "__main__":
    for nome, fn in casos:
        try:
            fn()
            print(f"ok      {nome}")
        except Exception as e:
            falhas.append(nome)
            print(f"FALHOU  {nome}\n        {type(e).__name__}: {e}")
    print(f"\n{len(casos) - len(falhas)}/{len(casos)} casos passaram")
    sys.exit(1 if falhas else 0)
