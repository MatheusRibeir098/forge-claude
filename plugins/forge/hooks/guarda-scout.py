#!/usr/bin/env python3
"""PreToolUse (Bash|Write|Edit|MultiEdit|NotebookEdit): o scout só lê.

POR QUE EXISTE: o `forge:scout` "vai olhar e conta, não escreve nada" (`agents/scout.md`), mas
tem Bash. O `deny-orchestrator-bash-writes.py` libera qualquer payload com `agent_id`, então
sem este hook o scout podia gravar, apagar, commitar ou instalar pacote pelo shell.

QUANDO ATIVA: papel `scout` do Forge pela regra única de `lib/papeis.py` (`scout`,
`forge:scout`, `plugin:forge:scout`, `forge-scout`) ou qualquer `*:scout` de outro plugin, sem
diferenciar maiúsculas: aqui o papel RESTRINGE, e errar para o lado de restringir é o seguro.
LIMITE: `tool_name: "PowerShell"` (PreSkillShellCommand) sai em silêncio: a guarda só analisa
shell POSIX, e esta máquina não tem pwsh para validar uma análise de PowerShell. Qualquer outro papel (dev, tester, a raiz) => exit 0 calado.

O QUE NEGA (em cada comando efetivo de `lib/shell_tokens.expande_comandos`, com `bash -c`,
`eval`, `$(...)`, heredoc, `find -exec` e xargs já desdobrados):
  - qualquer alvo de escrita (os mesmos do `deny-orchestrator-bash-writes.py`, sem a exceção
    de pastas geradas, mais mkdir/rmdir/chmod/chown/chgrp/mktemp) fora das bases livres:
    `/dev/null` (e stdout/stderr/tty/fd), `/tmp/**` e `$CLAUDE_JOB_DIR/tmp/**` (só o job
    atual, pela variável; sem ela, só o /tmp). Mesmo nessas bases, alvo dentro de projeto
    (ele ou um ancestral existente tem `.git` ou `.forge`) nega. A conta é feita sobre o
    `realpath`. Alvo com variável na pasta (`$OUT`, `$HOME/x`) não se resolve: nega;
  - git que muda estado (add, commit, push, reset, checkout, stash sem list/show, tag sem -l,
    branch -d/-m, config com escrita, worktree add/remove, clone/init fora do /tmp...), exceto
    quando o repositório (`-C`, `--work-tree` ou o cwd) está numa base livre. Como repositório
    existente tem `.git`, na prática só sobra `clone`/`init` em pasta nova do /tmp ou do tmp
    do job; mexer no clone depois (checkout, commit) já é escrita em projeto e nega;
  - instalação de pacotes (npm/pnpm/yarn/bun install|add, pip install, uv add, cargo add...);
  - interpretador com código inline que grava (`python -c "open(x,'w')"`, `node -e
    "writeFileSync(...)"`, heredoc para o interpretador);
  - escrita remota: git push, gh mutante (pr create/merge, api -X POST ou com -f), aws com
    verbo mutante (create-/put-/delete-/invoke, s3 cp para s3://), curl/wget com corpo ou
    método de escrita, cdk deploy, terraform apply, docker push, kubectl apply/delete;
  - Write, Edit, MultiEdit e NotebookEdit, se o runtime os entregar ao scout.

FALHA FECHADA PARA O SCOUT: comando ilegível (aspas desbalanceadas) ou exceção interna => deny
pedindo para reescrever o comando de forma simples. Outros papéis e payload ilegível => exit 0
calado. Só emite `permissionDecision: deny`; nunca `updatedInput`.
"""
import importlib.util
import json
import os
import re
import sys

sys.dont_write_bytecode = True
_HOOKS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HOOKS, "lib"))

from decisao_escrita import alias_de_proc, dispositivo_livre  # noqa: E402
from interpretador_inline import motivo_interpretador as _motivo_interpretador  # noqa: E402
from papeis import papel_do_forge  # noqa: E402
from saida_hook import motivo_de_falha, nega  # noqa: E402
from shell_tokens import (  # noqa: E402
    _FLAG_SHELL_C, _SHELLS, SUBSTITUICAO, _extrai_substituicoes, _heredocs, expande_comandos, resolve,
    sem_redirecoes, separa_opcoes, tokeniza,
)


def _carrega_bash_writes():
    caminho = os.path.join(_HOOKS, "deny-orchestrator-bash-writes.py")
    spec = importlib.util.spec_from_file_location("deny_orchestrator_bash_writes", caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


_BW = _carrega_bash_writes()

FERRAMENTAS_DE_ESCRITA = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
# O Monitor roda `tool_input.command` no shell como o Bash: mesma análise.
FERRAMENTAS_DE_SHELL = frozenset({"Bash", "Monitor"})
_MARCAS_DE_PROJETO = (".git", ".forge")


def _f(texto):
    return frozenset(texto.split())


# Allowlist de leitura do scout: o verbo que não está aqui (nem em `_GIT_COM_FORMA`) é negado.
_GIT_LEITURA = _f(
    "status log show diff blame grep ls-files ls-tree ls-remote rev-parse rev-list cat-file "
    "describe shortlog for-each-ref name-rev merge-base count-objects fsck version help "
    "show-ref diff-tree diff-index diff-files check-ignore check-attr whatchanged show-branch "
    "cherry range-diff verify-commit verify-tag var")
# Só leitura na forma listada (`_GIT_LEITURAS`, branch/tag listando, config com --get/--list).
_GIT_COM_FORMA = _f("stash worktree remote notes submodule sparse-checkout branch tag")
_GIT_OPCOES_PERIGOSAS = _f("--open-files-in-pager --lost-found --upload-pack --receive-pack --exec")
# `-c`/`--config-env` com chave que executa comando ou grava (alias, fsmonitor, pager, ssh...).
_GIT_CONFIG_PERIGOSA = re.compile(
    r"^(alias\.|core\.(fsmonitor|sshcommand|pager|editor|hookspath|askpass|gitproxy)|diff\.|"
    r"credential\.|gpg\.|filter\.|merge\.|pager\.|sequence\.|uploadpack\.|receive\.|"
    r"protocol\.|url\.|include|http\.|ssh\.|difftool\.|mergetool\.|man\.|web\.|browser\.)",
    re.I)
_GIT_ENV_EXECUTA = _f("GIT_EXTERNAL_DIFF GIT_SSH GIT_SSH_COMMAND GIT_PAGER GIT_EDITOR "
                      "GIT_SEQUENCE_EDITOR GIT_ASKPASS GIT_PROXY_COMMAND GIT_EXEC_PATH")
# Subcomando que só lê na forma listada ("" = sem posicional): `git stash list`, `git remote`.
_GIT_LEITURAS = {
    "stash": _f("list show"), "worktree": _f("list"), "remote": {"", "show", "get-url"},
    "notes": {"", "list", "show"}, "submodule": {"", "status", "summary"},
    "sparse-checkout": _f("list"), "reflog": {"", "show", "exists"},
}
_GIT_BRANCH_ESCRITA = _f(
    "-d -D -m -M -c -C --delete --move --copy --set-upstream-to -u --unset-upstream "
    "--edit-description -f --force")
_GIT_BRANCH_LISTAGEM = _f("-l --list -a --all -r --remotes --contains --no-contains --merged "
                          "--no-merged --points-at --show-current -v -vv")
_GIT_TAG_LISTAGEM = _f("-l --list -n --contains --no-contains --points-at --merged --no-merged "
                       "--sort --column -v --verify")
_GIT_CONFIG_LEITURA = _f("--get --get-all --get-regexp --get-urlmatch --list -l")
_GIT_CONFIG_ESCRITA = _f("set unset edit rename-section remove-section")
_GIT_CONFIG_FLAG_ESCRITA = ("--unset", "--add", "--replace-all", "--edit", "--rename-section",
                            "--remove-section")
_PACOTES = {
    "npm": _f("install i add uninstall remove update ci link publish init"),
    "pnpm": _f("install i add remove rm update up link publish init create"),
    "yarn": _f("install add remove upgrade link publish init create"),
    "bun": _f("install i add remove update link publish init create"),
    "pip": _f("install uninstall"),
    "pipx": _f("install uninstall upgrade"),
    "uv": _f("add remove sync lock init pip-install pip-uninstall pip-sync pip-compile "
             "tool-install tool-upgrade tool-uninstall"),
    "poetry": _f("add remove install update init"), "go": _f("get install"),
    "cargo": _f("add remove install update init new"), "gem": _f("install uninstall update"),
    "apt": _f("install remove purge upgrade update"),
    "apt-get": _f("install remove purge upgrade update"),
    "brew": _f("install uninstall remove upgrade update"),
}
_GIT_OPCOES_COM_VALOR = _f("--format --sort --points-at --contains --no-contains --merged "
                           "--no-merged --column -m --message -F --file")
_TAR_CRIA = _f("-c --create -r --append -u --update --delete")
_METODOS_MUTANTES = _f("POST PUT PATCH DELETE")
_GH_COM_VALOR = _f(
    "-R --repo -X --method -f -F --field --raw-field --input -H --header -q --jq -t --template "
    "--hostname -p --preview -b --body -T --title -B --base --head -L --limit -s --state -a "
    "--assignee -l --label -m --milestone -w --workflow -r --ref --cache")
_GH_CAMPOS = _f("-f -F --field --raw-field --input")
# Allowlist de leitura do `gh`: o que não está aqui (`pr checkout`, `alias`, `extension`,
# `codespace`, `repo clone` sem destino livre...) é negado. `api` e `repo clone` têm regra própria.
_GH_LEITURA = {
    "pr": _f("view diff list checks status"), "issue": _f("view list status"),
    "run": _f("list view watch"), "repo": _f("view list"), "release": _f("view list"),
    "workflow": _f("list view"), "label": _f("list"), "gist": _f("view list"),
    "cache": _f("list"), "ruleset": _f("view list"), "secret": _f("list"),
    "variable": _f("list"), "auth": _f("status"),
}
_AWS_FLAGS_GLOBAIS = _f("--debug --no-verify-ssl --no-paginate --no-cli-pager --no-sign-request "
                        "--cli-auto-prompt --no-cli-auto-prompt")
# Allowlist de leitura: o verbo precisa começar assim. `export-` fica de fora de propósito:
# `dynamodb export-table-to-point-in-time` e `ec2 export-image` gravam em S3.
_AWS_LEITURA = (
    "describe-", "get-", "list-", "head-", "query", "scan", "filter-", "lookup-", "tail",
    "simulate-", "select-", "search-", "batch-get-", "test-", "validate-", "estimate-",
    "preview-")
_AWS_EXPLICITO = frozenset({
    ("logs", "start-query"), ("logs", "stop-query"), ("athena", "start-query-execution"),
    ("sts", "assume-role"), ("configure", "get"), ("configure", "list"),
    ("configure", "list-profiles")})
# Verbos de leitura que gravam o corpo num arquivo local (último argumento).
_AWS_GET_COM_ARQUIVO = frozenset({("s3api", "get-object"), ("apigateway", "get-export"),
                                  ("apigateway", "get-sdk")})
_AWS_S3_COM_VALOR = _f(
    "--exclude --include --acl --storage-class --region --profile --sse --sse-kms-key-id "
    "--content-type --cache-control --expires --metadata --grants --endpoint-url --output "
    "--query --expected-size --page-size")
_HTTPIE = frozenset({"http", "https", "xh", "xhs"})
_HTTPIE_COM_VALOR = _f(
    "-a --auth -A --auth-type -o --output --session --session-read-only -p --print -P "
    "--history-print --pretty --style -s --verify --ssl --cert --cert-key --cert-key-pass "
    "--timeout --proxy --max-redirects --max-headers --default-scheme --format-options "
    "--response-charset --response-mime --boundary --raw --bearer --http-version --follow-redirects")
_METODOS_HTTP = _f("GET HEAD OPTIONS TRACE CONNECT POST PUT PATCH DELETE")
# Item de dado do httpie/xh: `a=b`, `a:=1`, `a=@f`, `a@f`, `@f` (`a==b` é query e `H:v` header).
_ITEM_DE_DADO = re.compile(r"^[^=:@\s]*(:=|=(?!=)|@)")
_SCP_COM_VALOR = _f("-P -i -F -o -S -c -l -J -D -X")
_CURL_CORPO = _f("-d -F --form --form-string --json -T --upload-file")
_WGET_CORPO = _f("--post-data --post-file --body-data --body-file")
# Ferramenta: ações que mudam algo fora da máquina (deploy, publicação, cluster).
_REMOTO_MUTANTE = {
    "cdk": _f("deploy destroy bootstrap"), "terraform": _f("apply destroy import taint untaint"),
    "tofu": _f("apply destroy import taint untaint"), "docker": _f("push login logout"),
    "podman": _f("push login logout"),
    "npm": _f("login adduser add-user logout"), "pnpm": _f("login logout"),
    "yarn": _f("login logout"), "helm": _f("install upgrade uninstall rollback"),
    "kubectl": _f("apply delete create patch replace scale edit label annotate set"),
    "sam": _f("deploy delete"), "serverless": _f("deploy remove"), "sls": _f("deploy remove"),
}
ILEGIVEL = "comando ilegível"
_PYTHON = re.compile(r"^python[\d.]*$")
_PIP = re.compile(r"^pip[\d.]*$")


def eh_scout(payload):
    """Scout do Forge (`lib/papeis.py`, inclui `forge-scout`) ou `*:scout` de outro plugin."""
    tipo = payload.get("agent_type")
    if not isinstance(tipo, str):
        return False
    return papel_do_forge(tipo) == "scout" or tipo.strip().lower().rpartition(":")[2] == "scout"


# --- alvos livres --------------------------------------------------------------------------

def _dentro(caminho, base):
    return caminho == base or caminho.startswith(base.rstrip(os.sep) + os.sep)


def _bases_livres():
    """/tmp e, se `CLAUDE_JOB_DIR` vier absoluto, o tmp do job ATUAL (nunca o de outro job)."""
    bases = [os.path.realpath("/tmp")]
    job = os.environ.get("CLAUDE_JOB_DIR")
    if job and os.path.isabs(job):
        bases.append(os.path.realpath(os.path.join(job, "tmp")))
    return bases


def _dentro_de_projeto(real, base):
    """True se `real` ou um ancestral existente dele, até `base` inclusive, tem `.git` ou
    `.forge`: uma fábrica ou um clone posto no /tmp continua sendo projeto."""
    atual = real
    while True:
        if any(os.path.lexists(os.path.join(atual, marca)) for marca in _MARCAS_DE_PROJETO):
            return True
        if atual == base or os.path.dirname(atual) == atual:
            return False
        atual = os.path.dirname(atual)


def _resolve_local(caminho, cwd):
    """`resolve` que trata `/proc/<pid|self>/cwd/x` como relativo ao cwd (`alias_de_proc`)."""
    return alias_de_proc(resolve(caminho, cwd), cwd)


def _em_base_livre(absoluto):
    """Dentro de /tmp ou do tmp do job atual (só pela base; `.git` aqui não conta)."""
    real = os.path.realpath(absoluto)
    return not absoluto.startswith("/proc/") and any(_dentro(real, b) for b in _bases_livres())


def caminho_livre(absoluto):
    """True se o scout pode gravar ali: /dev/null & cia., ou /tmp/** e o tmp do job atual
    fora de qualquer projeto e fora da pasta de estado dos hooks (`forge/` sob XDG ou /tmp). `realpath` antes da conta: `..` e symlink não escapam."""
    if dispositivo_livre(absoluto):
        return True
    if absoluto.startswith("/proc/"):  # /proc/self/cwd, /proc/self/root: atalho para fora da base
        return False
    # O estado dos hooks (pendente, tester-em-andamento) nunca é livre: sem XDG_RUNTIME_DIR ele
    # cai em <TMPDIR|/tmp>/forge, dentro da base livre (L-8).
    if _BW._toca_estado(absoluto):
        return False
    real = os.path.realpath(absoluto)
    base = next((b for b in _bases_livres() if _dentro(real, b)), None)
    return base is not None and not _dentro_de_projeto(real, base)


def _alvo_livre(alvo, cwd):
    caminho = _BW._caminho_avaliavel(alvo) if alvo else None
    return caminho is not None and caminho_livre(_resolve_local(caminho, cwd))


# --- alvos que só o scout conta ---------------------------------------------------------------

def _alvos_mktemp(args):
    posicionais, valores = separa_opcoes(args, _f("-p --suffix"))
    if "-u" in valores or "--dry-run" in valores:
        return []
    no_tmp = "-t" in valores or "--tmpdir" in valores or "-p" in valores or not posicionais
    pasta = valores.get("-p") or valores.get("--tmpdir") or (
        os.environ.get("TMPDIR") or "/tmp" if no_tmp else "")
    return [os.path.join(pasta, posicionais[0] if posicionais else "tmp.X")]


def _awk_grava_em_variavel(programa):
    """`print ... > alvo` com alvo fora de aspas (`> $2`, `> f`), fora de aspas e parênteses.
    Alvo entre aspas já é avaliado pelo `deny-orchestrator-bash-writes.py`."""
    for achado in re.finditer(r"\bprintf?\b", programa):
        resto, profundidade, aspa = programa[achado.end():], 0, ""
        for i, char in enumerate(resto):
            if aspa:
                aspa = "" if char == aspa else aspa
            elif char in "'\"":
                aspa = char
            elif char in "()":
                profundidade += 1 if char == "(" else -1
            elif char in ";}\n":
                break
            elif char == ">" and profundidade <= 0:
                return not resto[i:].lstrip(">").lstrip().startswith('"')
    return False


def _alvos_tar_cria(args):
    """Arquivo criado por `tar c/r/u` (sem `-f` ou `-f -` vai para o stdout)."""
    if args and not args[0].startswith("-"):
        args = ["-" + args[0]] + args[1:]
    _, valores = separa_opcoes(args, _BW._COM_VALOR_TAR)
    arquivo = valores.get("-f") or valores.get("--file") or "-"
    return [arquivo] if _TAR_CRIA & valores.keys() and arquivo != "-" else []


def _alvos_extras(argv):
    """mkdir/rmdir, chmod/chown/chgrp, mktemp, `tar c` e `print > $var` no awk."""
    nome, args = os.path.basename(argv[0]), argv[1:]
    if nome in ("tar", "bsdtar", "gtar"):
        return _alvos_tar_cria(args)
    if nome in ("awk", "gawk", "mawk", "nawk"):
        return ["$AWK"] if any(_awk_grava_em_variavel(a) for a in args) else []
    if nome in _HTTPIE:
        valores = separa_opcoes(args, _HTTPIE_COM_VALOR)[1]
        saida = valores.get("-o") or valores.get("--output")
        baixa = {"-d", "--download"} & valores.keys()
        return [saida] if saida else ["$DOWNLOAD"] if baixa else []
    if nome == "scp":
        posicionais = separa_opcoes(args, _SCP_COM_VALOR)[0]
        local = len(posicionais) >= 2 and not _BW._REMOTO.match(posicionais[-1])
        return posicionais[-1:] if local else []
    if nome in ("mkdir", "rmdir"):
        return separa_opcoes(args, _f("-m --mode -Z --context"))[0]
    if nome in ("chmod", "chown", "chgrp"):
        posicionais, valores = separa_opcoes(args, _f("--reference"))
        return posicionais if "--reference" in valores else posicionais[1:]
    return _alvos_mktemp(args) if nome == "mktemp" else []


# --- git ---------------------------------------------------------------------------------------

def _globais_do_git(args):
    """([(opção global, valor)], índice do subcomando). `-C x`, `-Cx`, `-c k=v`, `-ck=v`,
    `--git-dir=x`, `--git-dir x`."""
    globais, i = [], 0
    while i < len(args) and args[i].startswith("-"):
        atual, i = args[i], i + 1
        if re.match(r"-[Cc].", atual):
            nome, valor = atual[:2], atual[2:]
            globais.append((nome, valor))
            continue
        nome, igual, valor = atual.partition("=")
        if nome in _BW._GIT_GLOBAIS_COM_VALOR and not igual and i < len(args):
            valor, i = args[i], i + 1
        globais.append((nome, valor))
    return globais, i


def _git_fora_da_base(valor, cwd):
    return not _em_base_livre(_resolve_local(valor, cwd))


def _motivo_ambiente_git(globais, atribuicoes, cwd):
    """Opção global ou `VAR=x` que redireciona o repositório para fora do tmp ou faz o git
    executar comando (alias, fsmonitor, pager, ssh, diff externo...)."""
    pasta = cwd
    for nome, valor in globais:
        if nome == "-C":
            pasta = _resolve_local(valor, pasta)
        elif nome in ("-c", "--config-env") and _GIT_CONFIG_PERIGOSA.match(valor.strip()):
            return f"`git {nome} {valor}` (alias ou config que executa comando)"
        elif nome in ("--git-dir", "--work-tree") and _git_fora_da_base(valor, pasta):
            return f"`git {nome}={valor}` aponta para fora do tmp"
    for atribuicao in atribuicoes:
        nome, _, valor = atribuicao.partition("=")
        if nome in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR") and _git_fora_da_base(valor, cwd):
            return f"`{nome}={valor}` aponta para fora do tmp"
        if nome in _GIT_ENV_EXECUTA or nome.startswith(("GIT_TRACE", "GIT_CONFIG")):
            return f"`{nome}=` no git (executa comando ou grava arquivo)"
    return None


def _destino_de_clone_ou_init(sub, posicionais, pasta):
    if sub == "init":
        return _resolve_local(posicionais[0] if posicionais else ".", pasta)
    if len(posicionais) >= 2:
        return _resolve_local(posicionais[1], pasta)
    url = posicionais[0].rstrip("/") if posicionais else ""
    return _resolve_local(
        re.sub(r"\.git$", "", os.path.basename(url.replace(":", "/"))) or ".", pasta)


def _git_escreve(sub, rest):
    """Subcomandos com forma de listagem (`branch`, `tag`, `remote`, `stash`...): True se a
    forma usada grava."""
    posicionais = separa_opcoes(rest, _GIT_OPCOES_COM_VALOR)[0]
    primeiro = posicionais[0] if posicionais else ""
    opcoes = {a.split("=")[0] for a in rest if a.startswith("-")}
    if sub in _GIT_LEITURAS:
        return primeiro not in _GIT_LEITURAS[sub]
    if sub == "branch":
        return bool(_GIT_BRANCH_ESCRITA & opcoes) or bool(
            posicionais and not _GIT_BRANCH_LISTAGEM & opcoes)
    if sub == "tag":
        return bool(rest) and not (_GIT_TAG_LISTAGEM & opcoes or any(
            a.startswith("-n") for a in opcoes))
    return True


def _git_config_le(rest):
    posicionais = separa_opcoes(rest, _GIT_OPCOES_COM_VALOR)[0]
    opcoes = {a.split("=")[0] for a in rest if a.startswith("-")}
    if "-e" in opcoes or any(o.startswith(_GIT_CONFIG_FLAG_ESCRITA) for o in opcoes) or (
            posicionais and posicionais[0] in _GIT_CONFIG_ESCRITA):
        return False
    return bool(_GIT_CONFIG_LEITURA & opcoes) or len(posicionais) == 1  # `config chave` lê


def _git_so_le(sub, rest):
    """Allowlist de leitura: o que não está aqui é negado (inclui alias e plumbing que grava)."""
    opcoes = {a.split("=")[0] for a in rest if a.startswith("-")}
    if _GIT_OPCOES_PERIGOSAS & opcoes or (sub == "grep" and any(a.startswith("-O") for a in rest)):
        return False
    if sub in _GIT_LEITURA or sub == "":
        return True
    primeiro = next((a for a in rest if not a.startswith("-")), "")
    if sub == "reflog":
        return primeiro not in ("expire", "delete")
    if sub == "config":
        return _git_config_le(rest)
    return sub in _GIT_COM_FORMA and not _git_escreve(sub, rest)


def _motivo_git(args, cwd, atribuicoes=()):
    globais, i = _globais_do_git(args)
    sub, rest = (args[i] if i < len(args) else ""), args[i + 1:]
    motivo = _motivo_ambiente_git(globais, atribuicoes, cwd)
    if motivo:
        return motivo
    if sub in ("clone", "init", "fetch") and _GIT_OPCOES_PERIGOSAS & {
            a.split("=")[0] for a in rest if a.startswith("-")}:
        return f"`git {sub}` com opção que executa comando"
    if sub == "fetch":
        return None
    if sub in ("clone", "init"):
        pasta = next((_resolve_local(v, cwd) for n, v in reversed(globais) if n == "-C"), cwd)
        posicionais = separa_opcoes(rest, _f("-b --branch -o --origin --depth --template "
                                             "--reference --separate-git-dir -c --config"))[0]
        destino = _destino_de_clone_ou_init(sub, posicionais, pasta)
        return None if caminho_livre(destino) else f"`git {sub}` em {destino}"
    if _git_so_le(sub, rest):
        return None
    return f"`git {sub}` (fora da allowlist de leitura do scout: muda estado, alias ou plumbing)"


# --- pacotes e interpretadores -----------------------------------------------------------------

def _motivo_pacote(nome, args):
    if _PYTHON.match(nome) and args[:2] == ["-m", "pip"]:
        nome, args = "pip", args[2:]
    if _PIP.match(nome):  # pip3, pip3.12
        nome = "pip"
    acoes = _PACOTES.get(nome)
    if acoes is None:
        return None
    posicionais = [a for a in args if not a.startswith("-")]
    acao = "-".join(posicionais[:2]) if posicionais[:1] in (["pip"], ["tool"]) else (
        posicionais or [""])[0]
    if acao in acoes or (nome == "yarn" and not posicionais):
        return f"`{nome} {acao}`".rstrip() + " (instala ou altera dependências)"
    return None


# --- decisão -----------------------------------------------------------------------------------

# --- escrita remota ----------------------------------------------------------------------------

_GH_CAMPO_COM_VALOR = _f("-f -F --field --raw-field")
_STRING_GRAPHQL = re.compile(r'"(?:\\.|[^"\\])*"')
_COMENTARIO_GRAPHQL = re.compile(r"#[^\n]*")
_MUTATION = re.compile(r"\bmutation\b")


def _valores_de_campo_gh(args):
    """Valores de `-f`/`-F`/`--field`/`--raw-field` (`-f x`, `-fx`, `--field=x`), na ordem."""
    valores = []
    for i, arg in enumerate(args):
        if arg in _GH_CAMPO_COM_VALOR:
            valores += args[i + 1:i + 2]
        elif re.match(r"-[fF].", arg):
            valores.append(arg[2:])
        elif arg.startswith(("--field=", "--raw-field=")):
            valores.append(arg.partition("=")[2])
    return valores


def _graphql_so_consulta(args):
    """`gh api graphql` só lê se o texto da query é visível e não tem `mutation`. Query vinda de
    arquivo (`query=@f`, `--input`) ou de variável do shell (`query=$Q`) não se lê: nega.
    `-f`, `-F` e `--paginate` sozinhos não fazem a chamada virar escrita."""
    if "--input" in args or any(a.startswith("--input=") for a in args):
        return False
    consultas = [v.partition("=")[2] for v in _valores_de_campo_gh(args) if v.startswith("query=")]
    if any(c.startswith(("@", "$", "`")) for c in consultas):
        return False
    for consulta in consultas:
        limpa = _COMENTARIO_GRAPHQL.sub(" ", _STRING_GRAPHQL.sub('""', consulta))
        if _MUTATION.search(limpa):
            return False
    return True


def _motivo_gh_api(args, posicionais, valores):
    metodo = (valores.get("-X") or valores.get("--method") or "").upper()
    graphql = posicionais[1:2] == ["graphql"]
    if graphql and not metodo:
        return None if _graphql_so_consulta(args) else "`gh api graphql` com mutation ou query ilegível (escrita remota)"
    com_corpo = bool(_GH_CAMPOS & valores.keys()) and metodo not in ("GET", "HEAD")
    if metodo in _METODOS_MUTANTES or com_corpo:
        return f"`gh api` {metodo or 'POST'} (escrita remota)"
    return None


def _motivo_gh_clone(args, cwd):
    """`gh repo clone repo destino [-- flags do git]`: só com destino livre, como o `git clone`."""
    corte = args.index("--") if "--" in args else len(args)
    antes, flags_do_git = args[:corte], args[corte + 1:]
    if _GIT_OPCOES_PERIGOSAS & {a.split("=")[0] for a in flags_do_git}:
        return "`gh repo clone` com opção do git que executa comando"
    posicionais = separa_opcoes(antes, _GH_COM_VALOR)[0]  # [repo, clone, <repo>, <destino>]
    destino = posicionais[3] if len(posicionais) >= 4 else None
    if destino is None or not caminho_livre(_resolve_local(destino, cwd)):
        return f"`gh repo clone` sem destino livre ({destino or 'cwd'}): escrita fora do tmp"
    return None


def _motivo_gh(args, cwd):
    posicionais, valores = separa_opcoes(args, _GH_COM_VALOR)
    objeto, acao = (posicionais + ["", ""])[:2]
    if objeto == "api":
        return _motivo_gh_api(args, posicionais, valores)
    if objeto in ("", "help", "search", "version"):
        return None
    if objeto == "browse":
        return None if {"-n", "--no-browser"} & set(args) else "`gh browse` abre o navegador"
    if (objeto, acao) == ("repo", "clone"):
        return _motivo_gh_clone(args, cwd)
    if acao in _GH_LEITURA.get(objeto, ()):
        return None
    return f"`gh {objeto} {acao}`".rstrip() + " (fora da allowlist de leitura do gh)"


def _partes_do_aws(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 1 if args[i] in _AWS_FLAGS_GLOBAIS or "=" in args[i] else 2
    servico, acao = (args[i:i + 2] + ["", ""])[:2]
    return servico, acao, args[i + 2:]


def _motivo_aws_s3(acao, resto, cwd):
    posicionais = separa_opcoes(resto, _AWS_S3_COM_VALOR)[0]
    destino = posicionais[-1] if len(posicionais) >= 2 else ""
    if acao in ("ls", "presign", "help"):
        return None
    if acao not in ("cp", "sync") or destino.startswith("s3://"):
        return f"`aws s3 {acao}` (escrita remota)"
    if destino not in ("", "-") and not _alvo_livre(destino, cwd):
        return f"escrita em {destino}"
    return None


def _aws_le(servico, acao):
    if servico in ("", "help", "version"):
        return True
    if servico == "configure":
        return (servico, acao) in _AWS_EXPLICITO
    return acao in ("help", "wait") or acao.startswith(_AWS_LEITURA) or (
        servico, acao) in _AWS_EXPLICITO


_ATHENA_LEITURA = _f("SELECT WITH SHOW DESCRIBE DESC EXPLAIN VALUES")
_EXPLAIN_ANALYZE = re.compile(r"explain\s+analyze\b", re.I)
# `EXPLAIN ANALYZE [VERBOSE] [(opções)] SELECT|WITH ...`: o ANALYZE executa a instrução.
_EXPLAIN_ANALYZE_DE_CONSULTA = re.compile(
    r"explain\s+analyze\s+(?:verbose\s+)?(?:\([^)]*\)\s*)?\(*\s*(?:select|with)\b", re.I)
_COMENTARIO_SQL = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)


def _query_string_do_athena(resto):
    for i, arg in enumerate(resto):
        if arg == "--query-string":
            return resto[i + 1] if i + 1 < len(resto) else None
        if arg.startswith("--query-string="):
            return arg.partition("=")[2]
    return None


def _motivo_athena(resto):
    """`start-query-execution` roda SQL qualquer (DROP, INSERT, CTAS): só libera consulta que
    começa (sem espaço e comentário) com SELECT/WITH/SHOW/DESCRIBE/DESC/EXPLAIN/VALUES e não
    encadeia outro comando com `;`."""
    consulta = _query_string_do_athena(resto)
    if consulta is None or consulta.startswith("file://"):
        return "`aws athena start-query-execution` sem `--query-string` legível (a query pode gravar)"
    limpa = _COMENTARIO_SQL.sub(" ", consulta).strip().rstrip(";").strip()
    palavra = limpa.split(None, 1)[0].upper() if limpa else ""
    if palavra not in _ATHENA_LEITURA or ";" in limpa:
        return "`aws athena start-query-execution` com query que não é só leitura (DDL, INSERT, CTAS ou várias)"
    if _EXPLAIN_ANALYZE.match(limpa) and not _EXPLAIN_ANALYZE_DE_CONSULTA.match(limpa):
        return "`aws athena` com EXPLAIN ANALYZE de instrução que não é SELECT/WITH (ela executa)"
    return None


def _motivo_aws(args, cwd):
    servico, acao, resto = _partes_do_aws(args)
    if servico == "s3":
        return _motivo_aws_s3(acao, resto, cwd)
    if not _aws_le(servico, acao):
        return f"`aws {servico} {acao}` (fora da allowlist de leitura: escrita remota ou local)"
    if (servico, acao) == ("athena", "start-query-execution"):
        return _motivo_athena(resto)
    if (servico, acao) in _AWS_GET_COM_ARQUIVO and not (
            resto and _alvo_livre(resto[-1], cwd)):
        return f"`aws {servico} {acao}` grava o corpo fora do tmp"
    return None


def _motivo_http(nome, args):
    """curl/wget com método de escrita ou corpo (`-d`, `--data*`, `-F`, `-T`, `--post-data`)."""
    if nome == "curl":
        valores = separa_opcoes(args, _BW._COM_VALOR_CURL)[1]
        metodo = (valores.get("-X") or valores.get("--request") or "").upper()
        corpo = any(o in _CURL_CORPO or o.startswith("--data") for o in valores)
        corpo = corpo and not {"-G", "--get"} & valores.keys()
    else:
        valores = separa_opcoes(args, _BW._COM_VALOR_WGET | _WGET_CORPO | {"--method"})[1]
        metodo = (valores.get("--method") or "").upper()
        corpo = bool(_WGET_CORPO & valores.keys())
    if metodo in _METODOS_MUTANTES or corpo:
        return f"`{nome}` com {metodo or 'corpo'} (escrita remota)"
    return None


def _motivo_httpie(nome, args):
    """httpie/xh com método de escrita (qualquer caixa) ou item de dado. GET fica livre."""
    posicionais, valores = separa_opcoes(args, _HTTPIE_COM_VALOR)
    if "--raw" in valores:
        return f"`{nome}` com corpo (--raw) (escrita remota)"
    metodo = ""
    if posicionais and posicionais[0].upper() in _METODOS_HTTP:
        metodo, posicionais = posicionais[0].upper(), posicionais[1:]
    if metodo in _METODOS_MUTANTES:
        return f"`{nome}` {metodo} (escrita remota)"
    if any(_ITEM_DE_DADO.match(item) for item in posicionais[1:]):
        return f"`{nome}` com item de dado (escrita remota)"
    return None


def _motivo_copia_remota(nome, args):
    """scp/rsync com destino remoto e sftp (sessão interativa com `put`)."""
    if nome == "sftp":
        return "`sftp` (escrita remota)"
    com_valor = _SCP_COM_VALOR if nome == "scp" else _BW._COM_VALOR_RSYNC
    posicionais = separa_opcoes(args, com_valor)[0]
    if len(posicionais) >= 2 and (_BW._REMOTO.match(posicionais[-1])
                                  or "://" in posicionais[-1]):
        return f"`{nome}` com destino remoto {posicionais[-1]} (escrita remota)"
    return None


def _motivo_remoto(nome, args, cwd):
    if nome == "gh":
        return _motivo_gh(args, cwd)
    if nome == "aws":
        return _motivo_aws(args, cwd)
    if nome in ("curl", "wget"):
        return _motivo_http(nome, args)
    if nome in _HTTPIE:
        return _motivo_httpie(nome, args)
    if nome in ("scp", "rsync", "sftp"):
        return _motivo_copia_remota(nome, args)
    mutantes = _REMOTO_MUTANTE.get(nome, ())
    acao = next((p for p in separa_opcoes(args, frozenset())[0][:2] if p in mutantes), None)
    return f"`{nome} {acao}` (escrita remota)" if acao else None


def _legivel(comando):
    """False se o shell externo não tokeniza (aspas desbalanceadas)."""
    try:
        tokeniza(_extrai_substituicoes(_heredocs(comando)[1])[0])
        return True
    except ValueError:
        return False


# --- script rodado em 2 passos (`bash /tmp/x.sh`, `/tmp/x.sh`, `source x`) ---------------------

LIMITE_SCRIPT = 256 * 1024
_NIVEL_MAXIMO_DE_SCRIPT = 3
_SHELL_COM_VALOR = _f("-o -O --rcfile --init-file")
_STDIN = frozenset({"/dev/stdin", "-", "/dev/fd/0", "/proc/self/fd/0"})


def _script_de_shell(args, cwd):
    """Arquivo que `bash [opções] arquivo` roda; None com `-c`, `-s`, `-` ou sem arquivo."""
    if any(_FLAG_SHELL_C.match(a) for a in args):
        return None
    i = 0
    while i < len(args):
        a, i = args[i], i + 1
        if a == "-s":
            return None
        if a in _SHELL_COM_VALOR:
            i += 1
        elif a in _STDIN or not a.startswith(("-", "+")):
            return None if a in _STDIN else _resolve_local(a, cwd)
    return None


def _script_do_comando(argv, cwd):
    """Caminho do script que o comando executa, ou None. `bash arquivo` é sempre analisado (sem
    ler, nega); `source` e execução direta só quando o arquivo existe (direta: só no tmp)."""
    nome, args = os.path.basename(argv[0]), argv[1:]
    if nome in _SHELLS:
        return _script_de_shell(args, cwd)
    if nome in ("source", ".") and args:
        caminho = _resolve_local(args[0], cwd)
    elif "/" in argv[0]:
        caminho = _resolve_local(argv[0], cwd)
        if not _em_base_livre(caminho):
            return None
    else:
        return None
    return caminho if os.path.isfile(caminho) else None


def _shebang_fora_do_shell(texto):
    """True se a primeira linha é `#!` de interpretador que não é shell: script Python e afins
    são limite documentado (heurística do código inline, não garantia)."""
    if not texto.startswith("#!"):
        return False
    partes = texto[2:].split("\n", 1)[0].split()
    if partes and os.path.basename(partes[0]) == "env":
        partes = [p for p in partes[1:] if not p.startswith("-")]
    return bool(partes) and os.path.basename(partes[0]) not in _SHELLS


def _motivo_script(caminho, cwd, nivel):
    """Lê o script (até 256 KB) e o analisa como comando; sem ler, nega."""
    if nivel >= _NIVEL_MAXIMO_DE_SCRIPT:
        return f"script {caminho} aninhado demais para analisar"
    try:
        with open(caminho, "rb") as arquivo:
            bruto = arquivo.read(LIMITE_SCRIPT + 1)
    except OSError:
        return f"script {caminho} não pôde ser lido para análise"
    if len(bruto) > LIMITE_SCRIPT:
        return f"script {caminho} maior que {LIMITE_SCRIPT // 1024} KB: não analisável"
    if b"\0" in bruto[:8192]:
        return f"{caminho} é binário: não analisável"
    texto = bruto.decode("utf-8", "replace")
    if _shebang_fora_do_shell(texto):
        return None
    motivo = ILEGIVEL if not _legivel(texto) else motivo_bash(texto, cwd, 0, nivel + 1)
    if motivo == ILEGIVEL:
        return f"script {caminho} ilegível para a análise"
    return f"script {caminho}: {motivo}" if motivo else None


def _motivo_do_comando(efetivo, texto, cwd, nivel=0):
    cwd = efetivo.cwd or cwd
    alvos = sem_redirecoes(efetivo.segmento)[1]
    if efetivo.argv:
        alvos += _BW.alvos_do_comando(efetivo.argv, cwd, poupa_gerados=False)
        alvos += _alvos_extras(efetivo.argv)
    for alvo in alvos:
        if not _alvo_livre(alvo, cwd):
            return f"escrita em {alvo}"
    if not efetivo.argv:
        return None
    nome, args = os.path.basename(efetivo.argv[0]), efetivo.argv[1:]
    caminho = _script_do_comando(efetivo.argv, cwd)
    if caminho:
        return _motivo_script(caminho, cwd, nivel + 1)
    if nome == "git":
        return _motivo_git(args, cwd, efetivo.atribuicoes)
    return (_motivo_pacote(nome, args) or _motivo_remoto(nome, args, cwd)
            or _motivo_interpretador(nome, args, texto))


# --- shell alimentado por arquivo ou saída de outro comando ----------------------------------
# `bash < f`, `cat f | bash`, `eval "$(cat f)"`, `source <(cat f)`, `xargs -a f sh -c`: o script
# vem de um arquivo, que se lê e analisa como `bash f`. Saída de curl/ssh/outro comando não é
# literal: nega.

_LEITORES_LITERAIS = _f("echo printf")
_SHELLS_E_FONTE = _SHELLS | {"source", "."}
_MAXIMO_DE_ARQUIVOS = 8


def _arquivos_lidos(segmento, argv):
    """Arquivos que o comando lê por `< f` e, se for `cat`, por argumento."""
    arquivos = [segmento[i + 1] for i, t in enumerate(segmento[:-1]) if t == "<"]
    if os.path.basename(argv[0]) == "cat":
        arquivos += [a for a in argv[1:] if not a.startswith("-") or a == "-"]
    return [a for a in arquivos if a != "-"]


def _motivo_arquivos(arquivos, cwd, nivel):
    if len(arquivos) > _MAXIMO_DE_ARQUIVOS:
        return "arquivos demais lidos como script"
    for arquivo in arquivos:
        if SUBSTITUICAO in arquivo or re.search(r"[$`]", arquivo):
            return f"script em {arquivo}: caminho não literal"
        motivo = _motivo_script(_resolve_local(arquivo, cwd), cwd, nivel + 1)
        if motivo:
            return motivo
    return None


def _le_script_do_stdin(efetivo, cwd):
    """True se o shell (ou `source /dev/stdin`) lê os comandos do stdin, sem `-c` nem arquivo."""
    nome, args = os.path.basename(efetivo.argv[0]), efetivo.argv[1:]
    if nome in _SHELLS:
        return not any(_FLAG_SHELL_C.match(a) for a in args) and (
            _script_de_shell(args, cwd) is None)
    return nome in ("source", ".") and bool(args) and args[0] in _STDIN


def _consome_substituicao(argv):
    """True se o texto que o shell vai rodar é só `$(...)`/`<(...)`: `eval "$(x)"`, `bash -c
    "$(x)"`, `source <(x)`."""
    nome, args = os.path.basename(argv[0]), argv[1:]
    if nome in ("source", "."):
        return bool(args) and args[0].startswith(SUBSTITUICAO)
    if nome == "eval":
        return " ".join(args).strip().startswith(SUBSTITUICAO)
    if nome in _SHELLS:
        for k, arg in enumerate(args[:-1]):
            if _FLAG_SHELL_C.match(arg):
                return args[k + 1].strip().startswith(SUBSTITUICAO)
    return False


def _internos(efetivos, i):
    """Comandos de dentro do `$(...)` do efetivo `i` (os seguintes, de profundidade maior)."""
    base = efetivos[i].profundidade
    internos = []
    for e in efetivos[i + 1:]:
        if e.profundidade <= base:
            break
        if e.argv != [SUBSTITUICAO] and e.segmento != [SUBSTITUICAO]:
            internos.append(e)
    return internos


def _motivo_fonte(fonte, cwd, nivel):
    """Comando que gera o texto que o shell executa: `cat f` lê-se; echo/printf são literais."""
    nome = os.path.basename((fonte.argv or fonte.segmento)[0])  # argv vazio: `ssh host cmd`
    if not fonte.argv:
        return f"shell executando a saída de `{nome}` (conteúdo remoto, não analisável)"
    if nome in _LEITORES_LITERAIS:
        return None
    if nome == "cat":
        return _motivo_arquivos(_arquivos_lidos(fonte.segmento, fonte.argv), cwd, nivel)
    return f"shell executando a saída de `{nome}` (conteúdo não literal, não analisável)"


def _motivo_shell_alimentado(efetivos, i, cwd, nivel):
    efetivo = efetivos[i]
    if not efetivo.argv:
        return None
    if "xargs" in efetivo.envoltorios and os.path.basename(efetivo.argv[0]) in _SHELLS:
        seg = efetivo.segmento
        arquivos = [seg[k + 1] for k, t in enumerate(seg[:-1]) if t in ("-a", "--arg-file")]
        return _motivo_arquivos(arquivos, cwd, nivel)
    if _le_script_do_stdin(efetivo, cwd):
        arquivos = _arquivos_lidos(efetivo.segmento, efetivo.argv)
        anterior = efetivos[i - 1] if i and efetivos[i - 1].profundidade == efetivo.profundidade \
            and efetivos[i - 1].segmento else None
        if arquivos or anterior is None or "<<" in efetivo.segmento or "<<<" in efetivo.segmento:
            return _motivo_arquivos(arquivos, cwd, nivel)
        return _motivo_fonte(anterior, cwd, nivel)
    if _consome_substituicao(efetivo.argv):
        return next(filter(None, (_motivo_fonte(f, cwd, nivel) for f in _internos(efetivos, i))), None)
    return None


def _shell_lendo_stdin(argv):
    return bool(argv) and os.path.basename(argv[0]) in _SHELLS and not any(
        _FLAG_SHELL_C.match(a) for a in argv[1:])


def motivo_bash(comando, cwd, profundidade=0, nivel=0):
    """Por que o comando do scout escreve, ou None se ele só lê."""
    efetivos = expande_comandos(comando, cwd)
    for i, efetivo in enumerate(efetivos):
        motivo = (_motivo_do_comando(efetivo, comando, cwd, nivel)
                  or _motivo_shell_alimentado(efetivos, i, cwd, nivel))
        if motivo:
            return motivo
    if profundidade >= 2 or not any(_shell_lendo_stdin(e.argv) for e in efetivos):
        return None
    # `$(sh <<EOF ... EOF)`: o corpo do heredoc dentro de `$()` não chega ao shell interno.
    corpos = [corpo for _, corpo in _heredocs(comando)[0]]
    return next(filter(None, (motivo_bash(c, cwd, profundidade + 1, nivel) for c in corpos)), None)


def decide(payload):
    """Motivo do deny para o payload, ou None (não é scout, ou é só leitura)."""
    if not eh_scout(payload):
        return None
    ferramenta = payload.get("tool_name")
    if ferramenta in FERRAMENTAS_DE_ESCRITA:
        return f"a ferramenta {ferramenta}"
    comando = (payload.get("tool_input") or {}).get("command")
    if ferramenta not in FERRAMENTAS_DE_SHELL or not isinstance(comando, str) or not comando.strip():
        return None
    cwd = payload.get("cwd")
    cwd = os.path.abspath(cwd) if isinstance(cwd, str) and cwd else os.getcwd()
    return motivo_bash(comando, cwd) if _legivel(comando) else ILEGIVEL


def _mensagem(motivo):
    if motivo == ILEGIVEL:
        return ("O scout só lê, e este comando não pôde ser analisado. Reescreva-o de forma "
                "simples: um comando de leitura por vez, sem aspas desbalanceadas nem shell "
                "aninhado.")
    return (f"O scout só lê: {motivo} foi barrado. Reporte o achado no retorno em vez de "
            "alterar; escrever é papel do dev (só /tmp e a pasta tmp do job atual são livres, "
            "e fora de qualquer repositório ou projeto).")


def main():
    try:
        payload = json.loads(sys.stdin.read())
    except ValueError:
        return  # payload ilegível: não é chamada a julgar
    if not (isinstance(payload, dict) and eh_scout(payload)):
        return  # outros papéis seguem livres
    try:
        motivo = decide(payload)
    except Exception as erro:  # noqa: BLE001 — falha fechada: análise que quebra nega
        nega(payload, motivo_de_falha(erro))
        return
    if motivo is not None:
        nega(payload, _mensagem(motivo))

if __name__ == "__main__":
    main()
