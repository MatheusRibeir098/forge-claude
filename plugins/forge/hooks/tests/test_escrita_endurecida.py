#!/usr/bin/env python3
"""Regressão do ataque T1 às guardas de escrita do orquestrador (F1, F2, F3, F4, F6, F7, P1).

Cada caso alimenta o hook REAL por stdin, num repo descartável (com `.git`, `.forge`, `src`,
`docs`), sem CLAUDE_PROJECT_DIR herdado do ambiente de quem roda o teste.

Rodar: python3 plugins/forge/hooks/tests/test_escrita_endurecida.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASH_WRITES = os.path.join(HOOKS, "deny-orchestrator-bash-writes.py")
CODE_EDITS = os.path.join(HOOKS, "deny-orchestrator-code-edits.sh")
casos, falhas = [], []


def caso(nome):
    def registra(fn):
        casos.append((nome, fn))
        return fn
    return registra


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def _env(projeto=None):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    return {**env, "CLAUDE_PROJECT_DIR": projeto} if projeto else env


def nega_bash(cwd, comando, projeto=None, agente=False):
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd,
               "tool_input": {"command": comando}}
    if agente:
        payload.update(agent_id="agent-dev", agent_type="dev")
    r = subprocess.run([sys.executable, BASH_WRITES], input=json.dumps(payload),
                       capture_output=True, text=True, env=_env(projeto))
    ok(r.returncode == 0, f"exit {r.returncode}: {r.stderr}")
    return '"deny"' in r.stdout


def nega_edicao(cwd, file_path, ferramenta="Write", projeto=None):
    payload = {"hook_event_name": "PreToolUse", "tool_name": ferramenta, "cwd": cwd,
               "tool_input": {"file_path": file_path}}
    r = subprocess.run(["bash", CODE_EDITS], input=json.dumps(payload), capture_output=True,
                       text=True, env=_env(projeto))
    return '"deny"' in r.stdout


def com_repo(fn):
    d = tempfile.mkdtemp()
    repo = os.path.join(d, "repo")
    try:
        for pasta in (".git", ".forge", "src", "docs"):
            os.makedirs(os.path.join(repo, pasta))
        os.makedirs(os.path.join(d, "outro"))
        fn(repo)
    finally:
        shutil.rmtree(d)


def todos_negados(repo, comandos, **kw):
    soltos = [c for c in comandos if not nega_bash(repo, c, **kw)]
    ok(not soltos, f"deveriam ser negados: {soltos}")


def todos_liberados(repo, comandos, **kw):
    presos = [c for c in comandos if nega_bash(repo, c, **kw)]
    ok(not presos, f"deveriam ser liberados: {presos}")


F1 = ["bash -c 'echo x > src/a.ts'", "sh -c \"echo x > src/a.ts\"", "zsh -c 'tee src/a.ts'",
      "bash -lc 'echo x > src/a.ts'", "/bin/bash -o pipefail -c 'echo x > src/a.ts'",
      "env -i X=1 sh -c 'tee src/a.ts'", "sudo -n bash -c 'touch src/a.ts'",
      "eval 'echo x > src/a.ts'", "eval \"$(echo 'echo x > src/a.ts')\"", "echo `touch src/a.ts`",
      "echo \"$(touch src/a.ts)\"", "cat > a.md <<EOF\n$(touch src/a.ts)\nEOF",
      "sh <<EOF\necho x > src/a.ts\nEOF", "bash <<'EOF'\ncat > src/a.ts <<'IN'\nx\nIN\nEOF",
      "sh <<< 'echo x > src/a.ts'", "echo 'echo x > src/a.ts' | sh",
      "printf 'touch src/a.ts' | bash", "cat <<EOF | sh\ntouch src/a.ts\nEOF",
      "echo a | xargs -I{} sh -c 'echo {} > src/a.ts'",
      "bash -c \"bash -c 'sh -c \\\"echo x > src/a.ts\\\"'\"", "cd src && bash -c 'echo x > a.ts'",
      "for f in a; do echo x > src/$f.ts; done", "while true; do touch src/a.ts; break; done",
      "if true; then touch src/a.ts; fi", "{ touch src/a.ts; }",
      "flock /tmp/l sh -c 'echo x > src/a.ts'", "script -qc 'echo x > src/a.ts' /dev/null",
      "su -c 'echo x > src/a.ts'", "watch -n1 'echo x > src/a.ts'",
      "parallel sh -c 'echo x > src/a.ts' :::", "npx sh -c 'echo x > src/a.ts'",
      "python3 -c \"import os; os.system('echo x > src/a.ts')\""]
F2 = ["touch src/a.ts", "touch -r ref.txt src/a.ts", "rm src/a.ts", "rm -rf src",
      "unlink src/a.ts", "shred -u src/a.ts", "truncate -s 0 src/a.ts", "truncate --size=0 src/a.ts",
      "dd if=/dev/zero of=src/a.ts bs=1 count=1", "ln -s /etc/passwd src/a.ts", "ln -s ../lib/a.ts",
      "ln -s /tmp/a.ts src/", "curl -o src/a.ts https://x", "curl -sSLo src/a.ts https://x",
      "curl -O https://x/a.ts", "curl --output src/a.ts https://x", "wget -O src/a.ts https://x",
      "wget https://x/a.ts", "wget -P src https://x/a.ts", "tar -xf /tmp/a.tar -C src",
      "tar xzf /tmp/a.tgz", "unzip /tmp/a.zip -d src", "unzip -o /tmp/a.zip",
      "rsync -a /tmp/d/ src/", "rsync /tmp/a.ts src/a.ts", "git apply /tmp/p.diff",
      "git apply --index /tmp/p.diff", "git -C . am /tmp/p.mbox", "patch -p1 < /tmp/p.diff",
      "patch src/a.ts /tmp/p.diff", "awk -i inplace '{print}' src/a.ts",
      "awk '{print > \"src/a.ts\"}' /tmp/in", "gawk -i inplace 1 src/a.ts",
      "ex -sc 'wq' src/a.ts", "vim -es -c '%s/a/b/' -c wq src/a.ts", "ed src/a.ts",
      "sponge src/a.ts", "find src -name '*.ts' -delete", "find src -name '*.ts' -exec rm {} +",
      "find src -exec tee {} \\;", "mkdir -p src/novo && touch src/novo/a.ts", "cd src && rm a.ts"]
F3 = ["nice -n 5 tee src/a.ts", "timeout 5 tee src/a.ts", "timeout -s KILL 5 tee src/a.ts",
      "stdbuf -o0 tee src/a.ts", "ionice -c 3 tee src/a.ts", "setsid tee src/a.ts",
      "env -u HOME tee src/a.ts", "xargs sed -i s/a/b/", "find src -name '*.ts' | xargs sed -i s/a/b/",
      "xargs sed -i s/a/b/ src/a.ts", "echo /tmp/a.ts | xargs cp -t src", "xargs -I{} cp {} src/",
      "sed -i s/a/b/ src/*.ts", "perl -pi -e 's/a/b/' src/*.ts", "rm src/*.ts"]
LEGITIMOS = ["mkdir -p src/novo", "rm -rf node_modules", "rm -rf src/__pycache__",
             "rm -rf dist build", "rm -rf out .next .nuxt coverage .turbo .cache .vite",
             "rm -rf .parcel-cache .svelte-kit", "find . -name dist -prune -exec rm -rf {} +",
             "find . -name __pycache__ -exec rm -rf {} +", "curl -o - https://x",
             "curl -s https://x -o /dev/null", "curl -o /tmp/a.ts https://x", "wget -qO- https://x",
             "tar tf /tmp/a.tar", "tar -tzf /tmp/a.tgz", "unzip -l /tmp/a.zip",
             "tar -xf /tmp/a.tar -C /tmp/x", "touch /tmp/a.ts", "touch .forge/estado.md",
             "touch docs/a.md", "rm docs/*.md", "rm -f /tmp/*.ts", "ls src | xargs -I{} echo {}",
             "bash -c 'echo x > /tmp/a.ts'", "bash -c 'git status'", "git -C . log --oneline -5",
             "git commit -m \"$(cat <<'EOF'\nmsg com ' aspa\nEOF\n)\"", "git apply --check /tmp/p.diff",
             "git apply --stat /tmp/p.diff", "grep -rn 'cat > x' src", "echo \"rm src/a.ts\"",
             "sed -n 1,5p src/a.ts", "awk '{print $1}' src/a.ts", "find src -name '*.ts'",
             "find src -name '*.ts' -exec grep -l x {} +", "diff <(sort a) <(sort b)",
             "pnpm build 2>&1 | tail -30", "echo x > .forge/notas.md", "sh -c 'pytest -q' > /tmp/l.txt",
             "cp src/a.ts /tmp/", "python3 -c 'print(1)'", "patch --dry-run -p1 < /tmp/p.diff",
             "rsync -a src/ user@host:/srv/app/", "echo $'ola\\n' > /tmp/x.txt",
             "echo x > logs/$(date +%s).log"]


@caso("F1: shell aninhado, eval, $(...), crase, heredoc e pipe para sh são reanalisados")
def _f1():
    com_repo(lambda repo: todos_negados(repo, F1))


@caso("F2: verbos de escrita (touch, rm, ln, curl, wget, tar, unzip, rsync, git apply...)")
def _f2():
    com_repo(lambda repo: todos_negados(repo, F2))


@caso("F3: wrappers com opção, xargs e alvo com glob")
def _f3():
    com_repo(lambda repo: todos_negados(repo, F3))


@caso("F7 e P1: $'..' é resolvido; \\> escapado e comentário não são escrita")
def _f7_p1():
    def corpo(repo):
        todos_negados(repo, ["echo x > $'src/a.ts'", "tee $'src/a\\x2ets'"])
        todos_liberados(repo, ["echo x \\> src/a.ts", "echo ola # cat > src/a.ts",
                               "echo ola #; touch src/a.ts"])
    com_repo(corpo)


@caso("comandos legítimos do orquestrador e o subagente continuam livres")
def _legitimos():
    def corpo(repo):
        todos_liberados(repo, LEGITIMOS)
        todos_liberados(repo, F1[:5] + F2[:5], agente=True)
    com_repo(corpo)


@caso("F4: `cd src` não tira o projeto da raiz (CLAUDE_PROJECT_DIR e toplevel git)")
def _f4():
    def corpo(repo):
        src, outro = os.path.join(repo, "src"), os.path.join(os.path.dirname(repo), "outro")
        cmds = ["echo x > ../lib.ts", "touch ../lib.ts", "sed -i s/a/b/ ../a.ts",
                f"echo x > {repo}/package.json"]
        todos_negados(src, cmds, projeto=repo)
        todos_negados(src, cmds)  # sem CLAUDE_PROJECT_DIR: toplevel git
        todos_negados(outro, ["echo x > ../repo/src/a.ts", "echo x > lib.ts"], projeto=repo)
        todos_liberados(src, ["echo x > /tmp/a.ts", "echo x > ../docs/a.md"], projeto=repo)
        for proj in (repo, None):
            ok(nega_edicao(src, os.path.join(repo, "package.json"), projeto=proj),
               f"Write na raiz a partir de src deveria ser negado (projeto={proj})")
            for relativo in ("../src/a.ts", "../lib.ts", "../package.json", "a.ts"):
                ok(nega_edicao(src, relativo, projeto=proj),
                   f"Write relativo {relativo} com cwd em src deveria ser negado (projeto={proj})")
        ok(not nega_edicao(src, "../docs/guia.md", projeto=repo), "Write de .md relativo é livre")
    com_repo(corpo)


@caso("F6: MultiEdit passa pelo matcher e é negado como Write")
def _f6():
    with open(os.path.join(HOOKS, "hooks.json")) as f:
        matchers = [b["matcher"] for b in json.load(f)["hooks"]["PreToolUse"]]
    ok(any("MultiEdit" in m.split("|") for m in matchers), f"MultiEdit fora do matcher: {matchers}")
    com_repo(lambda repo: ok(nega_edicao(repo, os.path.join(repo, "src", "a.ts"), "MultiEdit"),
                             "MultiEdit em código deveria ser negado"))


def _git(*args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                   check=True, capture_output=True)


def _modulo_bash_writes():
    import importlib.util
    spec = importlib.util.spec_from_file_location("bash_writes", BASH_WRITES)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@caso("V-F1 F3: cwd em symlink para dentro de worktree conta a cwd física e a base da volta")
def _symlink_para_worktree():
    d = tempfile.mkdtemp()
    try:
        repo = os.path.join(d, "repo")
        _git("init", "-q", repo)
        _git("-C", repo, "commit", "-q", "--allow-empty", "-m", "x")
        wt = os.path.join(repo, ".claude", "worktrees", "wt")
        _git("-C", repo, "worktree", "add", "-q", wt)
        os.makedirs(os.path.join(wt, "src"))
        link = os.path.join(d, "link")
        os.symlink(os.path.join(wt, "src"), link)
        todos_negados(link, ["echo x > ../a.ts", "touch ../a.ts", "echo x > ../../a.ts"],
                      projeto=repo)
        todos_liberados(link, ["echo x > ../notas.md", "cat ../a.ts"], projeto=repo)
        os.environ["CLAUDE_PROJECT_DIR"] = repo
        try:
            bases = _modulo_bash_writes()._cwds_alternativos(link)
        finally:
            del os.environ["CLAUDE_PROJECT_DIR"]
        ok(os.path.realpath(wt) in map(os.path.realpath, bases), f"sem a worktree: {bases}")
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
