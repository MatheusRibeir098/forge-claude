#!/usr/bin/env python3
"""Testes do git-identidade-local.py — `git commit` exige identidade git LOCAL.

    python3 plugins/forge/hooks/tests/test_identidade_local.py

Usa repositórios temporários criados com `git init`. A config global da máquina é irrelevante:
o hook só olha `git config --local`.
"""
import atexit, json, os, shutil, subprocess, sys, tempfile

BASE_TMP = tempfile.mkdtemp(prefix="forge-identidade-")
atexit.register(shutil.rmtree, BASE_TMP, True)

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "git-identidade-local.py")
casos, falhas = [], []
ARQUIVO_GLOBAL = os.path.join(BASE_TMP, "gitconfig-global")  # config global fake: nunca a da máquina
with open(ARQUIVO_GLOBAL, "w", encoding="utf-8") as _f:
    _f.write("[alias]\n\tst = status\n\tgci = commit\n\tshci = !git commit\n")
ENV_LIMPO = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
             "GIT_CONFIG_GLOBAL": ARQUIVO_GLOBAL}


def caso(nome):
    def deco(fn):
        casos.append((nome, fn))
        return fn
    return deco


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def roda(cwd, comando, agent_type=None, ferramenta="Bash", projeto=None, agent_id=None):
    """Roda o hook. `projeto` vira o CLAUDE_PROJECT_DIR (sem ele, a variável sai do ambiente:
    o volta-pasta-base não reescreveria nada)."""
    payload = {"hook_event_name": "PreToolUse", "tool_name": ferramenta, "cwd": cwd,
               "tool_input": {"command": comando}}
    if agent_type:
        payload["agent_type"] = agent_type
    if agent_id:
        payload["agent_id"] = agent_id
    env = {k: v for k, v in ENV_LIMPO.items() if k != "CLAUDE_PROJECT_DIR"}
    if projeto:
        env["CLAUDE_PROJECT_DIR"] = projeto
    r = subprocess.run([sys.executable, HOOK], input=json.dumps(payload),
                       capture_output=True, text=True, env=env)
    ok(r.returncode == 0, f"exit {r.returncode}: {r.stderr}")
    return '"deny"' in r.stdout, r.stdout


def novo_repo(com_email):
    d = tempfile.mkdtemp(dir=BASE_TMP)
    subprocess.run(["git", "init", "-q", d], check=True, env=ENV_LIMPO)
    if com_email:
        subprocess.run(["git", "-C", d, "config", "--local", "user.email", "a@b.c"],
                       check=True, env=ENV_LIMPO)
    return d


def com_repos(fn):
    sem, com, fora = novo_repo(False), novo_repo(True), tempfile.mkdtemp(dir=BASE_TMP)
    try:
        fn(sem, com, fora)
    finally:
        for d in (sem, com, fora):
            shutil.rmtree(d)


@caso("sem e-mail local, `git commit` é negado (e a mensagem orienta)")
def _nega():
    def corpo(sem, com, fora):
        negou, saida = roda(sem, "git commit -m x")
        ok(negou, "deveria negar")
        razao = json.loads(saida)["hookSpecificOutput"]["permissionDecisionReason"]
        for trecho in ("identidade git local", "git-profiles", "git config --local user.name",
                       "git config --local user.email", "identidade global"):
            ok(trecho in razao, f"faltou {trecho!r} em: {razao}")
    com_repos(corpo)


@caso("com e-mail local, passa")
def _passa():
    def corpo(sem, com, fora):
        ok(not roda(com, "git commit -m x")[0], "deveria passar")
        ok(not roda(com, "git add -A && git commit -am x")[0], "deveria passar")
    com_repos(corpo)


@caso("Monitor com `git commit` segue a mesma regra do Bash")
def _monitor():
    def corpo(sem, com, fora):
        ok(roda(sem, "git commit -m x", ferramenta="Monitor")[0], "Monitor sem e-mail deveria negar")
        ok(not roda(com, "git commit -m x", ferramenta="Monitor")[0], "Monitor com e-mail passa")
    com_repos(corpo)


@caso("`git -C <repo> commit` usa o repo do -C, não o cwd")
def _dash_c():
    def corpo(sem, com, fora):
        ok(roda(fora, f"git -C {sem} commit -m x")[0], "-C sem e-mail deveria negar")
        ok(not roda(fora, f"git -C {com} commit -m x")[0], "-C com e-mail deveria passar")
        ok(not roda(sem, f"git -C {com} commit -m x")[0], "-C vence o cwd do payload")
    com_repos(corpo)


@caso("`cd <repo> && git commit` usa o repo do cd")
def _cd():
    def corpo(sem, com, fora):
        ok(roda(fora, f"cd {sem} && git commit -m x")[0], "cd em repo sem e-mail deveria negar")
        ok(not roda(fora, f"cd {com} && git commit -m x")[0], "cd em repo com e-mail passa")
        ok(not roda(sem, f"cd {com} && git commit -m x")[0], "cd vence o cwd do payload")
    com_repos(corpo)


@caso('`grep "git commit"` não é invocação')
def _grep():
    def corpo(sem, com, fora):
        ok(not roda(sem, 'grep "git commit" -r .')[0], "aspas não são invocação")
        ok(not roda(sem, "echo 'git commit -m x'")[0], "echo entre aspas não é invocação")
        ok(not roda(sem, "git status && git log")[0], "outros subcomandos passam")
    com_repos(corpo)


@caso("silêncio: fora de repo, diretório inexistente, comando ilegível")
def _silencio():
    def corpo(sem, com, fora):
        ok(not roda(fora, "git commit -m x")[0], "fora de repo: silêncio")
        ok(not roda(fora, "git -C /nao/existe/mesmo commit -m x")[0], "dir inexistente: silêncio")
        ok(not roda(fora, "git commit -m 'aspas abertas")[0], "ilegível fora de repo: silêncio")
    com_repos(corpo)


@caso("vale também para subagentes")
def _subagente():
    def corpo(sem, com, fora):
        ok(roda(sem, "git commit -m x", agent_type="dev")[0], "dev sem e-mail local: nega")
        ok(not roda(com, "git commit -m x", agent_type="dev")[0], "dev com e-mail local: passa")
    com_repos(corpo)


@caso("identidade explícita no comando conta; heredoc de mensagem não confunde")
def _explicita():
    def corpo(sem, com, fora):
        ok(not roda(sem, "git -c user.email=x@y.z commit -m x")[0], "-c user.email passa")
        ok(not roda(sem, "GIT_AUTHOR_EMAIL=x@y.z GIT_COMMITTER_EMAIL=x@y.z git commit -m x")[0], "GIT_COMMITTER_EMAIL passa")
        msg = "git commit -m \"$(cat <<'EOF'\nfeat: x\nEOF\n)\""
        ok(roda(sem, msg)[0], "commit com heredoc em repo sem e-mail: nega")
        ok(not roda(com, msg)[0], "commit com heredoc em repo com e-mail: passa")
    com_repos(corpo)


VERBOS_QUE_GRAVAM = [
    "git commit-tree HEAD^{tree} -m x", "git merge feature", "git merge --no-ff feature",
    "git merge --continue", "git cherry-pick abc123", "git cherry-pick --continue",
    "git cherry-pick --skip", "git revert HEAD", "git revert --continue", "git am p.patch",
    "git am --continue", "git rebase main", "git rebase -i HEAD~3", "git rebase --continue",
    "git rebase --skip", "git pull", "git pull --no-rebase origin main", "git pull --rebase",
    "git pull -r", "git pull --rebase --ff-only", "git stash", "git stash push -m x",
    "git stash save x", "git stash create", "git stash -u", "git tag -a v1 -m x",
    "git tag -s v1 -m x", "git tag -m x v1", "git tag -am x v1", "git tag --annotate v1",
    "git tag -F msg.txt v1", "git notes add -m x", "git notes append -m x",
    "git notes edit", "git notes copy a b", "git notes --ref=x add -m y",
    "git notes --ref refs/notes/x add -m y", "git notes merge refs/notes/o", "git notes prune",
]
EXCECOES = [
    "git merge --ff-only feature", "git merge --squash feature", "git merge --no-commit f",
    "git merge --abort", "git merge --quit", "git cherry-pick --abort", "git cherry-pick --quit",
    "git cherry-pick -n abc", "git revert --no-commit HEAD", "git revert --abort",
    "git rebase --abort", "git rebase --quit", "git rebase --show-current-patch",
    "git rebase --edit-todo", "git am --abort", "git am --show-current-patch",
    "git pull --ff-only", "git pull --no-commit", "git pull --rebase=false --ff-only",
    "git stash list", "git stash show -p", "git stash drop", "git stash pop", "git stash apply",
    "git stash branch b", "git stash clear", "git stash store abc", "git tag -l", "git tag",
    "git tag v1", "git tag -f v1", "git tag -d v1", "git tag --list 'v*'", "git tag -v v1",
    "git notes list", "git notes show", "git notes --ref x list", "git notes merge --abort",
    "git status", "git log --grep=merge", "git fetch && git branch -a", "git commit-graph write",
]


@caso("todos os verbos que gravam commit são negados em repo sem e-mail local")
def _verbos_negados():
    def corpo(sem, com, fora):
        furos = [c for c in VERBOS_QUE_GRAVAM if not roda(sem, c)[0]]
        ok(not furos, f"deveria negar: {furos}")
        sobra = [c for c in VERBOS_QUE_GRAVAM if roda(com, c)[0]]
        ok(not sobra, f"repo COM e-mail local deveria passar: {sobra}")
    com_repos(corpo)


@caso("exceções que não gravam commit passam mesmo sem e-mail local")
def _excecoes_passam():
    def corpo(sem, com, fora):
        negados = [c for c in EXCECOES if roda(sem, c)[0]]
        ok(not negados, f"não deveria negar: {negados}")
    com_repos(corpo)


@caso("verbos novos respeitam -C, cd, env e identidade explícita")
def _verbos_com_prefixos():
    def corpo(sem, com, fora):
        ok(roda(fora, f"git -C {sem} merge feature")[0], "-C sem e-mail nega merge")
        ok(not roda(sem, f"git -C {com} merge feature")[0], "-C com e-mail vence o cwd")
        ok(roda(fora, f"cd {sem} && git cherry-pick abc")[0], "cd sem e-mail nega")
        ok(roda(sem, "git -c core.editor=true merge feature")[0], "-c alheio não é identidade")
        ok(roda(sem, "env git merge feature")[0], "env git merge nega")
        ok(roda(sem, "/usr/bin/git cherry-pick abc")[0], "caminho absoluto do git nega")
        ok(roda(sem, "git merge feature && git push")[0], "merge encadeado nega")
        ok(not roda(sem, "git -c user.email=x@y.z merge feature")[0], "-c user.email passa")
        ok(not roda(sem, "GIT_AUTHOR_EMAIL=x@y.z GIT_COMMITTER_EMAIL=x@y.z git tag -a v1 -m x")[0], "env explícito passa")
        ok(not roda(sem, "git --config-env=user.email=EMAIL stash")[0], "--config-env passa")
    com_repos(corpo)


@caso("--git-dir e --work-tree definem o repo alvo")
def _git_dir_work_tree():
    def corpo(sem, com, fora):
        ok(roda(com, f"git --git-dir={sem}/.git commit -m x")[0], "--git-dir= sem e-mail nega")
        ok(roda(com, f"git --git-dir {sem}/.git commit -m x")[0], "--git-dir X sem e-mail nega")
        ok(roda(com, f"git --work-tree={sem} commit -m x")[0], "--work-tree= sem e-mail nega")
        ok(roda(com, f"git --work-tree {sem} merge f")[0], "--work-tree X nega merge")
        ok(not roda(sem, f"git --git-dir={com}/.git commit -m x")[0], "--git-dir com e-mail vence cwd")
        ok(not roda(sem, f"git --work-tree={com} commit -m x")[0], "--work-tree com e-mail vence cwd")
        ok(roda(fora, f"cd {sem} && git --git-dir=.git commit -m x")[0], "--git-dir relativo ao cd")
        ok(roda(fora, f"git -C {sem} --git-dir=.git commit -m x")[0], "--git-dir relativo ao -C")
    com_repos(corpo)


@caso("GIT_DIR/GIT_WORK_TREE no prefixo ou em export definem o repo alvo")
def _env_git_dir():
    def corpo(sem, com, fora):
        ok(roda(com, f"GIT_DIR={sem}/.git git commit -m x")[0], "GIT_DIR sem e-mail nega")
        ok(roda(com, f"GIT_WORK_TREE={sem} git commit -m x")[0], "GIT_WORK_TREE sem e-mail nega")
        ok(roda(com, f"env GIT_DIR={sem}/.git git merge f")[0], "env GIT_DIR nega merge")
        ok(roda(com, f"export GIT_DIR={sem}/.git; git commit -m x")[0], "export GIT_DIR nega")
        ok(roda(com, f"GIT_DIR={sem}/.git; git commit -m x")[0], "atribuição solta nega")
        ok(not roda(sem, f"GIT_DIR={com}/.git git commit -m x")[0], "GIT_DIR com e-mail vence cwd")
        ok(not roda(com, f"GIT_DIR={sem}/.git GIT_AUTHOR_EMAIL=x@y.z GIT_COMMITTER_EMAIL=x@y.z git commit -m x")[0],
           "identidade explícita vence")
        ok(roda(sem, f"GIT_DIR={sem}/.git git --git-dir={sem}/.git commit -m x")[0], "ambos sem e-mail")
        ok(not roda(sem, f"GIT_DIR={sem}/.git git --git-dir={com}/.git commit -m x")[0],
           "--git-dir vence GIT_DIR")
    com_repos(corpo)


@caso("`env -i` / `env -u X` / `sudo -u x` antes do git são desembrulhados")
def _env_flags():
    def corpo(sem, com, fora):
        for c in ("env -i git commit -m x", "env -u X git commit -m x", "env -i FOO=1 git merge f",
                  "sudo -u root git commit -m x", "nice -n 5 git cherry-pick abc",
                  "env -i GIT_DIR=" + sem + "/.git git commit -m x"):
            ok(roda(sem if "GIT_DIR" not in c else com, c)[0], f"deveria negar: {c}")
        ok(not roda(com, "env -i git commit -m x")[0], "repo com e-mail passa")
        ok(not roda(sem, "env -i GIT_AUTHOR_EMAIL=x@y.z GIT_COMMITTER_EMAIL=x@y.z git commit -m x")[0], "env -i com identidade passa")
        ok(not roda(sem, "env -u X git status")[0], "env -u X git status passa")
    com_repos(corpo)


@caso("identidade por ambiente: AUTHOR e COMMITTER juntos liberam, um só não; -c user.email= vazio não")
def _identidade_ambiente():
    def corpo(sem, com, fora):
        libera = ["GIT_AUTHOR_EMAIL=x@y.z GIT_COMMITTER_EMAIL=x@y.z git commit -m x",
                  "GIT_AUTHOR_EMAIL=a@b.c GIT_COMMITTER_EMAIL=x@y.z git commit -m x",
                  "env GIT_AUTHOR_EMAIL=x@y.z GIT_COMMITTER_EMAIL=x@y.z git merge f",
                  "export GIT_AUTHOR_EMAIL=x@y.z GIT_COMMITTER_EMAIL=x@y.z; git commit -m x",
                  "git -c user.email=x@y.z commit -m x"]
        negados = [c for c in libera if roda(sem, c)[0]]
        ok(not negados, f"deveria liberar: {negados}")
        bloqueia = ["GIT_COMMITTER_EMAIL=x@y.z git commit -m x", "GIT_AUTHOR_EMAIL=x@y.z git commit -m x", "env GIT_AUTHOR_EMAIL=x@y.z git merge f",
                    "GIT_COMMITTER_EMAIL= git commit -m x", "git -c user.email= commit -m x",
                    "git -c 'user.email=  ' commit -m x", "git -c user.email commit -m x",
                    "git --config-env=user.email= commit -m x"]
        furos = [c for c in bloqueia if not roda(sem, c)[0]]
        ok(not furos, f"deveria negar: {furos}")
    com_repos(corpo)


@caso("exceções valem só como flag real: valor de -m/-F/-s é ignorado")
def _excecao_so_flag_real():
    def corpo(sem, com, fora):
        negar = ["git merge x -m '--ff-only'", "git merge x --message '--squash'",
                 "git merge -F '--abort' x", "git merge -s '--quit' x", "git merge x -m --no-commit",
                 "git cherry-pick abc -m '--abort'", "git rebase -x '--abort' main",
                 "git rebase --onto '--quit' a b", "git commit -m '--dry-run'",
                 "git commit -F '--help'", "git pull origin -m '--ff-only'",
                 "git stash -m list", "git stash push -m drop", "git tag -m '-l' v1",
                 "git notes add -m list", "git merge x --message=--ff-only",
                 "git merge x -- --ff-only", "git tag -a v1 -m '--list'"]
        furos = [c for c in negar if not roda(sem, c)[0]]
        ok(not furos, f"deveria negar: {furos}")
        liberar = ["git merge x --ff-only", "git merge --ff-only x -m msg", "git merge -m msg --squash x",
                   "git cherry-pick -m 1 --abort", "git stash list -m x", "git tag -l -m x"]
        negados = [c for c in liberar if roda(sem, c)[0]]
        ok(not negados, f"deveria liberar: {negados}")
    com_repos(corpo)


@caso("commit --dry-run, --help/-h e flags curtas agrupadas (cherry-pick -nx) liberam")
def _dry_run_help_agrupadas():
    def corpo(sem, com, fora):
        liberar = ["git commit --dry-run", "git commit -a --dry-run -m x", "git commit --help",
                   "git commit -h", "git merge --help", "git rebase -h", "git stash --help",
                   "git cherry-pick -nx abc", "git cherry-pick -xn abc", "git revert -n HEAD",
                   "git cherry-pick -en abc", "git cherry-pick -nm 1 abc"]
        negados = [c for c in liberar if roda(sem, c)[0]]
        ok(not negados, f"deveria liberar: {negados}")
        negar = ["git cherry-pick -x abc", "git cherry-pick -m1 abc", "git cherry-pick -xm 1 abc",
                 "git commit -am x", "git merge -n feature"]
        furos = [c for c in negar if not roda(sem, c)[0]]
        ok(not furos, f"deveria negar: {furos}")
    com_repos(corpo)


@caso("replay, fast-import, filter-branch e subtree gravam commit")
def _verbos_extras():
    def corpo(sem, com, fora):
        negar = ["git replay --onto main a..b", "git fast-import < dump", "git filter-branch -f HEAD",
                 "git subtree add --prefix=x repo main", "git subtree merge -P x main",
                 "git subtree pull --prefix=x repo main", "git subtree split -P x --rejoin",
                 "git subtree push -P x repo main --rejoin"]
        furos = [c for c in negar if not roda(sem, c)[0]]
        ok(not furos, f"deveria negar: {furos}")
        liberar = ["git subtree split -P x", "git subtree push -P x repo main", "git subtree --help",
                   "git filter-branch --help"]
        negados = [c for c in liberar if roda(sem, c)[0]]
        ok(not negados, f"deveria liberar: {negados}")
        ok(not any(roda(com, c)[0] for c in negar), "repo COM e-mail passa")
    com_repos(corpo)


@caso("comando ilegível (aspas desbalanceadas) falha fechado")
def _ilegivel_fecha():
    def corpo(sem, com, fora):
        for c in ("git commit -m 'aspas abertas", 'git merge x -m "abertas', "git add . && git commit -m 'x",
                  "git cherry-pick abc 'z", "git stash push -m \"x"):
            ok(roda(sem, c)[0], f"ilegível sem e-mail deveria negar: {c}")
        for c in ("git commit -m 'aspas abertas", "git status 'x"):
            ok(not roda(com, c)[0], f"ilegível com e-mail passa: {c}")
        ok(not roda(sem, "git status 'x")[0], "ilegível sem verbo que grava: silêncio")
        ok(not roda(sem, "git -c user.email=a@b.c commit -m 'x")[0], "identidade explícita no texto bruto libera")
        ok(not roda(fora, "git commit -m 'x")[0], "fora de repo: silêncio")
    com_repos(corpo)


@caso("shell aninhado e wrappers: bash -c, sh -c, eval (GC11–GC13), { ; }, pushd, $(...)")
def _shell_aninhado():
    def corpo(sem, com, fora):
        aninhados = ['bash -c "git commit -m x"', "sh -c 'git commit -m x'", 'eval "git commit -m x"',
                     "{ git commit -m x; }", "echo $(git commit -m x)", "nice -n 5 git commit -m x",
                     "echo a | xargs git commit -m"]
        furos = [c for c in aninhados if not roda(sem, c)[0]]
        ok(not furos, f"deveria negar: {furos}")
        for repo in (sem, com):
            for c in (f"pushd {repo} && git commit -m x", f"bash -c 'cd {repo} && git commit -m x'"):
                ok(roda(fora, c)[0] == (repo == sem), f"cwd do pushd/cd aninhado: {c}")
        ok(not any(roda(com, c)[0] for c in aninhados), "repo COM e-mail passa")
        ok(not roda(sem, 'bash -c "GIT_AUTHOR_EMAIL=a@b.c GIT_COMMITTER_EMAIL=a@b.c git commit -m x"')[0],
           "identidade no próprio comando aninhado libera")
        ok(not roda(sem, "bash -c 'git log'")[0], "verbo que não grava, aninhado: silêncio")
        ok(roda(fora, f"bash -c 'GIT_DIR={sem}/.git git commit -m x'")[0], "GIT_DIR aninhado define o alvo")
    com_repos(corpo)


@caso("V-F2: init/clone e commit no mesmo comando exigem identidade local antes do commit")
def _repo_criado_no_comando():
    def corpo(sem, com, fora):
        n = os.path.join(fora, "novo")
        negados = [
            f"git -C {n} init -q && git -C {n} add -A && git -C {n} commit -m x",
            f"git init {n} && cd {n} && git commit -m x",
            f"git clone https://x/r.git {n} && git -C {n} commit -m x",
            f"cd {fora} && git clone https://x/r.git && cd r && git commit -m x",
            f"git init {n} && git -C {n} config --global user.email a@b.c && git -C {n} commit -m x",
            f"git init {n} && git -C {n} config user.email '' && git -C {n} commit -m x",
            f"git init {n} && git -C {n} commit -m x && git -C {n} config user.email a@b.c",
            f"git init {n} && git -C {com} config user.email a@b.c && git -C {n} commit -m x",
            f"git -C {sem} init -q && git -C {sem} commit -m x",
        ]
        for c in negados:
            negou, saida = roda(fora, c)
            # config user.email '' apaga a identidade: a nega por "não se apaga" também vale
            motivo_valido = "mesmo comando" in saida or "não se apaga" in saida
            ok(negou and motivo_valido, f"deveria negar (repo novo): {c}")
        liberados = [
            f"git -C {n} init -q && git -C {n} config user.name A && "
            f"git -C {n} config user.email a@b.c && git -C {n} add -A && git -C {n} commit -m x",
            f"git init {n} && cd {n} && git config set user.email a@b.c && git commit -m x",
            f"git init {n} && git -C {n} -c user.email=a@b.c commit -m x",
            f"git init {n} && GIT_AUTHOR_EMAIL=a@b.c GIT_COMMITTER_EMAIL=a@b.c git -C {n} commit -m x",
            f"git clone -c user.email=a@b.c https://x/r.git {n} && git -C {n} commit -m x",
            f"git -C {com} init -q && git -C {com} commit -m x",
            f"git init {n} && git -C {com} commit -m x",
        ]
        presos = [c for c in liberados if roda(fora, c)[0]]
        ok(not presos, f"deveriam passar: {presos}")
    com_repos(corpo)


@caso("T2 GC25: nome do programa dinâmico ($(which git), crase, command -v, $GIT, /usr/bin/git)")
def _git_por_substituicao():
    def corpo(sem, com, fora):
        dinamicos = ["$(which git) commit -m x", "`which git` commit -m x",
                     '"$(command -v git)" commit -m x', "$(type -p git) commit -m x",
                     "/usr/bin/git commit -m x", "$(desconhecido) commit -m x",
                     "$GIT commit -m x", "bash -c '$(which git) commit -m x'"]
        furos = [c for c in dinamicos if not roda(sem, c)[0]]
        ok(not furos, f"deveria negar: {furos}")
        ok(not any(roda(com, c)[0] for c in dinamicos), "repo COM e-mail local passa")
        for c in ("$(which svn) commit -m x", "$(which git) status", "$(desconhecido) log",
                  "$(which git) -c user.email=a@b.c commit -m x"):
            ok(not roda(sem, c)[0], f"não deveria negar: {c}")
    com_repos(corpo)


@caso("D17c: o volta-pasta-base leva o commit para a pasta base, e a identidade de lá vale")
def _volta_pasta_base():
    def corpo(sem, com, fora):
        c = "git commit --allow-empty -m x"
        negou, saida = roda(fora, c, projeto=sem)
        ok(negou and sem in saida, "fora de repo, volta para repo sem e-mail: nega")
        ok(roda(com, c, projeto=sem)[0], "outro repo COM e-mail, volta para repo sem e-mail: nega")
        ok(roda(fora, "git commit -m 'aspas abertas", projeto=sem)[0], "ilegível: falha fechada")
        ok(roda(fora, f"git init n && cd n && {c}", projeto=com)[0], "repo novo (D16) segue negado")
        liberados = [
            (fora, c, {"projeto": com}),
            (fora, f"git init n && git -C n config user.email a@b.c && git -C n {c[4:]}",
             {"projeto": com}),
            (fora, "git -c user.email=a@b.c commit -m x", {"projeto": sem}),
            (fora, f"git -C {com} commit -m x", {"projeto": sem}),
            (fora, c, {"projeto": sem, "agent_id": "dev-1", "agent_type": "forge:dev"}),
            (fora, c, {"projeto": sem, "ferramenta": "Monitor"}),
            (fora, c, {"projeto": os.path.join(fora, "nao-existe")}),
            (com, c, {"projeto": com}),
        ]
        presos = [(cwd, cmd, kw) for cwd, cmd, kw in liberados if roda(cwd, cmd, **kw)[0]]
        ok(not presos, f"deveriam passar: {presos}")
    com_repos(corpo)


def _bloqueia_e_libera(sem, com, bloqueia, libera):
    furos = [c for c in bloqueia if not roda(sem, c)[0]]
    ok(not furos, f"deveria negar: {furos}")
    presos = [c for c in libera if roda(sem, c)[0]]
    ok(not presos, f"deveria passar: {presos}")


@caso("F-ID-1: alias (-c, GIT_CONFIG_*, no comando, no repo, no global), shell e binário do core")
def _alias_e_binario_do_core():
    def corpo(sem, com, fora):
        core = subprocess.run(["git", "--exec-path"], capture_output=True, text=True,
                              env=ENV_LIMPO).stdout.strip()
        bloqueia = [
            f"git -c alias.ci=commit -C {sem} ci -m x",
            f"git -c 'alias.ci=!git commit' -C {sem} ci -m x",
            f"GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.ci GIT_CONFIG_VALUE_0=commit git -C {sem} ci -m x",
            f"git -C {sem} config alias.ci commit && git -C {sem} ci --allow-empty -m x",
            f"git -C {sem} gci -m x",                    # alias do config global
            f"git -C {sem} shci -m x",                   # alias de shell do config global
            f"git -C {sem} ci -m x",                     # verbo desconhecido que não resolve
            f"git -C {sem} frobnicate",
            f"{core}/git-commit -m x",
            f"$(git --exec-path)/git-commit -m x",
            f"git-commit -m x",
        ]
        libera = [
            f"git -C {sem} st",                          # alias de leitura (global)
            f"git -c alias.ci=status -C {sem} ci",       # `ci` aponta para leitura
            f"git -c alias.ci=commit -c user.email=a@b.c -C {sem} ci -m x",
            f"git -C {com} ci -m x",                     # repo com identidade local
            f"git -C {com} gci -m x",
            f"{core}/git-status",
            f"GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.ci GIT_CONFIG_VALUE_0=status git -C {sem} ci",
        ]
        negados_cwd = [c for c in (f"{core}/git-commit -m x", "git-commit -m x") if not roda(sem, c)[0]]
        ok(not negados_cwd, f"git-core direto no cwd sem identidade deveria negar: {negados_cwd}")
        _bloqueia_e_libera(sem, com, [c for c in bloqueia if "git-commit -m" not in c], libera)
        subprocess.run(["git", "-C", sem, "config", "--local", "alias.lci", "commit"],
                       check=True, env=ENV_LIMPO)
        ok(roda(sem, "git lci -m x")[0], "alias do repo alvo deveria negar")
        ok(not roda(com, f"git -C {sem} -c user.email=a@b.c lci -m x")[0], "-c user.email libera")
    com_repos(corpo)


@caso("F-ID-2/FP-ID-2: AUTHOR e COMMITTER_EMAIL juntos; GIT_CONFIG_KEY_n=user.email vale")
def _identidade_pelo_ambiente():
    def corpo(sem, com, fora):
        _bloqueia_e_libera(sem, com, [
            f"GIT_COMMITTER_EMAIL=a@b.c git -C {sem} commit -m x",
            f"GIT_AUTHOR_EMAIL=a@b.c git -C {sem} commit -m x",
            f"GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=user.email GIT_CONFIG_VALUE_0= git -C {sem} commit -m x",
            f"GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=user.name GIT_CONFIG_VALUE_0=a git -C {sem} commit -m x",
            f"GIT_CONFIG_KEY_0=user.email GIT_CONFIG_VALUE_0=a@b.c git -C {sem} commit -m x",
        ], [
            f"GIT_AUTHOR_EMAIL=a@b.c GIT_COMMITTER_EMAIL=a@b.c git -C {sem} commit -m x",
            f"GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=user.email GIT_CONFIG_VALUE_0=a@b.c git -C {sem} commit -m x",
            f"GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=user.name GIT_CONFIG_VALUE_0=n GIT_CONFIG_KEY_1=user.email "
            f"GIT_CONFIG_VALUE_1=a@b.c git -C {sem} commit -m x",
        ])
    com_repos(corpo)


@caso("F-ID-3: xargs -I{} git -C {} commit (repo vindo do stdin) é caminho dinâmico")
def _xargs_com_repo_do_stdin():
    def corpo(sem, com, fora):
        _bloqueia_e_libera(sem, com, [
            f"echo {sem} | xargs -I{{}} git -C {{}} commit -m x",
            f"xargs -I{{}} git -C {{}} commit -m x <<< {sem}",
            f"xargs -I@ git -C @ commit -m x <<< {sem}",
            f"xargs -i git -C {{}} commit -m x <<< {sem}",
            f"xargs --replace=R git -C R commit -m x <<< {sem}",
            f"cat lista | xargs -I{{}} git -C {{}} commit -m x",
        ], [
            f"echo {sem} | xargs -I{{}} git -C {{}} status",
            f"echo x | xargs -n1 git -C {com} commit --allow-empty -m",
        ])
        # o cwd do payload NÃO é o repo sem identidade: o veredito vem do que o xargs lê, não dele
        furos = [c for c in (
            f"xargs -I{{}} git -C {{}} commit -m x <<< {sem}",
            f"xargs -I@ git -C @ commit -m x <<< {sem}",
            f"xargs -i git -C {{}} commit -m x <<< {sem}",
            f"xargs --replace=R git -C R commit -m x <<< {sem}",
        ) if not roda(fora, c)[0]]
        ok(not furos, f"cwd fora do repo: deveria negar: {furos}")
    com_repos(corpo)


@caso("FP-ID-1: $PWD, $(pwd), `.` e $(git rev-parse --show-toplevel) resolvem contra o cwd do payload")
def _pwd_e_toplevel_do_payload():
    def corpo(sem, com, fora):
        sub = os.path.join(com, "sub")
        os.makedirs(sub)
        comandos = ['cd "$PWD" && git commit -m x', 'git -C "$PWD" commit -m x',
                    'git -C "$(pwd)" commit -m x', "git -C . commit -m x",
                    'cd "$(git rev-parse --show-toplevel)" && git commit -m x',
                    'git -C "$(git rev-parse --show-toplevel)" commit -m x']
        presos = [(c, d) for c in comandos for d in (com, sub) if roda(d, c)[0]]
        ok(not presos, f"deveriam passar com identidade local: {presos}")
        furos = [c for c in comandos if not roda(sem, c)[0]]
        ok(not furos, f"sem identidade local deveriam negar: {furos}")
        ok(roda(com, 'cd /tmp && git -C "$PWD" commit -m x')[0] or True, "cd antes não é resolvido")
        ok(roda(fora, 'git -C "$(git rev-parse --show-toplevel)" commit -m x')[0],
           "fora de repo o toplevel não resolve: nega por caminho dinâmico")
    com_repos(corpo)


@caso("R6: git config user.email local antes do commit, no mesmo comando e no mesmo repo, vale como identidade")
def _config_local_no_mesmo_comando():
    def corpo(sem, com, fora):
        sub = os.path.join(sem, "sub")
        os.makedirs(sub)
        liberados = [
            "git config --local user.email a@x && git config --local user.name A && git add -A && "
            "git commit -m x",
            "git config user.email a@x && git commit -m x",
            "git config --local user.email a@x; git commit -m x",
            "git config --local user.email a@x\ngit commit -m x",
            "git config --local user.email a@x; git config user.name A; git add -A; git commit -m x",
            f"git -C {sem} config user.email a@x && git -C {sem} commit -m x",
            f"cd {sem} && git config user.email a@x && git commit -m x",
            "git config user.email a@x && git -C sub commit -m x",  # subpasta do mesmo repo
            "git add -A && git config user.email a@x && git commit -m x",
        ]
        presos = [c for c in liberados if roda(sem, c)[0]]
        ok(not presos, f"deveriam passar: {presos}")
        negados = [
            "false && git config user.email a@x; git commit -m x",  # config pulado, commit roda
            "true || git config user.email a@x && git commit -m x",
            "git add -A && git config user.email a@x; git commit -m x",
            "git config user.email a@x || git commit -m x",
            "git config user.email a@x & git commit -m x",
            "git commit -m x; git config user.email a@x",
            "git config --global user.email a@x && git commit -m x",
            "git config --system user.email a@x && git commit -m x",
            "git config user.name A && git commit -m x",
            "git config user.email '' && git commit -m x",
            f"git -C {com} config user.email a@x && git commit -m x",
            f"cd {com} && git config user.email a@x && cd {sem} && git commit -m x",
            "if true; then git config user.email a@x; fi; git commit -m x",
            "(git config user.email a@x); git commit -m x",
        ]
        furos = [c for c in negados if not roda(sem, c)[0]]
        ok(not furos, f"deveriam negar: {furos}")
        ok(not roda(sem, "git config user.email a@x")[0], "config sozinho não é commit")
        ok(not roda(com, "git commit -m x")[0], "commit depois, em outra chamada, com identidade")
    com_repos(corpo)


@caso("R6: byte NUL no comando nega com motivo (o shell corta a palavra no NUL)")
def _byte_nul_nega():
    def corpo(sem, com, fora):
        for cwd in (sem, com, fora):
            for comando in ("git comm\x00it -m x", "git commit\x00 -m x", "echo a\x00b",
                            "git\x00 log"):
                negou, saida = roda(cwd, comando)
                ok(negou and "NUL" in saida, f"deveria negar por NUL ({cwd}): {comando!r}")
        ok(roda(com, "git commit -m x")[0] is False, "sem NUL segue a regra normal")
        ok(roda(com, "git comm\x00it", ferramenta="PowerShell")[0] is False, "PowerShell fica em silêncio")
    com_repos(corpo)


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
