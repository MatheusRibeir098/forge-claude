#!/usr/bin/env python3
"""PreToolUse (Bash, sessão principal E subagentes): nega todo comando git que GRAVA commit (ou
objeto assinado com a identidade do usuário) em repositório sem identidade git LOCAL
(`user.email` em `git config --local`).

POR QUE EXISTE: há o risco de commits de repositórios pessoais saírem com o e-mail global da
empresa. Quem escolhe o perfil é o usuário (skill `git-profiles`) — o agente não pode cair
silenciosamente na identidade global.

VERBOS COBERTOS (gravam commit/objeto com autor ou committer):
  commit, commit-tree, merge, cherry-pick, revert, am, rebase, pull, stash (push/save/create e
  `git stash` puro), tag anotada/assinada (-a, -s, -u, -m, -F), notes (add/append/edit/copy/
  remove/merge/prune), replay, fast-import, filter-branch, subtree add/merge/pull e
  split/push com --rejoin.
EXCEÇÕES (não gravam nada, ficam liberadas; valem só como FLAG REAL: o valor de `-m`/`-F`/`-s`
`-X`... é ignorado, então `git merge x -m '--ff-only'` nega; flags curtas agrupadas como
`cherry-pick -nx` contam; `--help`/`-h` libera qualquer verbo):
  - commit: --dry-run;
  - merge: --ff-only, --squash, --no-commit, --abort, --quit;
  - cherry-pick/revert: --abort, --quit, -n/--no-commit;
  - rebase: --abort, --quit, --show-current-patch, --edit-todo; am: --abort, --quit,
    --show-current-patch;
  - pull: --ff-only, --squash, --no-commit (mas `pull --rebase`/`-r` grava, então nega);
  - stash: list, show, drop, pop, apply, branch, clear, store;
  - tag: leve (`git tag v1`), -l/--list, -d/--delete, -v/--verify;
  - notes: list, show, get-ref, `merge --abort`.
`--skip` e `--continue` (rebase, cherry-pick, revert, am) NÃO são exceção: seguem a sequência e
gravam os commits restantes; não dá para saber estaticamente se sobrou algum, então nega.

COMO DECIDE, para cada comando git do comando (strings entre aspas são ignoradas: `grep "git
commit"` não é invocação):
  1. repositório alvo, por prioridade: `--git-dir` > `GIT_DIR` (prefixo/`export`) > `--work-tree`
     > `GIT_WORK_TREE` > `git -C <dir>` / `cd <dir>` anterior no mesmo comando encadeado > `cwd`
     do payload. Caminhos relativos resolvem a partir do cwd efetivo (depois do `-C`);
  2. roda `git -C <alvo> config --local user.email`;
  3. e-mail vazio/ausente (exit 1 do git) => NEGA;
  4. não é repo ou diretório inexistente (exit 128 do git) => silêncio, com três exceções
     (F-4): pasta que ainda não existe vale pelo repo do ancestral mais próximo (`mkdir sub && cd sub && git commit`); pasta criada no próprio comando (`mkdir`, `cp -r`,
     `mv`...) fora de repo com e-mail local nega; e repo com caminho dinâmico nega. O git que não
     roda (timeout, binário ausente) => falha fechada (ver abaixo).
VARIÁVEIS: as que o comando define (`R=x;`, `export R=x`, lista literal do `for r in a b`) e as
do ambiente são trocadas pelo valor antes da análise (`variantes_do_comando`, de
`lib/shell_tokens.py`). Caminho de repo que continua com `$VAR`/`$(...)`
(`cd "$(git rev-parse --show-toplevel)"`, `read r`) NEGA pedindo caminho literal.
REPO CRIADO NO COMANDO: `git init`, `git clone` e `git worktree add <dir>`; a worktree nova usa a
config local do repo de ORIGEM, então vale o `user.email` local da origem.
`npm|pnpm|yarn version <nova>` sem `--no-git-tag-version` grava commit e tag: conta como
`git commit` na pasta do pacote (`--prefix`/`-C`/`--cwd`, senão o cwd).
No Bash da sessão principal, se o `volta-pasta-base` vai reescrever o comando para
`cd "<pasta base>" && ...`, a decisão roda também com a pasta base como cwd, e qualquer uma das
duas que nega, nega (`cwds_de_execucao`).
Worktrees compartilham a config do repo principal, então a config local do principal vale.
`env -i`/`env -u X`/`sudo -u x`... antes do `git` são desembrulhados aqui.

IDENTIDADE GRAVADA NO MESMO COMANDO, em repo que já existe: `git config [--local] user.email
<valor não vazio>` antes do commit, no MESMO repo (cwd, `-C`, `cd`, `--git-dir`), conta como
identidade local (só `user.email` é exigido, como no `git init` novo). Só vale se o config roda
sempre que o commit roda: entre os dois só `&&`, `;` ou quebra de linha, sem `||`, `&`, `|`, e
sem `A || config`, nem `A && config; commit` (o `A` pode falhar e pular o config); `--global`,
`--system`, `--file` e `--worktree` não contam; texto com bloco (`if`, `for`, `{ }`) ou subshell
`( )`, e config e commit dentro de `bash -c`, não ganham o crédito (nega como antes).
COMANDO COM BYTE NUL: nega com motivo, antes da análise (o shell corta a palavra no NUL, e
`git comm\\0it` não seria lido como commit).

Identidade explícita no próprio comando conta como identidade: `git -c user.email=x` (valor
vazio não conta), `--config-env=user.email=VAR`, `GIT_CONFIG_COUNT/KEY_n=user.email` com `VALUE_n` não vazio e
`GIT_AUTHOR_EMAIL=x` JUNTO com `GIT_COMMITTER_EMAIL=x` como prefixo — é escolha deliberada, não a
global. Um dos dois sozinho NÃO basta (o outro papel continuaria global: com só
`GIT_COMMITTER_EMAIL` o autor sai com o e-mail global), coerente com `--author`.

VERBO REAL (`lib/git_verbo`): o que decide é o verbo que o git de fato roda. Alias vale venha de
`git -c alias.x=`, de `GIT_CONFIG_*`, da config do repo ou da global (`ci` => `commit`); o alias
com `!` tem o texto reanalisado como comando de shell, e binário do git-core chamado direto
(`/usr/lib/git-core/git-commit`) vale como `git commit`. Verbo desconhecido ou externo
(`git lfs`, `git flow`, `git ci` sem alias: pode ser um `git-<verbo>` que commita) em repo sem
`user.email` local NEGA; a mensagem pede `git config user.email "<email>"` no repo.

XARGS: o repo que `xargs -I{} git -C {} commit` lê do stdin (`-I R`, `-i`, `--replace[=R]`; de
`<<<`, `cat lista |`) é caminho dinâmico e nega, qualquer que seja o cwd do payload.

FÁBRICA, `git` que grava com caminho dinâmico (`$VAR` sem valor, `$(...)`) numa fábrica nega
para todo verbo que grava, não só commit; pathspec (`git add projects/x/a.ts`) ou `GIT_DIR` que
levam arquivo de `projects/<nome>` sem `.git` para o repo da fábrica também negam (ver REPOSITÓRIO
CERTO). `git init` condicional só vale se for estritamente `test -d X/.git || git -C X init` ou
`[ ! -d X/.git ] && git -C X init`, com X igual ao alvo do init (já resolvidos `cd` e `-C`): um
`git rev-parse || git init`, o teste de OUTRA pasta, `;` ou `&&` antes do `init` não cria o
repo de forma garantida, e o próprio `init` que pode ser pulado, num `projects/<nome>` sem
`.git`, é negado.

COMANDO ILEGÍVEL (aspas desbalanceadas): falha FECHADA. Se o texto bruto tem `git ... <verbo>`
e nenhuma identidade explícita, nega com o cwd do payload como alvo.

REPOSITÓRIO CERTO (V-F3c, furo F1): num `projects/<nome>` da fábrica ainda sem `.git` próprio,
o git sobe até o `.git` da FÁBRICA. Todo git que GRAVA no repo (commit, add, rm, mv, reset,
update-ref, config local, tag/branch que cria ou apaga, checkout/switch, merge, rebase, stash,
restore, notes, fetch/pull/push...: `grava_no_repo`) com alvo (`-C`, `--work-tree`, cwd ou `cd`)
dentro de `projects/<nome>` e repo resolvido fora dele é negado, para a raiz e para subagentes.
Exceção: o próprio comando cria o repo antes (`git -C projects/x init && ...`), desde que o
`init` não dependa de um `git ... ||` anterior (`git rev-parse || git init` acha o repo da
fábrica e pula o init). `$VAR` atribuída antes no mesmo comando (`P=...; git -C $P ...`) é
expandida. Fábrica = `projects/` + `templates/prompt.template.md` (`decisao_escrita`).

IDENTIDADE NÃO SE APAGA: `git config [--local|--global] --unset|--unset-all|--remove-section|
--rename-section` de `user.*`/`user` (e `user.email ""`) é negado em qualquer repo, para
qualquer papel. Mudar a identidade é `git config user.email <novo>`.

FALHA FECHADA: payload ilegível ou sem `git` no comando sai em silêncio ANTES da análise; dentro
dela, qualquer exceção vira negação `guarda falhou ao analisar: <erro>` (`lib/saida_hook`). Só
emite `permissionDecision: deny`, com o `hookEventName` do payload; nunca `updatedInput`.

INTEGRAÇÃO: `repo_se_cria_commit(tokens_git, cwd, atribuicoes)` analisa UM comando git; a fonte
dos comandos é `_comandos_git`, que usa `shell_tokens.expande_comandos`: `bash -c`, `sh -c`,
`eval`, `$(...)`, `{ ...; }`, wrappers (`env -i`, `sudo -u`, `nice -n`, `xargs`) e `cd`/`pushd`
já chegam desfeitos, com o cwd estimado e as atribuições `VAR=x` de cada comando.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))

import git_verbo  # noqa: E402
from decisao_escrita import _eh_fabrica, contexto_projeto_da_fabrica  # noqa: E402
from pasta_base import destino_da_volta  # noqa: E402
from saida_hook import comando_do_payload, motivo_de_falha, nega  # noqa: E402
from shell_tokens import (  # noqa: E402
    SUBSTITUICAO, eh_redirecao, expande_comandos, resolve, so_pontuacao, tokeniza,
    variantes_do_comando)


MOTIVO_NUL = (
    "O comando tem um byte NUL (\\x00). O shell corta cada palavra no NUL (`git comm\\0it` roda "
    "`git comm`), então o que esta guarda lê não é o que o git executa, e a identidade git local "
    "não dá para conferir. Reescreva o comando sem o byte NUL."
)


def _carrega_guarda_de_escrita():
    """O `deny-orchestrator-bash-writes.py` (nome com hífen): dele vêm a troca de variáveis do
    comando e os alvos de escrita (pasta criada por `cp -r`/`mv`)."""
    caminho = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "deny-orchestrator-bash-writes.py")
    spec = importlib.util.spec_from_file_location("deny_orchestrator_bash_writes", caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


_ESCRITA = _carrega_guarda_de_escrita()
_DINAMICO = re.compile(r"[$`]|" + SUBSTITUICAO + r"|\{\}")  # `{}`: o valor vem do xargs
_WORKTREE_COM_VALOR = {"-b", "-B", "--reason"}
_GERENCIADORES_COM_VERSAO = {"npm", "pnpm", "yarn"}
_VERSAO_SEM_COMMIT = {"--no-git-tag-version", "--git-tag-version=false", "--help", "-h"}
_PASTA_DO_PACOTE = {"--prefix", "-C", "--dir", "--cwd"}
_VERSAO_COM_VALOR = _PASTA_DO_PACOTE | {"-m", "--message", "--preid", "-w", "--workspace",
                                        "--tag-version-prefix", "--filter"}

_TIMEOUT_SEGUNDOS = 10
# `$(which git)`, crase com `command -v git`... no lugar do nome do programa.
_RE_SUBSTITUICAO = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")
_RESOLVEDORES = {"which", "command", "type", "whence"}
_INIT_COM_VALOR = {"-b", "--initial-branch", "--template", "--separate-git-dir",
                   "--object-format", "--ref-format"}
_CLONE_COM_VALOR = {"-b", "--branch", "-o", "--origin", "--depth", "--template", "--reference",
                    "--reference-if-able", "--separate-git-dir", "-c", "--config", "--filter",
                    "--shallow-since", "--shallow-exclude", "-j", "--jobs", "-u", "--upload-pack",
                    "--server-option", "--bundle-uri", "--ref-format", "--revision"}
_CONFIG_COM_VALOR = {"-f", "--file", "--blob", "--type", "--default", "--comment", "--value"}
_CONFIG_FORA_DO_LOCAL = {"--global", "--system", "-f", "--file", "--blob", "--worktree"}
_PREFIXO_COMMITTER = "GIT_COMMITTER_EMAIL="
_PREFIXO_AUTHOR = "GIT_AUTHOR_EMAIL="
_MAX_ALIAS_ENCADEADO = 8
_RE_ATRIBUICAO = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_VERBOS = (r"commit(?:-tree)?|cherry-pick|revert|merge|rebase|am|pull|stash|tag|notes|replay|"
           r"fast-import|filter-branch|subtree")
_RE_VERBO = re.compile(r"\b(?:" + _VERBOS + r"|version)\b")  # `version`: npm/pnpm/yarn
_RE_GIT_COM_VERBO = re.compile(r"\bgit\b.*?\b(?:" + _VERBOS + r")\b|"
                               r"\b(?:npm|pnpm|yarn)\b.*?\bversion\b")
_RE_IDENTIDADE_NO_TEXTO = re.compile(r"user\.email=\S|GIT_COMMITTER_EMAIL=\S")
_OPCOES_GIT_COM_ARGUMENTO = {"--namespace", "--super-prefix"}

_SEMPRE_CRIAM = {"commit-tree", "replay", "fast-import", "filter-branch"}
_AJUDA = {"--help", "-h"}
_SEM_COMMIT = {  # com qualquer uma destas flags REAIS o verbo não grava commit
    "commit": {"--dry-run"},
    "merge": {"--ff-only", "--squash", "--no-commit", "--abort", "--quit"},
    "cherry-pick": {"--abort", "--quit", "--no-commit", "-n"},
    "revert": {"--abort", "--quit", "--no-commit", "-n"},
    "rebase": {"--abort", "--quit", "--show-current-patch", "--edit-todo"},
    "am": {"--abort", "--quit", "--show-current-patch"},
    "pull": {"--ff-only", "--squash", "--no-commit"},
}
_VALOR_MENSAGEM = {"-m", "-F", "--message", "--file"}
_OPCOES_COM_VALOR = {  # flags cujo valor é o PRÓXIMO argumento (não pode virar flag de exceção)
    "commit": _VALOR_MENSAGEM | {"-C", "-c", "-t", "--author", "--date", "--reuse-message",
                                 "--reedit-message", "--template", "--fixup", "--squash",
                                 "--cleanup"},
    "merge": _VALOR_MENSAGEM | {"-s", "-X", "--strategy", "--strategy-option", "--into-name"},
    "pull": _VALOR_MENSAGEM | {"-s", "-X", "--strategy", "--strategy-option"},
    "cherry-pick": {"-m", "-X", "--mainline", "--strategy", "--strategy-option"},
    "revert": {"-m", "-X", "--mainline", "--strategy", "--strategy-option"},
    "rebase": {"-s", "-X", "-x", "--exec", "--onto", "--strategy", "--strategy-option", "-C"},
    "am": {"-p", "-C", "--directory", "--exclude", "--include", "--whitespace"},
    "tag": _VALOR_MENSAGEM | {"-u", "--local-user"},
    "notes": _VALOR_MENSAGEM | {"--ref", "-C", "-c", "--reuse-message", "--reedit-message"},
    "subtree": _VALOR_MENSAGEM | {"-P", "--prefix", "--onto", "-b", "--branch"},
}
_STASH_SEM_OBJETO = {"list", "show", "drop", "pop", "apply", "branch", "clear", "store"}
_TAG_SEM_OBJETO = {"-l", "--list", "-d", "--delete", "-v", "--verify"}
_TAG_ANOTADA_LONGAS = ("--annotate", "--sign", "--message", "--file", "--local-user")
_TAG_ANOTADA_CURTAS = {"-a", "-s", "-m", "-F", "-u"}
_NOTES_GRAVA = {"add", "append", "edit", "copy", "remove", "merge", "prune"}
_SUBTREE_SEMPRE = {"add", "merge", "pull"}  # split/push só gravam com --rejoin


def _email_nao_vazio(config):
    """`user.email=<valor>` com valor não vazio (`-c user.email=` vazio não é identidade)."""
    chave, _, valor = config.partition("=")
    return chave.lower() == "user.email" and bool(valor.strip())


def _valor_do_ambiente(atribuicoes, prefixo):
    valores = [a[len(prefixo):] for a in atribuicoes if a.startswith(prefixo)]
    return valores[-1].strip() if valores else ""


def _identidade_no_ambiente(atribuicoes):
    """Identidade explícita no ambiente: AUTHOR e COMMITTER_EMAIL não vazios JUNTOS (um só deixa o
    outro papel na identidade global, coerente com `--author`), ou `GIT_CONFIG_KEY_n=user.email`
    com `GIT_CONFIG_VALUE_n` não vazio (igual a `-c user.email=`)."""
    if (_valor_do_ambiente(atribuicoes, _PREFIXO_COMMITTER)
            and _valor_do_ambiente(atribuicoes, _PREFIXO_AUTHOR)):
        return True
    return any(chave.lower() == "user.email" and valor.strip()
               for _, chave, valor in git_verbo.pares_de_config_do_ambiente(atribuicoes))


def _le_invocacao_git(args, cwd, atribuicoes=(), aliases=None, nivel=0):
    """(subcomando, args do subcomando, cwd efetivo, identidade explícita?, git-dir, work-tree)
    de `git [opções globais] sub ...`. git-dir/work-tree: a opção de linha de comando (já
    resolvida a partir do cwd efetivo) ou None. O subcomando já vem com o ALIAS resolvido
    (`lib/git_verbo.py`): `-c alias.X=...`, `GIT_CONFIG_*`, `aliases` (definidos antes no
    comando) e o config do repo; alias de shell (`!cmd`) volta como `git_verbo.SHELL` com o
    texto em `args[0]`."""
    explicita, git_dir, work_tree, i = False, None, None, 0
    aliases = {**(aliases or {}), **git_verbo.aliases_do_ambiente(atribuicoes)}
    while i < len(args):
        a = args[i]
        proximo = args[i + 1] if i + 1 < len(args) else None
        if a == "-C" and proximo is not None:
            cwd, i = resolve(proximo, cwd), i + 2
        elif a == "-c" and proximo is not None:
            explicita = explicita or _email_nao_vazio(proximo)
            chave, _, valor = proximo.partition("=")
            if chave.lower().startswith("alias."):
                aliases[chave[len("alias."):].lower()] = valor
            i += 2
        elif a == "--git-dir" and proximo is not None:
            git_dir, i = resolve(proximo, cwd), i + 2
        elif a == "--work-tree" and proximo is not None:
            work_tree, i = resolve(proximo, cwd), i + 2
        elif a in _OPCOES_GIT_COM_ARGUMENTO and proximo is not None:
            i += 2
        elif a.startswith("--git-dir="):
            git_dir, i = resolve(a.split("=", 1)[1], cwd), i + 1
        elif a.startswith("--work-tree="):
            work_tree, i = resolve(a.split("=", 1)[1], cwd), i + 1
        elif a.startswith("--config-env="):
            explicita = explicita or _email_nao_vazio(a.split("=", 1)[1])
            i += 1
        elif a.startswith("-"):
            i += 1
        else:
            return _com_alias_resolvido(a, args[i + 1:], (cwd, explicita, git_dir, work_tree),
                                        aliases, nivel)
    return None, [], cwd, explicita, git_dir, work_tree


def _com_alias_resolvido(sub, resto, contexto, aliases, nivel):
    """Troca o alias `sub` pelo que ele roda: outro verbo (relido, com as opções globais que o
    alias traga) ou um texto de shell (`git_verbo.SHELL`)."""
    cwd, explicita, git_dir, work_tree = contexto
    valor = git_verbo.valor_do_alias(sub, cwd, aliases) if nivel < _MAX_ALIAS_ENCADEADO else None
    palavras = git_verbo.palavras_do_alias(valor or "")
    if valor is None or not palavras:
        return (sub, resto, *contexto[:1], explicita, git_dir, work_tree)
    if valor.startswith("!"):
        texto = git_verbo.texto_do_alias_de_shell(valor, resto)
        return git_verbo.SHELL, [texto], cwd, explicita, git_dir, work_tree
    sub2, args2, cwd2, explicita2, git_dir2, work_tree2 = _le_invocacao_git(
        palavras + resto, cwd, aliases=aliases, nivel=nivel + 1)
    return (sub2, args2, cwd2, explicita or explicita2, git_dir or git_dir2,
            work_tree or work_tree2)


def _aliases_definidos(comando, cwd_inicial):
    """Aliases que o próprio comando grava antes de usar (`git config alias.ci commit && git ci`):
    todos valem para todos os gits do comando (a ordem exata não importa para negar)."""
    aliases = {}
    for efetivo in expande_comandos(comando, cwd_inicial):
        tokens = _tokens_git(efetivo.argv, comando)
        if not tokens:
            continue
        sub, args, *_ = _le_invocacao_git(tokens[1:], efetivo.cwd or cwd_inicial, nivel=99)
        definido = git_verbo.alias_de_config(args) if sub == "config" else None
        if definido:
            aliases[definido[0]] = definido[1]
    return aliases


def _letras_da_flag_curta(flag, com_valor):
    """Letras de `-nx` como flags (`-n`, `-x`), até a primeira que leva valor. Devolve
    (flags, o valor é o próximo argumento?)."""
    letras, valor_no_proximo = set(), False
    for k, letra in enumerate(flag[1:]):
        if not letra.isalpha():
            break
        letras.add("-" + letra)
        if "-" + letra in com_valor:
            valor_no_proximo = k == len(flag) - 2
            break
    return letras, valor_no_proximo


def _separa_args(sub, args):
    """(flags reais, posicionais) de `git <sub> <args>`: o valor de `-m`/`-F`/`-s`... não vira
    flag nem posicional; flags curtas agrupadas (`-nx`) são expandidas; após `--` é tudo
    posicional."""
    com_valor = _OPCOES_COM_VALOR.get(sub, _VALOR_MENSAGEM)
    flags, posicionais, i = set(), [], 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            posicionais.extend(args[i:])
            break
        if not a.startswith("-") or a == "-":
            posicionais.append(a)
            continue
        flags.add(a)
        if a in com_valor:
            i += 1
        elif not a.startswith("--"):
            letras, valor_no_proximo = _letras_da_flag_curta(a, com_valor)
            flags |= letras
            i += 1 if valor_no_proximo else 0
    return flags, posicionais


def _pull_com_rebase(flags):
    return any(a == "-r" or (a.startswith("--rebase") and a != "--rebase=false") for a in flags)


def _tag_anotada(flags):
    """`git tag` grava objeto (tagger) só quando anotada/assinada; leve, listar e apagar não."""
    if _TAG_SEM_OBJETO & flags:
        return False
    return any(f in _TAG_ANOTADA_CURTAS or f.startswith(_TAG_ANOTADA_LONGAS) for f in flags)


def cria_commit(sub, args):
    """True se `git <sub> <args>` grava commit/objeto com a identidade do usuário."""
    flags, posicionais = _separa_args(sub, args)
    if _AJUDA & flags:
        return False
    acao = posicionais[0] if posicionais else None
    if sub in _SEMPRE_CRIAM:
        return True
    if sub in _SEM_COMMIT:
        if sub == "pull" and _pull_com_rebase(flags):
            return True
        return not _SEM_COMMIT[sub] & flags
    if sub == "stash":
        return acao not in _STASH_SEM_OBJETO
    if sub == "tag":
        return _tag_anotada(flags)
    if sub == "notes":
        return acao in _NOTES_GRAVA and not (acao == "merge" and "--abort" in flags)
    if sub == "subtree":
        return acao in _SUBTREE_SEMPRE or (acao in {"split", "push"} and "--rejoin" in flags)
    return False


def _repo_alvo(cwd, atribuicoes, git_dir, work_tree):
    """Repositório onde o git vai gravar: --git-dir > GIT_DIR > --work-tree > GIT_WORK_TREE > cwd."""
    env = {a.split("=", 1)[0]: a.split("=", 1)[1] for a in atribuicoes}
    for caminho in (git_dir, env.get("GIT_DIR") and resolve(env["GIT_DIR"], cwd),
                    work_tree, env.get("GIT_WORK_TREE") and resolve(env["GIT_WORK_TREE"], cwd)):
        if caminho:
            return caminho
    return cwd


def repo_se_cria_commit(tokens_git, cwd, atribuicoes=(), aliases=None):
    """Repo alvo de UM comando git (tokens a partir de `git`, sem prefixos) se ele grava commit
    sem identidade explícita; senão None. Verbo que não é comando do git nem alias (`git ci`
    sem alias) conta como gravador: pode ser um `git-ci` externo. Esta é a função que a
    integração com a lib chama."""
    sub, args, cwd, explicita, git_dir, work_tree = _le_invocacao_git(
        tokens_git[1:], cwd, atribuicoes, aliases)
    if explicita or _identidade_no_ambiente(atribuicoes) or sub in (None, git_verbo.SHELL):
        return None
    if cria_commit(sub, args) or not git_verbo.eh_comando_do_git(sub):
        return _repo_alvo(cwd, atribuicoes, git_dir, work_tree)
    return None


def _persistentes(comando_efetivo):
    """Atribuições que valem para os comandos seguintes: `VAR=x` solto e `export VAR=x`."""
    argv = comando_efetivo.argv
    if not argv:
        return list(comando_efetivo.atribuicoes)
    if os.path.basename(argv[0]) == "export":
        return [a for a in argv[1:] if _RE_ATRIBUICAO.match(a)]
    return []


def _sem_identidade(atribuicoes):
    """Atribuições sem a identidade (e-mail de autor/committer e `GIT_CONFIG_VALUE_n` de
    `user.email`): o texto aninhado não herda identidade, só o que muda o alvo ou os aliases."""
    indices = {f"GIT_CONFIG_VALUE_{i}=" for i, chave, _ in
               git_verbo.pares_de_config_do_ambiente(atribuicoes) if chave.lower() == "user.email"}
    return [a for a in atribuicoes if not a.startswith((_PREFIXO_COMMITTER, _PREFIXO_AUTHOR))
            and not a.startswith(tuple(indices))]


def _programa_resolvido(conteudo):
    """Programa que `which X`, `command -v X` ou `type -p X` imprime; None se não dá para saber."""
    try:
        argv = tokeniza(conteudo)
    except ValueError:
        return None
    if len(argv) < 2 or argv[0] not in _RESOLVEDORES or not all(
            a.startswith("-") for a in argv[1:-1]):
        return None
    if argv[0] == "command" and not {"-v", "-V"} & set(argv[1:-1]):
        return None
    return os.path.basename(argv[-1])


def _substituicoes_fora_do_git(comando):
    """True só se o texto tem `$(...)`/crase e TODAS resolvem para um programa que não é o git."""
    programas = [_programa_resolvido(m.group(1) if m.group(1) is not None else m.group(2))
                 for m in _RE_SUBSTITUICAO.finditer(comando)]
    return bool(programas) and all(p not in (None, "git") for p in programas)


def _eh_git(programa, comando):
    """`git`, `/usr/bin/git`, ou nome dinâmico: `$(which git)`, crase, `$GIT`. Nome dinâmico que
    não se sabe resolver conta como git (falha fechada); `cria_commit` decide depois pelo verbo."""
    nome = os.path.basename(programa)
    if nome == "git":
        return True
    if SUBSTITUICAO in nome:
        return not _substituicoes_fora_do_git(comando)
    return nome.startswith("$")


def _comandos_git(comando, cwd_inicial):
    """Fonte dos comandos: gera (tokens do git, cwd, atribuições de ambiente em vigor,
    profundidade) para cada `git` que o comando roda, inclusive dentro de `bash -c`/`eval`/
    `$(...)` e de alias de shell (`alias.x=!cmd`). Nome de programa dinâmico (`$(which git)
    commit`) e binário do core (`git-commit`) viram `git` nos tokens.

    `export`/`VAR=x` soltos do texto externo valem para os comandos externos seguintes. Um comando
    aninhado herda deles só o que muda o alvo (`GIT_DIR`...), nunca a identidade: a ordem entre
    o texto externo e o aninhado não é conhecida, e na dúvida a guarda falha fechada."""
    persistentes, aliases = [], _aliases_definidos(comando, cwd_inicial)
    for efetivo in expande_comandos(comando, cwd_inicial):
        if efetivo.profundidade == 0:
            herdadas = persistentes
            persistentes = persistentes + _persistentes(efetivo)
        else:
            herdadas = _sem_identidade(persistentes)
        tokens = _tokens_git(_com_replstr_do_xargs(efetivo), comando)
        if not tokens:
            continue
        atribuicoes = herdadas + list(efetivo.atribuicoes)
        yield tokens, efetivo.cwd, atribuicoes, efetivo.profundidade
        yield from _comandos_do_alias_de_shell(tokens, efetivo, atribuicoes, aliases)


def _comandos_do_alias_de_shell(tokens, efetivo, atribuicoes, aliases):
    """Os gits do texto de um alias de shell (`git ci` com `alias.ci=!git commit`), a menos que o
    próprio git já leve identidade explícita (o `-c user.email` vai junto ao alias)."""
    sub, args, cwd, explicita, *_ = _le_invocacao_git(tokens[1:], efetivo.cwd, atribuicoes, aliases)
    if sub != git_verbo.SHELL or explicita or _identidade_no_ambiente(atribuicoes):
        return
    for interno, cwd_interno, atrib, prof in _comandos_git(args[0], cwd):
        yield interno, cwd_interno, _sem_identidade(atribuicoes) + atrib, efetivo.profundidade + prof + 1


_REPLSTR_PADRAO = "{}"
_ITEM_DESCONHECIDO = "*"  # o que `shell_tokens._itens_do_pipe` usa sem fonte conhecida


def _replstr_do_xargs(segmento):
    """Texto que o `xargs` troca pelo que lê da entrada (`-I X`, `-IX`, `-i`, `--replace[=X]`);
    None se o segmento não usa xargs com replace."""
    if "xargs" not in [os.path.basename(t) for t in segmento]:
        return None
    for k, tok in enumerate(segmento):
        if tok in ("-I", "-J") and k + 1 < len(segmento):
            return segmento[k + 1]
        if tok[:2] in ("-I", "-J") and len(tok) > 2:
            return tok[2:]
        if tok in ("-i", "--replace"):
            return _REPLSTR_PADRAO
        if tok.startswith(("--replace=", "-i")) and len(tok) > 2:
            return tok.split("=", 1)[1] if "=" in tok else tok[2:]
    return None


def _com_replstr_do_xargs(efetivo):
    """`argv` do comando com o texto de replace do `xargs` trocado por valor dinâmico: o repo de
    `xargs -I{} git -C {} commit` vem da entrada e não dá para conferir."""
    replstr = _replstr_do_xargs(efetivo.segmento)
    if not replstr or "xargs" not in efetivo.envoltorios:
        return efetivo.argv
    # `*` é o item que a lib simula quando não sabe o que o xargs lê (`<<<`, `cat lista |`): já
    # entrou no lugar do replstr, e como glob relativo ao cwd deixaria o veredito depender dele.
    return [t.replace(replstr, SUBSTITUICAO).replace(_ITEM_DESCONHECIDO, SUBSTITUICAO)
            for t in efetivo.argv]


def _tokens_git(argv, comando):
    """Os tokens do git que `argv` roda: o próprio git, um binário do git-core chamado direto
    (`/usr/lib/git-core/git-commit` => `git commit`), ou o `git commit` que um
    `npm|pnpm|yarn version` grava; None se não roda git."""
    if not argv:
        return None
    if _eh_git(argv[0], comando):
        return ["git"] + argv[1:]
    verbo = git_verbo.verbo_do_binario(argv[0])
    if verbo:
        return ["git", verbo] + argv[1:]
    return _commit_do_version(argv)


def _commit_do_version(argv):
    """`npm|pnpm|yarn version <nova>` faz commit e tag (yarn v1 também sem a versão, que ele
    pergunta), menos com `--no-git-tag-version`. Devolve o `git commit` equivalente."""
    if os.path.basename(argv[0]) not in _GERENCIADORES_COM_VERSAO:
        return None
    args = argv[1:]
    posicionais = _posicionais(args, _VERSAO_COM_VALOR)
    if posicionais[:1] != ["version"] or _VERSAO_SEM_COMMIT & set(args):
        return None
    if any(a == "--git-tag-version" and b == "false" for a, b in zip(args, args[1:])):
        return None
    if len(posicionais) < 2 and os.path.basename(argv[0]) != "yarn":
        return None  # `npm version` sem a versão só lista
    pasta = next((b for a, b in zip(args, args[1:]) if a in _PASTA_DO_PACOTE), None)
    pasta = pasta or next((a.split("=", 1)[1] for a in args
                           if a.split("=", 1)[0] in _PASTA_DO_PACOTE and "=" in a), None)
    return ["git"] + (["-C", pasta] if pasta else []) + ["commit"]


# --- repositório criado no próprio comando (`git init`/`git clone` e depois commit) -------------

def _posicionais(args, com_valor):
    """Posicionais de `args`, pulando o valor das opções de `com_valor` (`-b main`)."""
    posicionais, i = [], 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            return posicionais + args[i:]
        if not a.startswith("-") or a == "-":
            posicionais.append(a)
        elif a in com_valor:
            i += 1
    return posicionais


def _valores_de_config(args):
    """Valores de `-c X`/`--config X`/`--config=X` (o `git clone -c` grava na config local)."""
    valores = [args[k + 1] for k, a in enumerate(args[:-1]) if a in ("-c", "--config")]
    return valores + [a.split("=", 1)[1] for a in args if a.startswith("--config=")]


def _repo_criado(sub, args, cwd):
    """(pasta do repositório que `git init`/`git clone`/`git worktree add` cria, já sai com
    e-mail local?) ou None. A worktree nova usa a config local do repo de origem (o cwd)."""
    if sub == "init":
        posicionais = _posicionais(args, _INIT_COM_VALOR)
        return resolve(posicionais[0] if posicionais else ".", cwd), False
    if sub == "worktree":
        posicionais = _posicionais(args, _WORKTREE_COM_VALOR)
        if posicionais[:1] != ["add"] or len(posicionais) < 2:
            return None
        return resolve(posicionais[1], cwd), tem_email_local(cwd)
    if sub != "clone":
        return None
    posicionais = _posicionais(args, _CLONE_COM_VALOR)
    if len(posicionais) >= 2:
        destino = posicionais[1]
    else:
        url = posicionais[0].rstrip("/") if posicionais else ""
        destino = re.sub(r"\.git$", "", os.path.basename(url.replace(":", "/"))) or "."
    return resolve(destino, cwd), any(map(_email_nao_vazio, _valores_de_config(args)))


def _grava_email_local(sub, args):
    """True se `git config [set] user.email <valor não vazio>` grava na config LOCAL."""
    if sub != "config" or _CONFIG_FORA_DO_LOCAL & {a.split("=")[0] for a in args}:
        return False
    posicionais = _posicionais(args, _CONFIG_COM_VALOR)
    if posicionais[:1] == ["set"]:
        posicionais = posicionais[1:]
    return len(posicionais) >= 2 and _email_nao_vazio(f"{posicionais[0]}={posicionais[1]}")


def _dentro(caminho, base):
    return caminho == base or caminho.startswith(base.rstrip(os.sep) + os.sep)


def _ja_tem_identidade(pasta):
    """Repositório que já existe na própria pasta (`.git` ali) e tem e-mail local: o `init` só
    o reinicializa, e a identidade fica."""
    return os.path.lexists(os.path.join(pasta, ".git")) and tem_email_local(pasta)


# --- ordem e condicionais no texto externo (nível 0): quem roda antes de quem -------------------

_PALAVRAS_DE_BLOCO = {"if", "then", "else", "elif", "fi", "while", "until", "do", "done", "for",
                      "case", "esac", "select", "function", "{", "}"}


def _segmentos_com_separador(tokens):
    """[(segmento cru, separador que vem antes dele)] do texto externo. Separadores seguidos
    (`)` e `&&`) ficam colados; o primeiro segmento tem separador None."""
    brutos, atual, separador = [], [], None
    for tok in list(tokens) + [";"]:
        if not so_pontuacao(tok) or eh_redirecao(tok):
            atual.append(tok)
            continue
        if atual:
            brutos.append((atual, separador))
            separador = tok
        else:
            separador = tok if separador is None else separador + tok
        atual = []
    return brutos


def _limpa_separador(separador):
    return (separador or "").strip("()") or None


def _cadeia_de_nivel_0(comando, cwd_inicial):
    """([(comando efetivo de nível 0, índice do segmento cru dele ou None se não casou)], separador
    antes de cada segmento cru, o texto tem bloco/subshell?). ValueError se ilegível."""
    brutos = _segmentos_com_separador(tokeniza(comando))
    entradas, ultimo = [], -1
    for efetivo in expande_comandos(comando, cwd_inicial):
        if efetivo.profundidade:
            continue
        segmento = list(efetivo.segmento)
        indice = next((i for i in range(ultimo + 1, len(brutos)) if brutos[i][0] == segmento), None)
        if indice is None and ultimo >= 0 and brutos[ultimo][0] == segmento:
            indice = ultimo  # o mesmo segmento repetido (`for`)
        ultimo = ultimo if indice is None else indice
        entradas.append((efetivo, indice))
    com_bloco = any(seg[0] in _PALAVRAS_DE_BLOCO or sep and ("(" in sep or ")" in sep)
                    for seg, sep in brutos)
    return entradas, [sep for _, sep in brutos], com_bloco


def _posicoes_de_nivel_0(comando, cwd_inicial, comandos):
    """(posição no texto externo de cada git de `comandos` (None: aninhado ou sem casar), separadores,
    o texto tem bloco/subshell?). Os gits de nível 0 de `comandos` vêm na ordem dos comandos
    efetivos de nível 0 que rodam git."""
    vazio = [None] * len(comandos), [], True
    try:
        entradas, separadores, com_bloco = _cadeia_de_nivel_0(comando, cwd_inicial)
    except ValueError:
        return vazio
    indices = iter(i for efetivo, i in entradas
                   if _tokens_git(_com_replstr_do_xargs(efetivo), comando))
    posicoes = [next(indices, None) if prof == 0 else None for _, _, _, prof, _ in comandos]
    return posicoes, separadores, com_bloco


def _config_vale_antes(separadores, k, c):
    """O segmento `k` (config) roda sempre que o `c` (commit) roda? Entre os dois só `&&` ou
    `;`/quebra de linha (`||`, `&` e `|` deixam o commit rodar sem o config); com `;` no meio o
    config tem de abrir a sua lista (nada de `A && config; commit`); e `A || config && commit`
    pula o config e roda o commit."""
    if c <= k:
        return False
    entre = [_limpa_separador(s) for s in separadores[k + 1:c + 1]]
    if any(s not in ("&&", ";") for s in entre):
        return False
    antes = _limpa_separador(separadores[k])
    return antes in ((None, ";", "&&") if all(s == "&&" for s in entre) else (None, ";"))


def _raiz_do_repo(pasta):
    """Diretório git comum (worktrees dividem a config) de `pasta`; None se não é repo."""
    r = subprocess.run(["git", "-C", pasta, "rev-parse", "--path-format=absolute",
                        "--git-common-dir"], capture_output=True, text=True,
                       timeout=_TIMEOUT_SEGUNDOS)
    return os.path.realpath(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None


def _mesmo_repo(a, b):
    """`a` e `b` (alvos de git) são o mesmo repositório? Caminho dinâmico nunca é."""
    if _DINAMICO.search(a) or _DINAMICO.search(b):
        return False
    if os.path.realpath(a) == os.path.realpath(b):
        return True
    raiz = _raiz_do_repo(a)
    return raiz is not None and raiz == _raiz_do_repo(b)


def _alvos(comando, cwd_inicial):
    """Para cada git que grava commit sem identidade explícita: (repo alvo, repo criado no
    próprio comando que o contém ou None, identidade local gravada antes, na mesma sequência?).
    Conta como antes: `git config user.email` anterior no mesmo nível de aninhamento (a ordem
    entre níveis não é conhecida) ou `git clone -c user.email=...`. Em repo que já existe, o
    `git config user.email <valor>` local conta só se for do mesmo repo e certo de rodar antes do
    commit (`_config_vale_antes`); só no texto externo (nível 0) e fora de bloco/subshell."""
    aliases = _aliases_definidos(comando, cwd_inicial)
    comandos = [(tokens, cwd, atribuicoes, prof,
                 _le_invocacao_git(tokens[1:], cwd, atribuicoes, aliases))
                for tokens, cwd, atribuicoes, prof in _comandos_git(comando, cwd_inicial)]
    criados = [c for *_, (sub, args, cwd, *_r) in comandos if (c := _repo_criado(sub, args, cwd))]
    gravados = [(destino, None) for destino, com_email in criados if com_email]
    posicoes, separadores, com_bloco = _posicoes_de_nivel_0(comando, cwd_inicial, comandos)
    configs = []  # (repo alvo, posição no texto) das identidades locais gravadas no nível 0
    for (tokens, cwd, atribuicoes, prof, (sub, args, cwd_efetivo, _, git_dir, work_tree)
         ), posicao in zip(comandos, posicoes):
        if _grava_email_local(sub, args):
            gravados.append((git_dir or cwd_efetivo, prof))
            if posicao is not None:
                configs.append((_repo_alvo(cwd_efetivo, atribuicoes, git_dir, work_tree), posicao))
        repo = repo_se_cria_commit(tokens, cwd, atribuicoes, aliases)
        if repo is None:
            continue
        novo = next((d for d, _ in criados if _dentro(repo, d) and not _ja_tem_identidade(d)), None)
        identidade = novo is not None and any(
            _dentro(pasta, novo) and p in (None, prof) for pasta, p in gravados)
        if novo is None and posicao is not None and not com_bloco and any(
                _config_vale_antes(separadores, k, posicao) and _mesmo_repo(alvo, repo)
                for alvo, k in configs):
            continue
        yield repo, novo, identidade


def _repos_pelo_texto_bruto(comando, cwd):
    """Falha fechada quando o comando não tokeniza (aspas desbalanceadas): se o texto bruto tem
    `git ... <verbo que grava>` e nenhuma identidade explícita, o alvo é o cwd do payload."""
    if _RE_GIT_COM_VERBO.search(comando) and not _RE_IDENTIDADE_NO_TEXTO.search(comando):
        return [cwd]
    return []


def repos_com_commit(comando, cwd_inicial):
    """(diretórios já existentes onde um git que grava commit vai rodar sem identidade
    explícita, repo criado no próprio comando cujo commit sairia sem identidade local ou None)."""
    try:
        tokeniza(comando)
    except ValueError:  # ilegível: `expande_comandos` ignoraria o trecho, então falha fechada
        return _repos_pelo_texto_bruto(comando, cwd_inicial), None
    existentes, criado_sem_identidade = [], None
    for repo, novo, identidade in _alvos_das_variantes(comando, cwd_inicial):
        if novo is None:
            existentes.append(repo)
        elif not identidade and criado_sem_identidade is None:
            criado_sem_identidade = novo
    return existentes, criado_sem_identidade


def _le_email_local(dir_repo):
    """`git -C <dir> config --local user.email` (CompletedProcess). Git que não roda (timeout,
    binário ausente) levanta: a guarda falha fechada em `main`."""
    return subprocess.run(["git", "-C", dir_repo, "config", "--local", "user.email"],
                          capture_output=True, text=True, timeout=_TIMEOUT_SEGUNDOS)


def sem_email_local(dir_repo):
    """True só quando o git confirma um repo SEM user.email local (128, não é repo => False)."""
    r = _le_email_local(dir_repo)
    if r.returncode == 0:
        return not r.stdout.strip()
    return r.returncode == 1 and not r.stdout.strip()  # 1 = chave ausente; 128 = não é repo


def tem_email_local(dir_repo):
    r = _le_email_local(dir_repo)
    return r.returncode == 0 and bool(r.stdout.strip())


def _mensagem_repo_novo(dir_repo):
    return (
        f"O repositório {dir_repo} é criado neste mesmo comando (`git init`/`git clone`) e o "
        "commit que vem depois sairia com a identidade git GLOBAL, porque o repo novo ainda não "
        "tem `user.email` local. Pergunte ao usuário qual perfil usar (skill `git-profiles`) e "
        "grave a identidade local ANTES do commit, na mesma sequência: "
        f"`git -C {dir_repo} init && git -C {dir_repo} config user.name \"<nome>\" && "
        f"git -C {dir_repo} config user.email \"<email>\" && git -C {dir_repo} commit -m ...` "
        "(ou passe `-c user.email=<email>` ao próprio commit). Não use a identidade global por "
        "conta própria."
    )


def _mensagem(dir_repo):
    return (
        f"O repositório {dir_repo} não tem identidade git local (user.email ausente em "
        "`git config --local`). Antes de gravar o commit, pergunte ao usuário qual perfil usar "
        "(skill `git-profiles`) e grave com `git config --local user.name \"<nome>\"` e "
        "`git config --local user.email \"<email>\"`; só então rode o commit. Não use a "
        "identidade global por conta própria."
    )


def cwds_de_execucao(payload, cwd):
    """Pastas onde o comando pode rodar: a cwd do payload e, quando o `volta-pasta-base` vai
    reescrever o Bash da sessão principal para `cd "<destino>" && ...`, também o destino. Sem
    isso, um commit dado de uma pasta fora de repo (ou de outro repo) passava aqui e rodava no
    repo do projeto com a identidade global. Mesmo critério do volta: só Bash, sem `agent_id`,
    com `CLAUDE_PROJECT_DIR`."""
    projeto = os.environ.get("CLAUDE_PROJECT_DIR")
    if payload.get("tool_name") != "Bash" or payload.get("agent_id") or not projeto:
        return [cwd]
    destino = destino_da_volta(cwd, projeto)
    return [cwd] if destino is None else [cwd, os.path.abspath(destino)]


def razao_para_negar(comando, cwd):
    """Motivo da negação com o comando rodando a partir de `cwd`, ou None."""
    existentes, criado = repos_com_commit(comando, cwd)
    if criado:
        return _mensagem_repo_novo(criado)
    return _razao_dos_existentes(existentes, _pastas_criadas(comando, cwd))


# --- F-4: caminho dinâmico, pasta que ainda não existe e pasta criada no comando --------------

def _alvos_das_variantes(comando, cwd_inicial):
    """`_alvos` de cada variante do comando, com as variáveis dele já trocadas pelo valor."""
    achou = False
    for variante in variantes_do_comando(comando, cwd_inicial):
        for alvo in _alvos(variante, cwd_inicial):
            achou = True
            yield alvo
    if not achou:  # `$GIT commit` com GIT indefinido vira só `commit`: o texto como veio segue contando
        yield from _alvos(comando, cwd_inicial)


def _pastas_criadas(comando, cwd_inicial):
    """Pastas que o comando cria ou preenche antes do git: `mkdir` e os alvos de escrita da
    guarda de escrita (`cp -r a b`, `mv`, `rsync`, `tar x -C`...)."""
    criadas = []
    try:
        tokeniza(comando)
    except ValueError:  # ilegível: `repos_com_commit` já falhou fechado pelo texto bruto
        return criadas
    for variante in variantes_do_comando(comando, cwd_inicial):
        for efetivo in expande_comandos(variante, cwd_inicial):
            argv, cwd = efetivo.argv, efetivo.cwd or cwd_inicial
            alvos = _ESCRITA.alvos_do_comando(argv, cwd)
            if argv and os.path.basename(argv[0]) == "mkdir":
                alvos = alvos + [a for a in argv[1:] if not a.startswith("-")]
            criadas += [resolve(a, cwd) for a in alvos if not _DINAMICO.search(a)]
    return criadas


def _ancestral_existente(pasta):
    while pasta != os.path.dirname(pasta) and not os.path.isdir(pasta):
        pasta = os.path.dirname(pasta)
    return pasta


def _sem_identidade_por_vir(repo, criadas):
    """O git ainda não vê repo em `repo` (rc 128): a pasta que não existe vale pelo repo do
    ancestral mais próximo; pasta criada no próprio comando fora de repo com e-mail nega."""
    r = _le_email_local(repo)
    if r is None or r.returncode != 128:
        return False
    ancestral = _ancestral_existente(repo)
    if ancestral != repo and sem_email_local(ancestral):
        return True
    return any(_dentro(repo, c) for c in criadas) and not tem_email_local(ancestral)


def _razao_dos_existentes(existentes, criadas):
    for repo in dict.fromkeys(existentes):
        if _DINAMICO.search(repo):
            return _mensagem_dinamico(repo)
        if sem_email_local(repo) or _sem_identidade_por_vir(repo, criadas):
            return _mensagem(repo)
    return None


def _mensagem_dinamico(dir_repo):
    return (
        f"O commit roda num repositório de caminho dinâmico ({dir_repo}): `$VAR` sem valor no "
        "próprio comando, `read`, ou `$(...)` como `cd \"$(git rev-parse --show-toplevel)\"`. "
        "Não dá para conferir se ele tem identidade git local, e na dúvida o commit sairia com "
        "a identidade GLOBAL. Escreva o caminho do repositório por extenso (`git -C "
        "/caminho/do/repo commit ...`); se o repo ainda não tem `user.email` local, pergunte ao "
        "usuário qual perfil usar (skill `git-profiles`)."
    )


# --- repositório certo: git que grava num projects/<nome> sem .git próprio ----------------------

_GRAVA_NO_REPO = frozenset({
    "add", "rm", "mv", "commit", "commit-tree", "reset", "update-ref", "update-index",
    "symbolic-ref", "checkout", "switch", "restore", "merge", "rebase", "cherry-pick", "revert",
    "am", "pull", "fetch", "push", "clean", "gc", "prune", "repack", "pack-refs", "replace",
    "read-tree", "write-tree", "checkout-index", "filter-branch", "fast-import", "replay",
    "subtree", "maintenance", "sparse-checkout",
})
_SO_LEEM_COM_ACAO = {  # verbo: ações (1º posicional; None = sem ação) que só leem
    "stash": {"list", "show"},
    "notes": {None, "list", "show", "get-ref"},
    "remote": {None, "show", "get-url"},
    "worktree": {"list"},
    "submodule": {None, "status", "summary"},
    "reflog": {None, "show", "exists"},
    "bisect": {"log", "visualize", "view"},
}
_BRANCH_GRAVA = {"-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy", "-f",
                 "--force", "-u", "--set-upstream-to", "--unset-upstream", "--edit-description",
                 "-t", "--track"}
_BRANCH_LISTA = {"-l", "--list", "-a", "--all", "-r", "--remotes", "--contains", "--no-contains",
                 "--merged", "--no-merged", "--points-at", "--show-current", "-v", "--verbose"}
_TAG_SO_LE = {"-l", "--list", "-v", "--verify"}
_CONFIG_FORA_DO_REPO = {"--global", "--system", "-f", "--file", "--blob"}
_CONFIG_LEITURA = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--get-color",
                   "--get-colorbool", "-l", "--list"}
_CONFIG_ESCRITA = {"--unset", "--unset-all", "--add", "--replace-all", "--rename-section",
                   "--remove-section", "-e", "--edit"}
_CONFIG_ACOES_ESCRITA = {"set", "unset", "rename-section", "remove-section", "edit"}
_CONFIG_ACOES_LEITURA = {"get", "list"}
_CONFIG_APAGA = {"--unset", "--unset-all", "--remove-section", "--rename-section",
                 "unset", "remove-section", "rename-section"}
_RE_VARIAVEL = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_RE_GIT = re.compile(r"git", re.IGNORECASE)


def _flags_de_config(args):
    return {a.split("=", 1)[0] for a in args if a.startswith("-")}


def _config_grava_no_repo(args):
    """`git config` que grava na config do repo (local/worktree), não na global nem num arquivo."""
    flags = _flags_de_config(args)
    if flags & _CONFIG_FORA_DO_REPO:
        return False
    posicionais = _posicionais(args, _CONFIG_COM_VALOR)
    acao = posicionais[0] if posicionais else None
    if flags & _CONFIG_ESCRITA or acao in _CONFIG_ACOES_ESCRITA:
        return True
    if flags & _CONFIG_LEITURA or acao in _CONFIG_ACOES_LEITURA:
        return False
    return len(posicionais) >= 2


def grava_no_repo(sub, args):
    """True se `git <sub> <args>` grava no repositório (objetos, refs, índice, config local)."""
    flags, posicionais = _separa_args(sub, args)
    if _AJUDA & flags:
        return False
    if sub == "config":
        return _config_grava_no_repo(args)
    if sub in _GRAVA_NO_REPO:
        return True
    acao = posicionais[0] if posicionais else None
    if sub in _SO_LEEM_COM_ACAO:
        return acao not in _SO_LEEM_COM_ACAO[sub]
    if sub == "branch":
        return bool(flags & _BRANCH_GRAVA) or (bool(posicionais) and not flags & _BRANCH_LISTA)
    if sub == "tag":
        return bool(flags & {"-d", "--delete"}) or (bool(posicionais) and not flags & _TAG_SO_LE)
    return False


def apaga_identidade(sub, args):
    """True para `git config --unset|--unset-all|--remove-section|--rename-section` de
    `user.*`/`user` (também na sintaxe `git config unset ...`) e `user.email ""` (valor vazio)."""
    if sub != "config":
        return False
    flags = _flags_de_config(args)
    posicionais = _posicionais(args, _CONFIG_COM_VALOR)
    acao = posicionais[0] if posicionais[:1] and posicionais[0] in _CONFIG_ACOES_ESCRITA else None
    posicionais = posicionais[1:] if acao else posicionais
    chave = (posicionais[0] if posicionais else "").lower()
    if chave != "user" and not chave.startswith("user."):
        return False
    if flags & _CONFIG_APAGA or acao in _CONFIG_APAGA:
        return True
    return (acao in (None, "set") and chave in ("user.email", "user.name")
            and len(posicionais) >= 2 and not posicionais[1].strip())


def _expande_variaveis(tokens, variaveis):
    """`$VAR`/`${VAR}` atribuídas antes no mesmo comando; as desconhecidas ficam como estão."""
    def troca(m):
        return variaveis.get(m.group(1) or m.group(2), m.group(0))
    return [_RE_VARIAVEL.sub(troca, t) for t in tokens]


_TESTES_DE_PASTA = {"test", "[", "[["}
_SO_TESTAM = _TESTES_DE_PASTA | {"true", "false", ":"}


def _pasta_testada(argv, cwd, negado):
    """`P` (caminho absoluto, a partir do `cwd` do teste) de `test -d P/.git` / `[ -d P/.git ]`
    (`-e` vale igual; `negado`: `test ! -d P/.git`); None se o comando não é exatamente esse
    teste."""
    if not argv or argv[0] not in _TESTES_DE_PASTA:
        return None
    corpo = [t for t in argv[1:] if t not in ("]", "]]")]
    esperados = [["!", "-d"], ["!", "-e"]] if negado else [["-d"], ["-e"]]
    if not corpo or corpo[:-1] not in esperados:
        return None
    alvo = corpo[-1]
    if alvo != ".git" and not alvo.endswith("/.git"):
        return None
    return os.path.realpath(resolve(alvo[:-len(".git")] or ".", cwd))


def _pasta_do_init(argv, cwd):
    """Pasta (caminho absoluto, depois de `-C`/`cd`) do `git [-C P] init [P]`; None se o comando
    não é um `git init`."""
    if not argv or os.path.basename(argv[0]) != "git":
        return None
    sub, resto, cwd_efetivo, *_ = _le_invocacao_git(argv[1:], cwd, nivel=99)
    if sub != "init":
        return None
    posicionais = _posicionais(resto, _INIT_COM_VALOR)
    return os.path.realpath(resolve(posicionais[0] if posicionais else ".", cwd_efetivo))


def _init_condicional(anterior, separador, pasta, cwd_inicial):
    """O `init` pode ser pulado? Só é seguro o `init` incondicional (`;`, início) ou guardado
    pelo teste literal da MESMA pasta (já resolvidos `cd` e `-C`): `test -d P/.git || git init P` e
    `[ ! -d P/.git ] && git init P`. `true || init`, `false && init`, `[ -d P/.git ] && init`,
    `test -d OUTRO/.git || init P` e `<git ...> || init` (o git da esquerda acha o repo da
    fábrica e dá certo) pulam o init. `anterior` é o comando efetivo anterior ou None."""
    separador = _limpa_separador(separador)
    argv = anterior.argv if anterior else None
    cwd = (anterior.cwd if anterior else None) or cwd_inicial
    if separador == "||":
        return _pasta_testada(argv, cwd, negado=False) != pasta
    if separador == "&&" and argv and argv[0] in _SO_TESTAM:
        return _pasta_testada(argv, cwd, negado=True) != pasta
    return separador not in (None, ";", "&", "|", "|&", "&&")  # separador estranho: na dúvida pula


def _inits_pulaveis(comando, cwd_inicial):
    """(segmentos de nível 0 `git ... init` que podem ser pulados (`_init_condicional`), pasta de
    cada um): o furo F1 por `true || git init`, `false && git init`, o teste invertido e o teste de
    outra pasta."""
    try:
        entradas, separadores, _ = _cadeia_de_nivel_0(comando, cwd_inicial)
    except ValueError:
        return []
    pulaveis = []
    for k, (efetivo, indice) in enumerate(entradas):
        pasta = _pasta_do_init(efetivo.argv, efetivo.cwd or cwd_inicial)
        if pasta is None:
            continue
        anterior = entradas[k - 1][0] if k else None
        separador = separadores[indice] if indice is not None else "?"
        if _init_condicional(anterior, separador, pasta, cwd_inicial):
            pulaveis.append((list(efetivo.segmento), pasta))
    return pulaveis


def _projeto_sem_git_proprio(alvo, git_dir):
    """`projects/<nome>` (caminho real) que contém `alvo` quando o repo resolvido não está nele;
    None se o alvo não está num projeto da fábrica ou se o projeto tem repo próprio."""
    contexto = contexto_projeto_da_fabrica(alvo)
    if contexto is None:
        return None
    projeto = contexto[0]
    if git_dir:
        return None if _dentro(os.path.realpath(git_dir), projeto) else projeto
    atual = os.path.realpath(alvo)
    while _dentro(atual, projeto):
        if os.path.lexists(os.path.join(atual, ".git")):
            return None
        atual = os.path.dirname(atual)
    return projeto


def _git_dirs(git_dir, atribuicoes, cwd, cwd_base):
    """Possíveis git-dir do comando: `--git-dir` (já resolvido) ou `GIT_DIR`, que vale contra o cwd
    efetivo e, por cautela, contra o cwd de antes do `-C` (`GIT_DIR=.git git -C projects/x add`);
    [None] se nenhum foi dado."""
    if git_dir:
        return [git_dir]
    env = dict(a.split("=", 1) for a in atribuicoes if "=" in a)
    if not env.get("GIT_DIR"):
        return [None]
    return list(dict.fromkeys(resolve(env["GIT_DIR"], base) for base in (cwd, cwd_base)))


def _alvo_do_work_tree(cwd, atribuicoes, work_tree):
    env = dict(a.split("=", 1) for a in atribuicoes if "=" in a)
    return work_tree or (env.get("GIT_WORK_TREE") and resolve(env["GIT_WORK_TREE"], cwd)) or cwd


def _invocacoes_git(comando, cwd_inicial):
    """(sub, args, cwd efetivo, git-dir, work-tree, atribuições, segmento, profundidade, cwd antes
    do `-C`) de cada git do comando (alias resolvido, binário do core e `npm version` incluídos),
    com as `$VAR` do nível 0 já expandidas."""
    variaveis, persistentes = {}, []
    aliases = _aliases_definidos(comando, cwd_inicial)
    for efetivo in expande_comandos(comando, cwd_inicial):
        if efetivo.profundidade == 0:
            for atribuicao in _persistentes(efetivo):
                nome, _, valor = atribuicao.partition("=")
                variaveis[nome] = _expande_variaveis([valor], variaveis)[0]
            persistentes += _persistentes(efetivo)
        tokens = _tokens_git(_com_replstr_do_xargs(efetivo), comando)
        if not tokens:
            continue
        atribuicoes = persistentes + list(efetivo.atribuicoes)
        tokens = _expande_variaveis(tokens[1:], variaveis)
        sub, args, cwd, _, git_dir, work_tree = _le_invocacao_git(
            tokens, efetivo.cwd, atribuicoes, aliases)
        yield (sub, args, cwd, git_dir, work_tree, atribuicoes, efetivo.segmento,
               efetivo.profundidade, efetivo.cwd)


def _numa_fabrica(caminho):
    """O caminho (só o trecho literal antes de `$`/crase/`$(...)`) está dentro de uma fábrica."""
    achado = _DINAMICO.search(caminho)
    atual = os.path.realpath(caminho[:achado.start()] if achado else caminho)
    while True:
        if _eh_fabrica(atual):
            return True
        pai = os.path.dirname(atual)
        if pai == atual:
            return False
        atual = pai


def _projeto_dos_pathspecs(pathspecs, cwd, alvo, git_dir):
    """`projects/<nome>` sem `.git` que algum pathspec (resolvido contra o cwd) alcança, quando o
    repo efetivo é o da fábrica: `git add projects/novo`, `git -C projects add novo`."""
    if git_dir is None and contexto_projeto_da_fabrica(alvo) and not _projeto_sem_git_proprio(
            alvo, None):
        return None  # o alvo já é um projeto com repo próprio
    for pathspec in pathspecs:
        if pathspec and not pathspec.startswith(":") and not _DINAMICO.search(pathspec):
            projeto = _projeto_sem_git_proprio(resolve(pathspec, cwd), git_dir)
            if projeto:
                return projeto
    return None


def _atingido(sub, args, cwd, git_dir, work_tree, atribuicoes, cwd_base):
    """(projeto sem repo próprio que o git atinge, ou None; caminho dinâmico numa fábrica, ou
    None) de UM git que grava."""
    alvo = _alvo_do_work_tree(cwd, atribuicoes, work_tree)
    dinamicos = [c for c in (alvo, cwd, git_dir) if c and _DINAMICO.search(c)]
    if dinamicos and _numa_fabrica(dinamicos[0]):
        return None, dinamicos[0]
    pathspecs = _separa_args(sub, args)[1]
    for git_dir_possivel in _git_dirs(git_dir, atribuicoes, cwd, cwd_base):
        projeto = (_projeto_sem_git_proprio(alvo, git_dir_possivel)
                   or _projeto_dos_pathspecs(pathspecs, cwd, alvo, git_dir_possivel))
        if projeto:
            return projeto, None
    return None, None


def _projetos_sem_repo(comando, cwd_inicial):
    """(projeto da fábrica onde um git que grava cairia no `.git` da fábrica, caminho dinâmico que
    pode ser esse projeto) na ordem; um dos dois é None. O `git init` do próprio comando antes
    do git que grava conta como repo criado, se for incondicional (`_inits_pulaveis`)."""
    pulaveis, criados = _inits_pulaveis(comando, cwd_inicial), []
    segmentos_pulaveis = [segmento for segmento, _ in pulaveis]
    for sub, args, cwd, git_dir, work_tree, atrib, segmento, prof, cwd_base in _invocacoes_git(
            comando, cwd_inicial):
        criado = _repo_criado(sub, args, cwd) if sub else None
        if criado:
            if not (prof == 0 and segmento in segmentos_pulaveis):
                criados.append(os.path.realpath(criado[0]))
                continue
            projeto = _projeto_sem_git_proprio(criado[0], None)
            if projeto and not any(_dentro(os.path.realpath(criado[0]), c) for c in criados):
                yield projeto, None  # o init que pode ser pulado deixa o projeto sem repo próprio
            continue
        if sub is None or not grava_no_repo(sub, args):
            continue
        projeto, dinamico = _atingido(sub, args, cwd, git_dir, work_tree, atrib, cwd_base)
        if dinamico or (projeto and not any(
                _dentro(os.path.realpath(_alvo_do_work_tree(cwd, atrib, work_tree)), c)
                for c in criados)):
            yield projeto, dinamico


def _mensagem_repo_da_fabrica(projeto):
    nome = f"projects/{os.path.basename(projeto)}"
    return (
        f"{nome} ainda não tem .git próprio: este git gravaria no repositório da FÁBRICA. Rode "
        f"`git -C {nome} init` antes (ou `test -d {nome}/.git || git -C {nome} init`). Nunca "
        "decida pelo `rev-parse`, que acha o repo da fábrica. Se um commit já caiu na fábrica, "
        "pare e reporte ao usuário: não apague a identidade nem refaça o histórico da fábrica "
        "por conta própria."
    )


_MENSAGEM_IDENTIDADE_APAGADA = (
    "A identidade git local (user.*) não se apaga: é ela que protege os commits deste repo da "
    "identidade global. Para trocar de perfil, grave o novo valor com `git config user.email "
    "\"<novo>\"` e `git config user.name \"<novo>\"` (pergunte o perfil ao usuário, skill "
    "`git-profiles`)."
)


def _mensagem_dinamico_na_fabrica(caminho):
    return (
        f"Este git grava no repositório e o caminho dele é dinâmico ({caminho}) dentro de uma "
        "FÁBRICA: não dá para conferir se cai num `projects/<nome>` sem `.git` próprio, e aí o "
        "git gravaria no repo da fábrica. Escreva o caminho por extenso (`git -C "
        "projects/<nome> add ...`), sem `$(...)`, crase nem `$VAR` sem valor no comando."
    )


def razao_repo_certo(comando, cwd):
    """Motivo para negar git que grava num `projects/<nome>` sem `.git` próprio (ou num caminho
    dinâmico dentro de uma fábrica), ou None."""
    try:
        tokeniza(comando)
    except ValueError:  # ilegível: falha fechada pelo cwd do payload
        projeto = _projeto_sem_git_proprio(cwd, None)
        return projeto and _mensagem_repo_da_fabrica(projeto)
    achado = next(_projetos_sem_repo(comando, cwd), None)
    if achado is None:
        return None
    projeto, dinamico = achado
    return _mensagem_dinamico_na_fabrica(dinamico) if dinamico else _mensagem_repo_da_fabrica(projeto)


def razao_identidade_apagada(comando, cwd):
    try:
        tokeniza(comando)
    except ValueError:  # ilegível: `repos_com_commit` cobre pelo texto bruto; aqui não há o que ler
        return None
    for sub, args, *_ in _invocacoes_git(comando, cwd):
        if sub and apaga_identidade(sub, args):
            return _MENSAGEM_IDENTIDADE_APAGADA
    return None


def decide(payload, comando):
    """Primeiro motivo de negação entre as pastas onde o comando pode rodar, ou None."""
    cwd = os.path.abspath(payload.get("cwd") or os.getcwd())
    for pasta in cwds_de_execucao(payload, cwd):
        resolvido = git_verbo.resolve_dinamicos_conhecidos(comando, pasta)
        razao = _razao_das_variantes(resolvido, pasta) or razao_para_negar(resolvido, pasta)
        if razao:
            return razao
    return None


def _razao_das_variantes(comando, pasta):
    """Identidade apagada e repositório certo, a partir do comando com as variáveis dele já
    trocadas pelo valor (`D=projects/x; git -C $D commit`): o caminho dinâmico vale para as
    duas regras, como vale para a identidade local."""
    for variante in variantes_do_comando(comando, pasta):
        razao = razao_identidade_apagada(variante, pasta) or razao_repo_certo(variante, pasta)
        if razao:
            return razao
    return None


def main():
    try:
        payload = json.loads(sys.stdin.read())
    except ValueError:
        return  # payload ilegível: não é chamada a julgar
    if isinstance(payload, dict) and payload.get("tool_name") == "PowerShell":
        return  # LIMITE: só há análise de shell POSIX (PreToolUse só entrega Bash; mesmo silêncio)
    comando = comando_do_payload(payload)
    if comando is not None and "\x00" in comando:
        nega(payload, MOTIVO_NUL)
        return
    if comando is None or not (_RE_GIT.search(comando) or _RE_VERBO.search(comando)):
        return
    try:
        razao = decide(payload, comando)
    except Exception as erro:  # noqa: BLE001 — falha fechada: análise que quebra nega
        razao = motivo_de_falha(erro)
    if razao:
        nega(payload, razao)


if __name__ == "__main__":
    main()
