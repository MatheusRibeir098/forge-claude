"""Qual é a pasta base de uma sessão-raiz, dada a cwd do shell (compartilhado por
`volta-pasta-base.py` e `rtk-root.sh`, para os dois concordarem sobre "o shell está fora da base").

Regra: a pasta base é `CLAUDE_PROJECT_DIR` (a raiz), EXCETO quando a cwd está dentro de uma
worktree ligada ao repositório da raiz (EnterWorktree, `<raiz>/.claude/worktrees/<nome>` ou
`git worktree add ../x`). Aí a base é a raiz da própria worktree: reescrever para `cd <raiz>`
faria o git rodar na raiz e não na worktree (e, em sessão de fundo, o guarda de isolamento do
Claude Code recusaria qualquer git).

LIMITE: só a cwd chega no payload. Se o shell sair da worktree para uma pasta fora dela, a
sessão não é reconhecida como "de worktree" e o retorno é para a raiz principal.
"""
import os
import subprocess

GIT_TIMEOUT_SEGUNDOS = 5
SUBPASTA_WORKTREES = os.path.join(".claude", "worktrees")


def _real(caminho: str) -> str:
    return os.path.realpath(caminho)


def _dentro(caminho: str, pasta: str) -> bool:
    return caminho == pasta or caminho.startswith(pasta.rstrip(os.sep) + os.sep)


def _git(cwd: str, *args: str) -> list:
    """Linhas da saída de `git -C cwd ...`; lista vazia em qualquer falha."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True,
                           env=env, timeout=GIT_TIMEOUT_SEGUNDOS)
    except (OSError, subprocess.SubprocessError):
        return []
    return r.stdout.splitlines() if r.returncode == 0 else []


def _gitdir_do_arquivo_git(pasta: str):
    """Destino do `gitdir: ...` do ARQUIVO `<pasta>/.git` (worktree ligada), ou None."""
    try:
        with open(os.path.join(pasta, ".git"), encoding="utf-8") as f:
            primeira = f.readline().strip()
    except OSError:  # não existe, ou é diretório (repo comum)
        return None
    if not primeira.startswith("gitdir:"):
        return None
    destino = primeira[len("gitdir:"):].strip()
    return _real(destino if os.path.isabs(destino) else os.path.join(pasta, destino))


def _liga_ao_repo_da_raiz(pasta: str, raiz: str) -> bool:
    """Checagem barata: `<pasta>/.git` é arquivo apontando para `<raiz>/.git/worktrees/<x>`.
    Raiz cujo `.git` não é diretório (ela mesma worktree/submódulo): cai na checagem via git."""
    git_dir_raiz = os.path.join(raiz, ".git")
    if not os.path.isdir(git_dir_raiz):
        return _worktree_ligada_do_repo(pasta, raiz) is not None
    gitdir = _gitdir_do_arquivo_git(pasta)
    if gitdir is None:
        return False
    return os.path.dirname(os.path.dirname(gitdir)) == _real(git_dir_raiz)


def _worktree_pelo_caminho(cwd: str, raiz: str):
    """`<raiz>/.claude/worktrees/<nome>` que contém a cwd, se existir e for MESMO uma worktree
    ligada ao repo da raiz (pasta removida, plana ou de outro repo: None => volta para a raiz)."""
    pasta = os.path.join(raiz, SUBPASTA_WORKTREES)
    if not _dentro(cwd, pasta) or cwd == pasta:
        return None
    candidata = os.path.join(pasta, os.path.relpath(cwd, pasta).split(os.sep)[0])
    if not os.path.isdir(candidata) or not _liga_ao_repo_da_raiz(candidata, raiz):
        return None
    return candidata


def _worktree_ligada_do_repo(cwd: str, raiz: str):
    """Raiz da worktree LIGADA (git-dir != common-dir) do mesmo repo da raiz que contém a cwd."""
    linhas = _git(cwd, "rev-parse", "--path-format=absolute",
                  "--git-common-dir", "--git-dir", "--show-toplevel")
    comum_raiz = _git(raiz, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if len(linhas) != 3 or not comum_raiz:
        return None
    comum, git_dir, topo = (_real(x) for x in linhas)
    if comum != _real(comum_raiz[0]) or git_dir == comum:
        return None
    # a própria raiz (ou uma pasta que a contém) nunca é "outra worktree"
    return None if _dentro(raiz, topo) else topo


def pasta_base(cwd: str, raiz: str) -> str:
    """Pasta para a qual o shell deve voltar: a worktree da cwd, ou a raiz."""
    raiz_real, cwd_real = _real(raiz), _real(cwd)
    return (_worktree_pelo_caminho(cwd_real, raiz_real)
            or _worktree_ligada_do_repo(cwd_real, raiz_real)
            or raiz)


def destino_da_volta(cwd: str, raiz: str):
    """Pasta para onde reescrever o comando, ou None se o shell já está na pasta base."""
    if _real(cwd) == _real(raiz):  # caso mais comum: sem chamar git (nem esperar um git travado)
        return None
    base = pasta_base(cwd, raiz)
    return None if _real(cwd) == _real(base) else base
