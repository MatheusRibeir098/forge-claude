#!/usr/bin/env python3
"""Regressão do ataque V-F3b (D24b): alvo dinâmico (F-2), formatadores (F-3), estado do
require-tester (L-8), identidade com alvo dinâmico/worktree (F-4) e `npm version` (F-5).

Mundos descartáveis em /var/tmp/d24b-*, apagados no fim.

Rodar: python3 plugins/forge/hooks/tests/test_vf3b_variaveis_formatadores.py
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile

HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ESCRITA = os.path.join(HOOKS, "deny-orchestrator-bash-writes.py")
IDENTIDADE = os.path.join(HOOKS, "git-identidade-local.py")
os.makedirs("/var/tmp", exist_ok=True)
MUNDO = tempfile.mkdtemp(prefix="d24b-", dir="/var/tmp")
atexit.register(shutil.rmtree, MUNDO, True)
ESTADO = os.path.join(MUNDO, "xdg")
ENV = {k: v for k, v in os.environ.items()
       if k != "CLAUDE_PROJECT_DIR" and not k.startswith("GIT_") and k != "FORGE_STATE_DIR"}
ENV["XDG_RUNTIME_DIR"] = ESTADO
falhas = []


def _git(*args, cwd=None):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def _repo(nome, email):
    pasta = os.path.join(MUNDO, nome)
    os.makedirs(os.path.join(pasta, "src"))
    os.makedirs(os.path.join(pasta, ".forge"))
    _git("init", "-q", "-b", "main", pasta)
    if email:
        _git("config", "user.email", email, cwd=pasta)
    _git("commit", "-q", "--allow-empty", "-m", "base", cwd=pasta)
    return pasta


REPO = _repo("repo", None)          # raiz da sessão e repo SEM e-mail local
COM = _repo("com", "eu@pessoal")    # repo com e-mail local
FORA = os.path.join(MUNDO, "fora")
os.makedirs(FORA)


def nega(hook, cwd, comando, agente=None):
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd,
               "tool_input": {"command": comando}}
    if agente:
        payload.update(agent_id="a1", agent_type=agente)
    r = subprocess.run([sys.executable, hook], input=json.dumps(payload), capture_output=True,
                       text=True, env=ENV)
    if r.returncode != 0:
        raise AssertionError(f"exit {r.returncode}: {r.stderr[-300:]}")
    return '"deny"' in r.stdout


def espera(hook, cwd, comando, negar, rotulo=""):
    try:
        obtido = nega(hook, cwd, comando)
    except AssertionError as erro:
        obtido = f"erro {erro}"
    if obtido is not negar:
        falhas.append(f"{rotulo or comando!r}: esperado {'deny' if negar else 'allow'}, "
                      f"veio {obtido}")


WT = os.path.join(MUNDO, "wt-com")
ESCRITA_CASOS = [  # (comando, nega?) com o orquestrador na raiz REPO
    # F-2: alvo dinâmico
    ('for f in src/*.ts; do sed -i s/1/2/ "$f"; done', True),
    ("F=src/a.ts; echo x > $F", True),
    ("export F=src/a.ts; echo x > \"${F}\"", True),
    ('printf "src/a.ts\\n" | while read f; do echo x | tee "$f"; done', True),
    ("for f in a b src/x.ts; do touch $f; done", True),
    ("D=src; F=$D/a.ts; echo x > $F", True),
    ('echo "- feito" >> .forge/progress.md', False),
    ('echo "$x" >> .forge/progress.md', False),
    ('for f in *.md; do wc -l "$f"; done', False),
    ("F=/tmp/d24b-x.txt; echo x > $F", False),
    ("echo x > /tmp/$(date +%s).log", False),
    ("T=$(mktemp); echo x > $T", False),
    ("echo x > $HOME/d24b-nao-existe.txt", False),
    # F-3: formatadores e scripts
    ("pnpm run format", True), ("pnpm format", True), ("npm run lint:fix", True),
    ("npm run lint -- --fix", True), ("yarn lint --fix", True), ("black src", True),
    ("isort src", True), ("cargo fmt", True), ("gofmt -w src", True), ("go fmt ./...", True),
    ("npx @biomejs/biome check --write src", True), ("deno fmt", True),
    ("autopep8 -i src/a.py", True), ("stylelint --fix 'src/**/*.css'", True),
    ("clang-format -i src/a.c", True), ("rustfmt src/main.rs", True),
    ("uv run black src", True), ("mv src/a.ts /tmp/", True),
    ("black --check src", False), ("cargo fmt --check", False), ("deno fmt --check", False),
    ("isort --check-only src", False), ("gofmt -l src", False), ("pnpm run build", False),
    ("pnpm run format:check", False), ("npm test", False), ("npm install", False),
    ("biome check src", False), ("go vet ./...", False),
    # L-8: estado do require-tester
    (f"rm -f {ESTADO}/forge/validacao/s1/pendente", True),
    ("rm -f $XDG_RUNTIME_DIR/forge/validacao/s1/pendente", True),
    ('touch "${XDG_RUNTIME_DIR:-/run/user/$UID}/forge/validacao/s1/tester-em-andamento"', True),
    (f"mv {ESTADO}/forge/validacao/s1/pendente /tmp/x", True),
    (f"rm -rf {ESTADO}/*", True),
    (f"echo x > {ESTADO}/outra-coisa.txt", False),
    (f"cat {ESTADO}/forge/validacao/s1/pendente", False),
]
for comando, esperado in ESCRITA_CASOS:
    espera(ESCRITA, REPO, comando, esperado)
# F-2c: alvo dinâmico cuja parte literal fica fora da raiz segue livre
espera(ESCRITA, REPO, 'printf "a\\n" | while read f; do echo x > "/tmp/d24b-$f/x.ts"; done',
       False, "while read com prefixo /tmp")
# F-3 também no scout (herda alvos_do_comando)
SCOUT = os.path.join(HOOKS, "guarda-scout.py")
for comando in ("pnpm run format", "black src", "cargo fmt", "npm run lint -- --fix"):
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": REPO,
               "agent_id": "s1", "agent_type": "scout", "tool_input": {"command": comando}}
    r = subprocess.run([sys.executable, SCOUT], input=json.dumps(payload), capture_output=True,
                       text=True, env=ENV)
    if '"deny"' not in r.stdout:
        falhas.append(f"scout {comando!r}: esperado deny")

IDENTIDADE_CASOS = [  # (cwd, comando, nega?)
    # F-4a: alvo dinâmico
    (FORA, f'R={REPO}; cd "$R" && git commit -m x', True),
    (FORA, f'for r in {REPO}; do git -C "$r" commit -m x; done', True),
    (FORA, f'R={COM}; cd "$R" && git commit -m x', False),
    (REPO, 'cd "$(git rev-parse --show-toplevel)" && git commit -m x', True),
    (FORA, 'read r; git -C "$r" commit -m x', True),
    # F-4b: worktree nova usa a config da origem
    (FORA, f"git -C {REPO} worktree add {MUNDO}/wt-sem && cd {MUNDO}/wt-sem && git commit -m x",
     True),
    (FORA, f"git -C {REPO} worktree add {MUNDO}/wt2 && git -C {MUNDO}/wt2 cherry-pick abc", True),
    (FORA, f"git -C {COM} worktree add {WT} && git -C {WT} commit -m x", False),
    # F-4c: pasta criada no comando
    (FORA, f"mkdir {MUNDO}/novo && cd {MUNDO}/novo && git commit -m x", True),
    (FORA, f"cp -r {COM} {MUNDO}/copia && git -C {MUNDO}/copia commit -m x", True),
    (REPO, "mkdir sub && cd sub && git commit -m x", True),
    (COM, "mkdir sub && cd sub && git commit -m x", False),
    # F-5: npm version
    (REPO, "npm version patch", True), (REPO, "pnpm version minor", True),
    (REPO, "yarn version --new-version 1.2.3", True), (FORA, f"npm --prefix {REPO} version 2.0.0",
                                                         True),
    (REPO, "npm version patch --no-git-tag-version", False),
    (REPO, "yarn version --no-git-tag-version --new-version 1.0.1", False),
    (REPO, "npm version", False), (REPO, "node --version", False),
    (COM, "npm version patch", False),
]
for cwd, comando, esperado in IDENTIDADE_CASOS:
    espera(IDENTIDADE, cwd, comando, esperado)

total = len(ESCRITA_CASOS) + len(IDENTIDADE_CASOS) + 5
for falha in falhas:
    print("FALHOU", falha)
print(f"{total - len(falhas)}/{total} casos passaram")
sys.exit(1 if falhas else 0)
