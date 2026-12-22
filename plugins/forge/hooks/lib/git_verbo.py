"""Verbo REAL de um `git <verbo>`: o que o git de fato roda depois de aliases e binários do core.

A guarda de identidade decide pelo verbo (`commit` grava, `status` não). Sem resolver, `git ci`
(com `alias.ci=commit`) e `/usr/lib/git-core/git-commit` passavam sem olhar a identidade.

- `valor_do_alias`: alias de `-c alias.X=...`, de `GIT_CONFIG_COUNT/KEY_n/VALUE_n`, definido antes
  no próprio comando (`git config alias.X ...`) ou do repo alvo/global (`git -C <alvo> config
  --get alias.X`, timeout curto). Alias nunca sobrescreve comando do git (o git ignora);
- `verbo_do_binario`: `git-<verbo>` (core) chamado direto vira `git <verbo>`;
- `eh_comando_do_git`: o verbo existe no git? Verbo que não resolve é "desconhecido";
- `resolve_dinamicos_conhecidos`: `$PWD`, `$(pwd)` e `$(git rev-parse --show-toplevel)` valem o
  que valem contra o cwd do payload (só antes de qualquer `cd`).
"""
import functools
import os
import re
import shlex
import subprocess

SHELL = "!"  # "verbo" devolvido por alias de shell (`alias.x=!cmd`): o texto vai em args[0]
TIMEOUT_SEGUNDOS = 5
_PREFIXO_ALIAS = "alias."
_COMUNS = frozenset({
    "add", "am", "branch", "checkout", "cherry-pick", "clone", "commit", "config", "diff",
    "fetch", "init", "log", "merge", "mv", "pull", "push", "rebase", "reset", "restore", "revert",
    "rm", "show", "stash", "status", "switch", "tag", "worktree", "remote", "rev-parse", "notes",
    "commit-tree", "replay", "fast-import", "filter-branch", "subtree", "blame", "grep",
})
_RE_BINARIO = re.compile(r"^git-([a-z][a-z0-9-]*)$")
_RE_INDICE = re.compile(r"^GIT_CONFIG_(KEY|VALUE)_(\d+)=(.*)$", re.DOTALL)
_RE_DINAMICO_CONHECIDO = re.compile(
    r"(?P<pwd>\$\{PWD\}|\$PWD\b|\$\(\s*pwd\s*\)|`\s*pwd\s*`)|"
    r"(?P<topo>\$\(\s*git\s+rev-parse\s+--show-toplevel\s*\)|"
    r"`\s*git\s+rev-parse\s+--show-toplevel\s*`)")
_RE_CD = re.compile(r"\b(?:cd|pushd|popd)\b")
_RE_CAMINHO_SEGURO = re.compile(r"^[\w./@%+=:,-]+$")


@functools.lru_cache(maxsize=1)
def _comandos_do_git():
    r = subprocess.run(["git", "--list-cmds=builtins,main"], capture_output=True, text=True,
                       timeout=TIMEOUT_SEGUNDOS)
    if r.returncode != 0:
        raise RuntimeError(f"git --list-cmds falhou (rc={r.returncode})")
    return frozenset(r.stdout.split())


def eh_comando_do_git(verbo):
    """True se `git <verbo>` é um comando do próprio git (builtin ou do git-core)."""
    return verbo in _COMUNS or verbo in _comandos_do_git()


def verbo_do_binario(programa):
    """`git-commit`, `/usr/lib/git-core/git-commit`, `$(git --exec-path)/git-commit` => `commit`
    (só comando do git); outro programa => None."""
    achado = _RE_BINARIO.match(os.path.basename(programa))
    return achado.group(1) if achado and eh_comando_do_git(achado.group(1)) else None


def pares_de_config_do_ambiente(atribuicoes):
    """[(indice, chave, valor)] de `GIT_CONFIG_COUNT=n` + `GIT_CONFIG_KEY_i`/`VALUE_i`, i < n."""
    mapa = {}
    for atribuicao in atribuicoes:
        achado = _RE_INDICE.match(atribuicao)
        if achado:
            mapa[(achado.group(1), int(achado.group(2)))] = achado.group(3)
    contagem = next((a.split("=", 1)[1] for a in reversed(list(atribuicoes))
                     if a.startswith("GIT_CONFIG_COUNT=")), "")
    if not contagem.strip().isdigit():
        return []
    return [(i, mapa[("KEY", i)], mapa.get(("VALUE", i), ""))
            for i in range(int(contagem)) if ("KEY", i) in mapa]


def aliases_do_ambiente(atribuicoes):
    return {chave[len(_PREFIXO_ALIAS):].lower(): valor
            for _, chave, valor in pares_de_config_do_ambiente(atribuicoes)
            if chave.lower().startswith(_PREFIXO_ALIAS)}


def alias_de_config(args):
    """(nome, valor) de `git config [set] alias.X <valor>` (args já sem o `config`); senão None."""
    posicionais = [a for a in args if not a.startswith("-")]
    if posicionais[:1] == ["set"]:
        posicionais = posicionais[1:]
    if len(posicionais) >= 2 and posicionais[0].lower().startswith(_PREFIXO_ALIAS):
        return posicionais[0][len(_PREFIXO_ALIAS):].lower(), posicionais[1]
    return None


def _alias_do_repo(verbo, cwd):
    """Valor de `alias.<verbo>` no repo de `cwd` (+ global/system); None se não há. Git que não
    roda (timeout, binário ausente) levanta: a guarda falha fechada."""
    r = subprocess.run(["git", "-C", cwd, "config", "--get", _PREFIXO_ALIAS + verbo],
                       capture_output=True, text=True, timeout=TIMEOUT_SEGUNDOS)
    if r.returncode == 0:
        return r.stdout.rstrip("\n") or None
    if r.returncode in (1, 128):  # 1 = sem alias; 128 = pasta que não é repo, chave inválida
        return None
    raise RuntimeError(f"git config --get alias.{verbo} falhou (rc={r.returncode})")


def valor_do_alias(verbo, cwd, aliases):
    """Valor do alias `verbo` (das fontes do comando em `aliases`, depois do repo); None se o
    verbo é comando do git (o git ignora alias com esse nome) ou não é alias."""
    if eh_comando_do_git(verbo):
        return None
    chave = verbo.lower()
    return aliases[chave] if aliases.get(chave) else _alias_do_repo(verbo, cwd)


def palavras_do_alias(valor):
    try:
        return shlex.split(valor)
    except ValueError:
        return valor.split()


def texto_do_alias_de_shell(valor, args):
    """`alias.x=!cmd` roda `cmd "$@"`: o texto de shell com os argumentos já anexados."""
    return valor[1:] + "".join(" " + shlex.quote(a) for a in args)


def _toplevel(cwd):
    r = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True,
                       text=True, timeout=TIMEOUT_SEGUNDOS)
    return r.stdout.strip() if r.returncode == 0 else None


def resolve_dinamicos_conhecidos(comando, cwd):
    """Troca `$PWD`, `$(pwd)` e `$(git rev-parse --show-toplevel)` pelo valor contra `cwd`, mas só
    quando nenhum `cd`/`pushd`/`popd` de comando ANTERIOR pode ter mudado o valor."""
    def troca(achado):
        antes = re.split(r"[;&|\n]", comando[:achado.start()])[:-1]
        if _RE_CD.search(" ".join(antes)):
            return achado.group(0)
        valor = cwd if achado.group("pwd") else _toplevel(cwd)
        return valor if valor and _RE_CAMINHO_SEGURO.match(valor) else achado.group(0)
    return _RE_DINAMICO_CONHECIDO.sub(troca, comando)
