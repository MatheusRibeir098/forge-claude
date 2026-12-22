#!/usr/bin/env python3
"""PreToolUse (Bash): barra escrita de código de produto do orquestrador feita por Bash.

POR QUE EXISTE: o `deny-orchestrator-code-edits.sh` barra Write|Edit|MultiEdit do orquestrador,
mas sem este hook, depois de uma negação, o orquestrador poderia gravar o MESMO conteúdo por
`cat > x <<EOF`, `tee` ou `sed -i` — furando o Invariante 1 por um caminho que aquele hook não vê.

MESMO CRITÉRIO DE SESSÃO do hook de Write|Edit: payload com `agent_id` => subagente
(dev/tester), que escreve livremente => este hook fica calado. Sem `agent_id` => orquestrador
(a raiz de `claude --agent X` traz `agent_type` sem `agent_id`, e continua barrada).
Vale em todos os modos, inclusive "projeto da fábrica".

MESMA REGRA DE CAMINHO: a decisão vem de `lib/decisao_escrita.avalia_escrita` (a mesma função
do hook de Write|Edit), com a raiz da sessão de `raiz_do_payload` (CLAUDE_PROJECT_DIR, senão o
toplevel git do cwd, senão o cwd). TRÊS MODOS:
  - fábrica e repo atual: caminho fora da raiz é livre (scratchpad, /tmp), o orquestrador segue
    a allowlist do modo e o subagente escreve livremente;
  - projeto da fábrica (sessão aberta em `<fábrica>/projects/<nome>`): dentro do projeto o
    orquestrador segue a allowlist do repo atual; fora dele só escreve o que não é código
    (*.md, prompt.md, pastas `.forge/`, artefatos), /tmp, $TMPDIR e ~/.claude*. Sem contenção.
Caminho relativo é resolvido contra o cwd efetivo (o do payload, ajustado por `cd x &&`
anteriores) E, se CLAUDE_PROJECT_DIR existe, também contra ele: o `volta-pasta-base.py`
reescreve o comando para `cd <raiz> && ...` quando o shell está fora da raiz, então o mesmo
relativo pode cair em qualquer das duas bases. Basta uma negar. A única exceção própria daqui
são os nós `/dev/*` (`> /dev/null`).

O QUE É DETECTADO, em cada comando efetivo (`lib/shell_tokens.expande_comandos`: wrappers como
`nice -n 5`, `timeout 5`, `xargs -I{}`, `env -i` descartados; `bash -c`, `eval`, `$(...)`,
crases, heredoc/here-string/`echo |` para shell e `find -exec` reanalisados até 5 níveis):
  - redirecionamento `>`, `>>`, `&>` para um caminho (inclui `cat > x <<EOF`);
  - `tee`, `sed -i`/`perl -i`, `awk -i inplace` e `print > "arq"` no programa do awk;
  - o destino de `cp`, `mv`, `install`, `ln` e `rsync` (destino-diretório vira `<dir>/<nome>`);
  - `touch`, `truncate`, `rm`/`unlink`/`shred`, `dd of=`, `sponge`, `find -delete`;
  - `curl -o/-O`, `wget` (sem `-O -`), `tar x` (no `-C` ou no cwd), `unzip` (no `-d` ou no
    cwd), `git apply`/`git am` e `patch` (árvore de trabalho inteira), `ex`/`vi`/`vim`/`ed`;
  - verbos de leitura que gravam por opção: `git diff/show/log --output f`, `git archive -o`,
    `git format-patch`, `sort -o`, `tree -o`, `eslint -o`; e os que reescrevem o código sem
    alvo explícito (os arquivos dados ou a árvore do cwd): `eslint --fix` (e `rtk lint --fix`),
    `ruff format`, `ruff check --fix`, `prettier --write`, `vitest -u` e `jest -u`, também via
    `pnpm exec`/`uvx`/`npx`.
  - formatadores e scripts que reescrevem a árvore: `black`, `isort`, `autopep8 -i`,
    `cargo fmt`, `rustfmt`, `gofmt -w`, `go fmt`, `biome --write`, `deno fmt`,
    `stylelint --fix`, `clang-format -i` (modos `--check`/`--diff` livres) e
    `npm|pnpm|yarn|bun [run] <script>` com script de formatação/correção (`format`, `fmt`,
    `fix`, `lint:fix`, `prettier`) ou `-- --fix`/`--write` repassado;
  - `mv` grava o destino e APAGA as fontes: as duas pontas contam.
Alvo com glob (`src/*.ts`) é avaliado pelo texto do padrão (a pasta base decide dentro/fora
da raiz; a extensão decide código ou não). Alvo com `$VAR`/`$(...)` só no último componente
(`src/$f.ts`) vira glob. Variáveis que o próprio comando define (`F=x;`, `export F=x`, lista
literal do `for f in a b`) e as do ambiente (`$HOME`, `${TMPDIR:-/tmp}`) são trocadas pelo
valor antes da análise (`variantes_do_comando`). Alvo que continua dinâmico na pasta (`read f`,
`$(...)`, variável desconhecida) NEGA quando a parte literal dele cai na raiz (o comando roda na
raiz e o alvo é relativo, ou o prefixo absoluto está dentro dela); fora da raiz segue livre.
ESTADO DOS HOOKS (L-8): nada grava, apaga ou move sob as pastas de estado do Forge
(`FORGE_STATE_DIR`, `${XDG_RUNTIME_DIR:-/run/user/$UID}/forge` e o fallback do
`require-tester.py`), em qualquer lugar: apagar `pendente` calaria o Stop do require-tester.
O QUE NUNCA É BARRADO: `2>&1`, `>&2`, `> /dev/null`, `curl -o -`, `tar t`, `unzip -l`,
`mkdir` (diretório vazio não é código), `rm` de pasta gerada (`node_modules`, `dist`, `build`,
`out`, `.next`, `coverage`, `.cache`... ver `_REMOVIVEL_SEM_RISCO`),
strings entre aspas que só mencionam esses comandos (`grep "cat > x"`), comentários e tudo que o
hook de Write|Edit liberaria.

LIMITAÇÃO CONHECIDA: escrita feita por interpretador (`python -c 'open("x.py","w")'`,
`node -e`, `ruby -e`) NÃO é detectada — só o `system("...")`/`os.system`/`execSync` com string
literal é reanalisado como shell; alvo vindo de variável ou de script gravado antes também não;
`git checkout/restore/stash pop/reset` reaplicam o que já está no git e ficam livres. É um freio
contra o atalho comum, não uma sandbox.

NUNCA QUEBRA A CHAMADA: comando ilegível (aspas desbalanceadas) ou qualquer exceção => exit 0
sem saída. Só emite `permissionDecision: deny`; nunca `updatedInput` (hooks PreToolUse do mesmo
evento rodam em paralelo, e só um escritor de `updatedInput` pode existir).
"""
import json
import os
import re
import sys
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))

from decisao_escrita import (  # noqa: E402
    DECISAO_ESTADO, Decisao, alias_de_proc, avalia_escrita, dispositivo_livre, raiz_do_payload,
    toca_estado,
)
from interpretador_inline import alvos_inline, roda_codigo_inline  # noqa: E402
from saida_hook import comando_do_payload, motivo_de_falha, nega  # noqa: E402
from shell_tokens import (  # noqa: E402
    SUBSTITUICAO, _heredocs, caminhos_do_find, expande_comandos, resolve, sem_redirecoes, separa_opcoes,
    variantes_do_comando,
)

_DINAMICO = re.compile(r"[$`]|" + SUBSTITUICAO)
_TRECHO_DINAMICO = re.compile(SUBSTITUICAO + r"|\$\{[^}]*\}|\$[A-Za-z0-9_@*#?$!-]*|`[^`]*`")
_ATRIBUICAO = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# Pastas geradas (dependências, cache, saída de build): apagá-las não toca código de produto.
_REMOVIVEL_SEM_RISCO = frozenset({
    "node_modules", "__pycache__", ".pytest_cache", "dist", "build", "out", ".next", ".nuxt",
    "coverage", ".turbo", ".cache", ".vite", ".parcel-cache", ".svelte-kit",
})
_REMOTO = re.compile(r"^([^/]*:|rsync://)")


def _f(texto):
    return frozenset(texto.split())


_COM_VALOR_CP = _f("-t --target-directory -S --suffix -m --mode -o --owner -g --group")
_COM_VALOR_TOUCH = _f("-r --reference -d --date -t")
_COM_VALOR_TRUNCATE = _f("-s --size -r --reference")
_COM_VALOR_REMOCAO = _f("-n --iterations -s --size --random-source")
_COM_VALOR_CURL = _f(
    "-o -d -H -X -u -A -e -b -c -D -F -K -m -r -T -w -x -E -C -y -Y -z -U -Q -t -P --data "
    "--data-raw --data-binary --data-urlencode --json --header --request --user --user-agent "
    "--referer --cookie --cookie-jar --dump-header --form --config --max-time --range "
    "--upload-file --write-out --proxy --cert --key --cacert --continue-at --connect-timeout "
    "--retry --output --output-dir --url --resolve --connect-to --limit-rate --max-filesize")
_COM_VALOR_WGET = _f(
    "-O --output-document -P --directory-prefix -o --output-file -a --append-output -e "
    "--execute -t --tries -T --timeout -w --wait -U --user-agent --header -i --input-file -Q "
    "--quota -l --level -B --base --user --password --post-data --post-file --method -D "
    "--domains -A --accept -R --reject")
_COM_VALOR_TAR = _f(
    "-f --file -C --directory -T --files-from -X --exclude-from -b --blocking-factor -I "
    "--use-compress-program -H --format -K -N -g -L -V --exclude --transform")
_COM_VALOR_UNZIP = _f("-d -P")
_COM_VALOR_RSYNC = _f(
    "-e --rsh -f --filter --exclude --include --exclude-from --include-from --files-from -T "
    "--temp-dir --partial-dir --backup-dir --compare-dest --copy-dest --link-dest --log-file "
    "--rsync-path -B --block-size --port --chmod --chown -M --remote-option --suffix")
_COM_VALOR_PATCH = _f(
    "-p --strip -d --directory -i --input -o --output -r --reject-file -B --prefix -D --ifdef "
    "-F --fuzz -z --suffix -V --version-control -Y --basename-prefix")
_COM_VALOR_AWK = _f("-f --file -v --assign -F --field-separator -i --include -l --load -e "
                    "--source -E --exec")
_COM_VALOR_EDITOR = _f("-c --cmd -S -u -U -i -T -w -W")
_COM_VALOR_ED = _f("-p --prompt")
_GIT_GLOBAIS_COM_VALOR = _f("-C -c --git-dir --work-tree --namespace --config-env "
                            "--super-prefix --exec-path")
_GIT_APPLY_SO_CONSULTA = _f("--stat --numstat --summary --check --cached")
_GIT_AM_SEM_ESCRITA = _f("--abort --quit --show-current-patch")
_COM_VALOR_SORT = _f("-o --output -k --key -t --field-separator -S --buffer-size -T "
                     "--temporary-directory --batch-size --compress-program --files0-from "
                     "--parallel --random-source")
_COM_VALOR_TREE = _f("-o -L -P -I -H -T --charset --filelimit --timefmt --sort --gitfile --infile")
# git que grava a saída em arquivo: `diff/show/log --output=f`, `archive -o f`, `format-patch`.
_GIT_COM_SAIDA = _f("diff show log whatchanged diff-tree diff-index diff-files range-diff archive "
                    "format-patch")
_GIT_SAIDA_COM_VALOR = _f("--output -o --output-directory")
_COM_VALOR_ESLINT = _f(
    "-c --config -o --output-file -f --format --ext --rulesdir --resolve-plugins-relative-to "
    "--parser --parser-options --plugin --rule --global --env --ignore-path --ignore-pattern "
    "--cache-location --cache-strategy --max-warnings --stdin-filename --fix-type --flag")
_COM_VALOR_RUFF = _f(
    "--config --select --ignore --extend-select --extend-ignore --fixable --unfixable --exclude "
    "--extend-exclude --line-length --target-version --output-format -o --output-file "
    "--stdin-filename --cache-dir --per-file-ignores --extend-per-file-ignores --range")
_RUFF_GRAVA = _f("--fix --add-noqa")
_RUFF_SO_CONFERE = _f("--check --diff --no-fix")
_COM_VALOR_PRETTIER = _f("--config --ignore-path --plugin --parser --stdin-filepath "
                         "--cache-location --cache-strategy --log-level --config-precedence")
_ATUALIZA_SNAPSHOT = _f("-u --update --updateSnapshot")
# Quem roda a ferramenta do projeto pelo nome (`pnpm exec eslint --fix`, `uvx ruff format`).
_EXECUTORES = _f("npm pnpm pnpx yarn bun bunx uv uvx poetry pipx")
_SUBCOMANDOS_DE_EXECUCAO = _f("exec dlx x run")
_AWK_PRINT_PARA = re.compile(r"""printf?\b[^;}\n]*?>{1,2}\s*"([^"]+)\"""")
_AWK_PRINT_DINAMICO = re.compile(r"""printf?\b[^;}\n"]*?>{1,2}\s*([$A-Za-z_][\w$]*)""")
_AWK_COMANDO = re.compile(r"""\bsystem\s*\(\s*"([^"]*)"|\|\s*&?\s*"([^"]+)\"""")
_AWK_ALVO_DINAMICO = "$awk"


def _alvos_tee(_nome, args, _cwd):
    return [a for a in args if not a.startswith("-") or a == "-"]


def _alvos_sed_perl(nome, args, _cwd):
    """Arquivos editados por `sed -i` / `perl -i`; vazio se não for edição in-place."""
    inplace, script_dado, posicionais, i = False, False, [], 0
    while i < len(args):
        a = args[i]
        if a.startswith("--"):
            inplace = inplace or a.startswith("--in-place")
            script_dado = script_dado or a.startswith(("--expression", "--file"))
            i += 2 if a in ("--expression", "--file") else 1
        elif a.startswith("-") and len(a) > 1:
            cluster = a[1:]
            if "i" in cluster:
                inplace = True
            elif cluster[-1] in "eEf" and (nome == "perl" or cluster[-1] in "ef"):
                script_dado = True
                i += 1  # o valor da opção -e/-f é o próximo argumento
            i += 1
        else:
            posicionais.append(a)
            i += 1
    if not inplace:
        return []
    return posicionais if script_dado else posicionais[1:]


_SED_FLAGS_DE_S = frozenset("gpiImMe0123456789 \t")
_SED_COM_VALOR = frozenset("efl")


def _scripts_do_sed(args):
    """Os scripts do sed: valores de `-e`/`--expression`, ou o 1º posicional (sem `-e`/`-f`)."""
    scripts, posicionais, com_arquivo, i = [], [], False, 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            posicionais += args[i:]
            break
        if a.startswith("--expression="):
            scripts.append(a.partition("=")[2])
        elif a in ("--expression", "--file", "--line-length") and i < len(args):
            if a == "--expression":
                scripts.append(args[i])
            com_arquivo = com_arquivo or a == "--file"
            i += 1
        elif a.startswith("--file="):
            com_arquivo = True
        elif a.startswith("-") and len(a) > 1 and not a.startswith("--"):
            for k, ch in enumerate(a[1:], 1):
                if ch == "i":
                    break  # o resto é o sufixo do backup
                if ch in _SED_COM_VALOR:
                    valor = a[k + 1:]
                    if not valor and i < len(args):
                        valor, i = args[i], i + 1
                    if ch == "e":
                        scripts.append(valor)
                    com_arquivo = com_arquivo or ch == "f"
                    break
        elif not a.startswith("-"):
            posicionais.append(a)
    return scripts or ([] if com_arquivo or not posicionais else posicionais[:1])


def _pula_delimitado(texto, i, delim):
    """Índice logo após o próximo `delim` não escapado a partir de `i`."""
    while i < len(texto) and texto[i] != delim:
        i += 2 if texto[i] == "\\" else 1
    return i + 1


def _fim_da_linha(texto, i):
    fim = texto.find("\n", i)
    return len(texto) if fim < 0 else fim


def _alvos_w_do_script(script):
    """Arquivos que um script de sed grava: o comando `w`/`W` e o flag `w` de `s///`. O nome vai
    até o fim da linha (inclui `;` e `}`)."""
    alvos, i, n = [], 0, len(script)
    while i < n:
        c = script[i]
        if c == "\\" and i + 1 < n:  # endereço `\cREGEXc`
            i = _pula_delimitado(script, i + 2, script[i + 1])
        elif c == "/":
            i = _pula_delimitado(script, i + 1, "/")
        elif c in "sy" and i + 1 < n and script[i + 1] not in " \t\n;}":
            delim = script[i + 1]
            i = _pula_delimitado(script, _pula_delimitado(script, i + 2, delim), delim)
            while c == "s" and i < n and script[i] in _SED_FLAGS_DE_S:
                i += 1
            if c == "s" and i < n and script[i] == "w":
                fim = _fim_da_linha(script, i)
                alvos.append(script[i + 1:fim].strip())
                i = fim
        elif c in "wW":
            fim = _fim_da_linha(script, i)
            alvos.append(script[i + 1:fim].strip())
            i = fim
        elif c in "rRaicfe#:":
            i = _fim_da_linha(script, i)  # texto, nome ou rótulo até o fim da linha
        else:
            i += 1
    return [a for a in alvos if a]


def _alvos_sed(nome, args, cwd):
    """`sed -i` e o `w`/`W` do script (grava mesmo sem `-i`)."""
    escritos = [a for script in _scripts_do_sed(args) for a in _alvos_w_do_script(script)]
    return _alvos_sed_perl(nome, args, cwd) + escritos


def _destinos_de_copia(fontes, destino, cwd, em_pasta=False):
    if em_pasta or destino.endswith("/") or os.path.isdir(resolve(destino, cwd)):
        return [os.path.join(destino, os.path.basename(f.rstrip("/")) or "*") for f in fontes]
    return [destino]


def _alvos_cp_mv_install(nome, args, cwd):
    """Destino de cp/mv/install/ln. `ln -s ALVO` (um só operando) cria `./basename(ALVO)`."""
    if nome == "install" and any(a in ("-d", "--directory") for a in args):
        return []
    posicionais, valores = separa_opcoes(args, _COM_VALOR_CP)
    destino_dir = valores.get("-t") or valores.get("--target-directory")
    if destino_dir:
        return _destinos_de_copia(posicionais or ["*"], destino_dir, cwd, em_pasta=True)
    if len(posicionais) >= 2:
        return _destinos_de_copia(posicionais[:-1], posicionais[-1], cwd)
    if nome == "ln" and len(posicionais) == 1:
        return [os.path.basename(posicionais[0].rstrip("/"))]
    return []


def _alvos_rsync(_nome, args, cwd):
    posicionais, valores = separa_opcoes(args, _COM_VALOR_RSYNC)
    if {"-n", "--dry-run", "--list-only"} & valores.keys():
        return []
    if len(posicionais) < 2 or _REMOTO.match(posicionais[-1]):
        return []
    fontes = [f + "*" if f.endswith("/") else f for f in posicionais[:-1]]  # `d/` = o conteúdo
    return _destinos_de_copia(fontes, posicionais[-1], cwd)


def _posicionais(com_valor):
    return lambda _nome, args, _cwd: separa_opcoes(args, com_valor)[0]


def _alvos_remocao(_nome, args, cwd):
    """`rm`/`unlink`/`shred`: tudo que não é opção, menos artefato gerado (node_modules...)."""
    return [a for a in separa_opcoes(args, _COM_VALOR_REMOCAO)[0] if not _removivel(a, cwd)]


def _removivel(caminho, cwd):
    return bool(_REMOVIVEL_SEM_RISCO.intersection(resolve(caminho, cwd).split(os.sep)))


def _alvos_dd(_nome, args, _cwd):
    return [a[3:] for a in args if a.startswith("of=")]


def _nome_na_url(url):
    return os.path.basename(urlsplit(url).path) or "index.html"


def _alvos_curl(_nome, args, _cwd):
    posicionais, valores = separa_opcoes(args, _COM_VALOR_CURL)
    saidas = [valores[o] for o in ("-o", "--output") if o in valores]
    remoto = any(o in valores for o in ("-O", "--remote-name", "--remote-name-all"))
    if remoto:
        urls = posicionais + ([valores["--url"]] if "--url" in valores else [])
        pasta = valores.get("--output-dir", "")
        saidas += [os.path.join(pasta, _nome_na_url(u)) for u in urls]
    return [s for s in saidas if s and s != "-"]


def _alvos_wget(_nome, args, _cwd):
    posicionais, valores = separa_opcoes(args, _COM_VALOR_WGET)
    alvos = [valores[o] for o in ("-o", "--output-file", "-a", "--append-output") if valores.get(o)]
    documento = valores.get("-O", valores.get("--output-document"))
    if "--spider" in valores:
        return alvos
    if documento is not None:
        return alvos + ([] if documento == "-" else [documento])
    pasta = valores.get("-P") or valores.get("--directory-prefix") or ""
    return alvos + [os.path.join(pasta, _nome_na_url(u)) for u in posicionais]


def _alvos_tar(_nome, args, _cwd):
    if args and not args[0].startswith("-"):
        args = ["-" + args[0]] + args[1:]  # estilo antigo: `tar xzf a.tgz`
    _, valores = separa_opcoes(args, _COM_VALOR_TAR)
    extrai = any(o in valores for o in ("-x", "--extract", "--get"))
    if not extrai or "-O" in valores or "--to-stdout" in valores:
        return []
    return [os.path.join(valores.get("-C") or valores.get("--directory") or ".", "*")]


def _alvos_unzip(_nome, args, _cwd):
    _, valores = separa_opcoes(args, _COM_VALOR_UNZIP)
    if any(o in valores for o in ("-l", "-v", "-t", "-z", "-Z", "-p", "-c")):
        return []  # listar, testar ou mandar para o stdout
    return [os.path.join(valores.get("-d") or ".", "*")]


def _alvos_saida_do_git(sub, resto, pasta):
    """Arquivo de saída de `git diff/show/log --output f`, `git archive -o f` e `format-patch`."""
    valores = separa_opcoes(resto, _GIT_SAIDA_COM_VALOR)[1]
    if sub == "format-patch":
        if "--stdout" in valores:
            return []
        destino = valores.get("-o") or valores.get("--output-directory") or "."
        return [os.path.join(pasta, destino, "*.patch")]
    chaves = ("--output", "-o") if sub == "archive" else ("--output",)
    return [os.path.join(pasta, valores[c]) for c in chaves if valores.get(c)]


def _alvos_git(_nome, args, _cwd):
    """`git apply`/`git am` escrevem conteúdo arbitrário na árvore de trabalho inteira; os
    verbos de leitura com `--output` gravam o arquivo dado."""
    pasta, i = ".", 0
    while i < len(args) and args[i].startswith("-"):
        nome, igual, valor = args[i].partition("=")
        i += 1
        if nome in _GIT_GLOBAIS_COM_VALOR and not igual and i < len(args):
            valor, i = args[i], i + 1
        if nome in ("-C", "--work-tree"):
            pasta = os.path.join(pasta, valor)
    sub, resto = (args[i], set(args[i + 1:])) if i < len(args) else ("", set())
    if sub in _GIT_COM_SAIDA:
        return _alvos_saida_do_git(sub, args[i + 1:], pasta)
    if sub == "apply" and not (_GIT_APPLY_SO_CONSULTA & resto and "--apply" not in resto):
        return [os.path.join(pasta, "*")]
    if sub == "am" and not _GIT_AM_SEM_ESCRITA & resto:
        return [os.path.join(pasta, "*")]
    return []


def _alvos_patch(_nome, args, _cwd):
    posicionais, valores = separa_opcoes(args, _COM_VALOR_PATCH)
    if "--dry-run" in valores:
        return []
    saida = valores.get("-o") or valores.get("--output")
    if saida:
        return [] if saida == "-" else [saida]
    pasta = valores.get("-d") or valores.get("--directory") or "."
    return [os.path.join(pasta, posicionais[0] if posicionais else "*")]


def _alvos_de_shell(texto, cwd):
    """Alvos de escrita de um trecho de shell (o `system("...")` e o `print | "cmd"` do awk)."""
    alvos = []
    for efetivo in expande_comandos(texto, cwd):
        alvos += sem_redirecoes(efetivo.segmento)[1] + alvos_do_comando(efetivo.argv, efetivo.cwd)
    return alvos


def _alvos_awk(_nome, args, cwd):
    posicionais, valores = separa_opcoes(args, _COM_VALOR_AWK)
    programas = [valores[o] for o in ("-e", "--source") if o in valores]
    if not any(o in valores for o in ("-f", "--file", "-e", "--source", "-E", "--exec")):
        programas, posicionais = programas + posicionais[:1], posicionais[1:]
    alvos = [alvo for p in programas for alvo in _AWK_PRINT_PARA.findall(p)]
    alvos += [_AWK_ALVO_DINAMICO for p in programas for _ in _AWK_PRINT_DINAMICO.findall(p)]
    alvos += [a for p in programas for m in _AWK_COMANDO.findall(p)
              for a in _alvos_de_shell(m[0] or m[1], cwd)]
    if any(valores.get(o) == "inplace" for o in ("-i", "--include")):
        alvos += [p for p in posicionais if not _ATRIBUICAO.match(p)]
    return alvos


def _alvos_editor(nome, args, _cwd):
    """ex/vi/vim/nvim/ed sem terminal: só servem para editar os arquivos dados."""
    if nome == "view" or "-R" in args:
        return []
    com_valor = _COM_VALOR_ED if nome in ("ed", "red") else _COM_VALOR_EDITOR
    return [p for p in separa_opcoes(args, com_valor)[0] if not p.startswith("+") and p != "-"]


def _alvos_find(_nome, args, cwd):
    if "-delete" not in args:
        return []
    return [c for c in caminhos_do_find(args) if not _removivel(c, cwd)]


def _valores_de(args, *chaves, com_valor):
    valores = separa_opcoes(args, com_valor)[1]
    return [valores[c] for c in chaves if valores.get(c)]


def _alvos_sort(_nome, args, _cwd):
    return _valores_de(args, "-o", "--output", com_valor=_COM_VALOR_SORT)


def _alvos_tree(_nome, args, _cwd):
    return _valores_de(args, "-o", com_valor=_COM_VALOR_TREE)


def _arquivos_reescritos(posicionais, cwd):
    """O que um fixer/formatador sem saída explícita reescreve: os arquivos dados (pasta vira
    `pasta/*`) ou, sem nenhum, a árvore do cwd."""
    return [os.path.join(p, "*") if os.path.isdir(resolve(p, cwd)) else p
            for p in posicionais] or ["*"]


def _alvos_eslint(_nome, args, cwd):
    posicionais, valores = separa_opcoes(args, _COM_VALOR_ESLINT)
    alvos = [valores[o] for o in ("-o", "--output-file") if valores.get(o)]
    return alvos + (_arquivos_reescritos(posicionais, cwd) if "--fix" in valores else [])


def _alvos_ruff(_nome, args, cwd):
    """`ruff format` e `ruff check --fix` reescrevem o código (menos com `--check`/`--diff`)."""
    posicionais, valores = separa_opcoes(args, _COM_VALOR_RUFF)
    alvos = [valores[o] for o in ("-o", "--output-file") if valores.get(o)]
    sub = posicionais[0] if posicionais else ""
    arquivos = posicionais[1:] if sub in ("check", "format") else posicionais
    grava = sub == "format" or bool(_RUFF_GRAVA & valores.keys())
    if grava and not _RUFF_SO_CONFERE & valores.keys():
        alvos += _arquivos_reescritos(arquivos, cwd)
    return alvos


def _alvos_prettier(_nome, args, cwd):
    posicionais, valores = separa_opcoes(args, _COM_VALOR_PRETTIER)
    grava = "--write" in valores or "-w" in valores
    return _arquivos_reescritos(posicionais, cwd) if grava else []


def _alvos_snapshot(_nome, args, _cwd):
    """`vitest -u`/`jest -u` regravam os snapshots ao lado dos testes, na árvore do cwd."""
    return ["*"] if _ATUALIZA_SNAPSHOT & separa_opcoes(args, frozenset())[1].keys() else []


def _reescritor(com_valor, so_confere=frozenset(), exige=frozenset()):
    """Tratador de formatador que reescreve os arquivos dados (ou a árvore do cwd): só com uma
    flag de `exige` (quando há) e nenhuma de `so_confere` (`--check`, `--diff`)."""
    def tratador(_nome, args, cwd):
        posicionais, valores = separa_opcoes(args, com_valor)
        if so_confere & valores.keys() or (exige and not exige & valores.keys()):
            return []
        return _arquivos_reescritos([p for p in posicionais if p != "-"], cwd)
    return tratador


def _por_subcomando(subcomandos):
    """`cargo fmt`, `go fmt`, `deno fmt`, `biome check --write`: o tratador do subcomando."""
    def tratador(nome, args, cwd):
        posicionais = [a for a in args if not a.startswith(("-", "+"))]  # `cargo +nightly fmt`
        sub = posicionais[0] if posicionais else ""
        if sub not in subcomandos:
            return []
        return subcomandos[sub](nome, args[args.index(sub) + 1:], cwd)
    return tratador


def _arvore_toda(so_confere=frozenset()):
    """`cargo fmt`/`go fmt`: reescrevem o pacote inteiro do cwd (menos com `--check`)."""
    return lambda _nome, args, _cwd: [] if so_confere & set(args) else ["*"]


_CHECA = _f("--check --diff -d")
_BIOME_GRAVA = _f("--write --fix --apply --apply-unsafe")
_COM_VALOR_BIOME = _f("--config-path --max-diagnostics --diagnostic-level --log-level --log-kind "
                      "--reporter --stdin-file-path --vcs-root --only --skip")
_REESCRITOR_BIOME = _reescritor(_COM_VALOR_BIOME, exige=_BIOME_GRAVA)
_COM_VALOR_DENO = _f("-c --config --ext --line-width --indent-width --prose-wrap --ignore")
_FORMATADORES = {
    "black": _reescritor(_f("-l --line-length -t --target-version --include --exclude "
                            "--extend-exclude --force-exclude --config --stdin-filename -W "
                            "--workers --required-version --python-cell-magics -c --code"),
                         so_confere=_CHECA | _f("-c --code")),
    "isort": _reescritor(_f("-l --line-length -m --multi-line --settings-path --sp --profile "
                            "-p --project -a --add-import --rm --remove-import --skip -s"),
                         so_confere=_CHECA | _f("-c --check-only --stdout --show-diff")),
    "autopep8": _reescritor(_f("--select --ignore --max-line-length --global-config --exclude "
                               "-j --jobs --line-range --range -p --pep8-passes --indent-size"),
                            so_confere=_CHECA, exige=_f("-i --in-place")),
    "rustfmt": _reescritor(_f("--edition --config-path --config --emit --color"),
                           so_confere=_f("--check")),
    "gofmt": _reescritor(_f("-r"), exige=_f("-w")),
    "stylelint": _reescritor(_f("-c --config --config-basedir --ignore-path -i --ignore-pattern "
                                "--ip --custom-syntax -f --formatter -o --output-file "
                                "--cache-location --max-warnings"), exige=_f("--fix")),
    "clang-format": _reescritor(_f("--style -style --assume-filename --lines --offset --length "
                                   "--fallback-style"), exige=_f("-i")),
    "biome": _por_subcomando({s: _REESCRITOR_BIOME for s in ("check", "format", "lint", "ci")}),
    "cargo": _por_subcomando({"fmt": _arvore_toda(_f("--check"))}),
    "go": _por_subcomando({"fmt": _arvore_toda()}),
    "deno": _por_subcomando({
        "fmt": _reescritor(_COM_VALOR_DENO, so_confere=_f("--check")),
        "lint": _reescritor(_COM_VALOR_DENO, exige=_f("--fix")),
    }),
}
# `<gerenciador> [run] <script>`: script de formatação/correção reescreve a árvore do cwd.
_GERENCIADORES_DE_SCRIPT = _f("npm pnpm yarn bun")
_RODA_SCRIPT = _f("run run-script")
_RE_SCRIPT_REESCREVE = re.compile(r"(?:^|[:_-])(?:format|fmt|fix|prettier)(?:$|[:_-])")
_RE_SCRIPT_SO_CONFERE = re.compile(r"(?:^|[:_-])(?:check|verify|diff|ci)(?:$|[:_-])")
_REPASSE_QUE_REESCREVE = _f("--fix --write -w")


def _alvos_de_script(gerenciador, sub, script, args):
    """`pnpm format`, `npm run lint:fix`, `yarn lint -- --fix`: ["*"] se o script reescreve.
    O npm só roda script com `run`; pnpm/yarn/bun também sem ele."""
    if gerenciador not in _GERENCIADORES_DE_SCRIPT or sub not in _RODA_SCRIPT | {""}:
        return []
    if gerenciador == "npm" and not sub:
        return []
    repassadas = set(args[args.index(script) + 1:])
    pelo_nome = (_RE_SCRIPT_REESCREVE.search(script)
                 and not _RE_SCRIPT_SO_CONFERE.search(script))
    return ["*"] if pelo_nome or _REPASSE_QUE_REESCREVE & repassadas else []


def _alvos_executor(nome, args, cwd):
    """`pnpm exec eslint --fix`, `uvx ruff format`: avalia a ferramenta que o executor roda;
    `pnpm run format`: avalia o script (`_alvos_de_script`)."""
    resto = [a for a in args if not a.startswith("-")]
    sub = resto[0] if resto[:1] and resto[0] in _SUBCOMANDOS_DE_EXECUCAO | _RODA_SCRIPT else ""
    resto = resto[1:] if sub else resto
    if not resto:
        return []
    ferramenta = _FERRAMENTAS_DO_PROJETO.get(os.path.basename(resto[0]))
    if ferramenta is None:
        return _alvos_de_script(nome, sub, resto[0], args)
    inicio = args.index(resto[0])
    return ferramenta(os.path.basename(resto[0]), args[inicio + 1:], cwd)


def _alvos_mv(nome, args, cwd):
    """`mv` grava o destino e APAGA as fontes (`mv src/a.ts /tmp` tira código da raiz)."""
    posicionais, valores = separa_opcoes(args, _COM_VALOR_CP)
    em_pasta = valores.get("-t") or valores.get("--target-directory")
    fontes = posicionais if em_pasta else posicionais[:-1]
    return _alvos_cp_mv_install(nome, args, cwd) + fontes


_FERRAMENTAS_DO_PROJETO = {
    "eslint": _alvos_eslint, "ruff": _alvos_ruff, "prettier": _alvos_prettier,
    "vitest": _alvos_snapshot, "jest": _alvos_snapshot, **_FORMATADORES,
}

_TRATADORES = {
    **_FERRAMENTAS_DO_PROJETO, **{nome: _alvos_executor for nome in _EXECUTORES},
    "sort": _alvos_sort, "tree": _alvos_tree,
    "tee": _alvos_tee, "sed": _alvos_sed, "perl": _alvos_sed_perl,
    "cp": _alvos_cp_mv_install, "mv": _alvos_mv, "install": _alvos_cp_mv_install,
    "ln": _alvos_cp_mv_install, "rsync": _alvos_rsync,
    "touch": _posicionais(_COM_VALOR_TOUCH), "truncate": _posicionais(_COM_VALOR_TRUNCATE),
    "sponge": _posicionais(frozenset()),
    "rm": _alvos_remocao, "unlink": _alvos_remocao, "shred": _alvos_remocao, "dd": _alvos_dd,
    "curl": _alvos_curl, "wget": _alvos_wget, "tar": _alvos_tar, "bsdtar": _alvos_tar,
    "gtar": _alvos_tar, "unzip": _alvos_unzip, "git": _alvos_git, "patch": _alvos_patch,
    "awk": _alvos_awk, "gawk": _alvos_awk, "mawk": _alvos_awk, "nawk": _alvos_awk,
    "ex": _alvos_editor, "vi": _alvos_editor, "vim": _alvos_editor, "nvim": _alvos_editor,
    "view": _alvos_editor, "ed": _alvos_editor, "red": _alvos_editor, "find": _alvos_find,
}


def _alvos_remocao_estrita(_nome, args, _cwd):
    return separa_opcoes(args, _COM_VALOR_REMOCAO)[0]


def _alvos_find_estrito(_nome, args, _cwd):
    return caminhos_do_find(args) if "-delete" in args else []


# Sem a exceção das pastas geradas: para quem não pode apagar nada (o scout).
_TRATADORES_ESTRITOS = {
    **_TRATADORES, "rm": _alvos_remocao_estrita, "unlink": _alvos_remocao_estrita,
    "shred": _alvos_remocao_estrita, "find": _alvos_find_estrito,
}


def alvos_do_comando(argv, cwd, poupa_gerados=True):
    """Alvos de escrita de um comando efetivo (argv já sem wrappers nem redirecionamentos).

    `poupa_gerados=False` conta também `rm`/`find -delete` de node_modules, dist, build...
    """
    if not argv:
        return []
    nome = os.path.basename(argv[0])
    tratador = (_TRATADORES if poupa_gerados else _TRATADORES_ESTRITOS).get(nome)
    return tratador(nome, argv[1:], cwd) if tratador else []


def _caminho_avaliavel(alvo):
    """O alvo como texto avaliável, ou None. Glob fica literal; dinâmico só no último
    componente vira glob (`src/$f.ts` -> `src/*.ts`); dinâmico na pasta não dá para resolver."""
    if not _DINAMICO.search(alvo):
        return alvo
    pasta, nome = os.path.split(alvo)
    if not pasta or _DINAMICO.search(pasta):
        return None
    return os.path.join(pasta, _TRECHO_DINAMICO.sub("*", nome))


# --- estado dos hooks (L-8) e alvo dinâmico (F-2) ---------------------------------------------
_DECISAO_ESTADO = DECISAO_ESTADO
_DECISAO_DINAMICA = Decisao(
    False, "alvo dinâmico dentro da raiz",
    "destino com caminho literal; `VAR=x`, `export VAR=x` e a lista literal do `for` no mesmo "
    "comando já são resolvidos, mas `read`, `$(...)` e variável desconhecida não")
_DECISAO_INLINE = Decisao(
    False, "código inline que grava arquivo",
    "interpretador inline (`python -c`, `node -e`, `perl -e`, heredoc) só grava em caminho literal "
    "fora do código de produto (/tmp, *.md, .forge/); o alvo desta gravação não é literal")
_toca_estado = toca_estado


def _dentro(caminho, base):
    caminho, base = os.path.realpath(caminho), os.path.realpath(base)
    return caminho == base or caminho.startswith(base.rstrip(os.sep) + os.sep)


def _prefixo_literal(alvo, cwd):
    """A pasta literal antes do primeiro componente dinâmico do alvo, resolvida; None se depois
    dele vem `..` (o alvo pode sair de qualquer pasta)."""
    partes = alvo.split(os.sep)
    k = next(i for i, p in enumerate(partes) if _DINAMICO.search(p))
    if ".." in partes[k:]:
        return None
    base = os.sep.join(partes[:k]) or (os.sep if alvo.startswith(os.sep) else ".")
    return resolve(base, cwd)


def _alvo_dinamico(alvo, cwd, root, so_estado=False):
    """Achado para alvo com a pasta dinâmica: nega se a parte literal pode cair na raiz ou no
    estado dos hooks; fora disso segue livre (F-2c). `so_estado`: só o estado conta."""
    prefixo = _prefixo_literal(alvo, cwd)
    if so_estado:
        return (alvo, _DECISAO_ESTADO) if prefixo is not None and _toca_estado(prefixo) else None
    if prefixo is not None and not _dentro(prefixo, root) and not _toca_estado(prefixo):
        return None
    return alvo, _DECISAO_DINAMICA


def _avalia_alvo(alvo, cwd, root, so_estado=False):
    """(achado ou None, o alvo conta como escrita?) de um alvo de um comando efetivo.

    `so_estado` (subagente): só a pasta de estado dos hooks é barrada; o resto é livre.
    O `/proc/<x>/cwd|root` é trocado pelo alvo real e o `/dev/*` só é livre depois de
    normalizado (`/dev/shm/../../repo/a.ts` não é dispositivo)."""
    alvo = alias_de_proc(alvo, cwd)
    caminho = _caminho_avaliavel(alvo)
    if caminho is None:
        return _alvo_dinamico(alvo, cwd, root, so_estado), True
    if dispositivo_livre(caminho):
        return None, False
    absoluto = resolve(caminho, cwd)
    if _toca_estado(absoluto):
        return (absoluto, _DECISAO_ESTADO), True
    if so_estado:
        return None, True
    decisao = avalia_escrita(absoluto, root)
    return (None if decisao.liberado else (absoluto, decisao)), True


def _corpos_de_heredoc(comando):
    return [corpo for _, corpo in _heredocs(comando)[0]]


def _alvos_de_interpretador(efetivo, comando):
    """([alvo, ...], sem_alvo) do código inline que o interpretador roda (`python -c`, `node -e`,
    `perl -e`, heredoc/pipe para o stdin). Apagar artefato gerado (`node_modules`) é livre, como
    o `rm`. `sem_alvo`: há gravação cujo caminho não é literal."""
    if not efetivo.argv:
        return [], False
    nome, args = os.path.basename(efetivo.argv[0]), efetivo.argv[1:]
    if not roda_codigo_inline(nome, args):
        return [], False
    corpos = _corpos_de_heredoc(comando) or [comando]
    alvos, sem_alvo = alvos_inline("\n".join(args + corpos))
    return [a for a, apaga in alvos if not (apaga and _removivel(a, efetivo.cwd))], sem_alvo


def _avalia_efetivo(efetivo, comando, root, so_estado):
    """(achado ou None, houve alvo de escrita?) de um comando efetivo."""
    inline, sem_alvo = _alvos_de_interpretador(efetivo, comando)
    alvos = sem_redirecoes(efetivo.segmento)[1] + alvos_do_comando(efetivo.argv, efetivo.cwd)
    teve_alvo = False
    for alvo in filter(None, alvos + inline):
        achado, conta = _avalia_alvo(alvo, efetivo.cwd, root, so_estado)
        teve_alvo = teve_alvo or conta
        if achado:
            return achado, True
    if sem_alvo and not so_estado:
        return ("código inline", _DECISAO_INLINE), True
    return None, teve_alvo or sem_alvo


def _avalia_a_partir_de(comando, root, cwd, so_estado):
    """(primeiro alvo barrado ou None, se houve algum alvo de escrita) com o shell partindo de
    `cwd`, em cada variante do comando. Os alvos saem só da sintaxe; a `cwd` só os resolve."""
    teve_alvo = False
    for variante in variantes_do_comando(comando, cwd):
        for efetivo in expande_comandos(variante, cwd):
            achado, houve = _avalia_efetivo(efetivo, variante, root, so_estado)
            teve_alvo = teve_alvo or houve
            if achado:
                return achado, True
    return None, teve_alvo


def primeiro_alvo_barrado(comando, root, cwd, subagente=False, cwds_alternativos=()):
    """(caminho absoluto, Decisao) do primeiro alvo barrado, ou None.

    `subagente=True` (dev, tester, qualquer `agent_id`): só a pasta de estado dos hooks conta.

    `cwds_alternativos`: outras bases em que o shell pode rodar o comando (a raiz para onde o
    volta-pasta-base reescreve), ou uma função que as calcula. O comando é avaliado a partir de
    cada uma; basta uma negar. A função só é chamada se o comando tiver alvo de escrita: o
    cálculo da pasta base roda git, e a maioria dos comandos da raiz só lê.
    """
    achado, teve_alvo = _avalia_a_partir_de(comando, root, cwd, subagente)
    if achado or not teve_alvo:
        return achado
    if callable(cwds_alternativos):
        cwds_alternativos = cwds_alternativos()
    for inicio in dict.fromkeys(cwds_alternativos):
        achado = _avalia_a_partir_de(comando, root, inicio, subagente)[0] if inicio != cwd else None
        if achado:
            return achado
    return None


def _cwds_alternativos(cwd):
    """Outras pastas de onde o shell pode rodar o comando: a cwd física (o kernel resolve `..`
    pelo caminho real, não pelo symlink), a pasta base para onde o volta-pasta-base reescreve
    (`destino_da_volta`: a worktree que contém a cwd, ou a raiz) e o CLAUDE_PROJECT_DIR.
    `pasta_base` é importado aqui, e não no topo, porque traz `subprocess` e só faz falta
    quando o comando tem alvo de escrita."""
    real = os.path.realpath(cwd)
    bases = [real]
    projeto = os.environ.get("CLAUDE_PROJECT_DIR")
    if projeto and os.path.realpath(projeto) != real:
        from pasta_base import destino_da_volta
        bases += [destino_da_volta(cwd, projeto), os.path.abspath(projeto)]
    return tuple(b for b in dict.fromkeys(bases) if b and b != cwd)


def _mensagem(alvo, decisao):
    modo, permitido = decisao.modo, decisao.permitido_desc
    if decisao is _DECISAO_ESTADO:
        return (f"Nada grava, apaga ou move sob a pasta de estado dos hooks do Forge (alvo {alvo}), "
                f"para nenhum papel. Permitido: {permitido}.")
    return (
        f"Escrita de código pelo orquestrador é proibida também via Bash (redirecionamento, tee, "
        f"sed -i, cp/mv/ln/rsync, touch, rm, truncate, dd, curl -o, wget, tar x, unzip, "
        f"git apply, patch, awk, ex/vim/ed, find -delete, git diff --output, sort -o, "
        f"eslint --fix, ruff format, prettier --write, vitest -u, bash -c/eval/trap/$(...)): "
        f"alvo barrado "
        f"{alvo}. Modo detectado: {modo}. Permitido neste modo: {permitido}. Delegue ao "
        "subagente dev: monte um briefing e invoque-o via ferramenta Agent. Contornar uma "
        "negação anterior do Write/Edit por outra ferramenta (Bash, tee, sed, python) é proibido."
    )


def _eh_powershell(payload):
    return isinstance(payload, dict) and payload.get("tool_name") == "PowerShell"


def main():
    try:
        payload = json.loads(sys.stdin.read())
    except ValueError:
        return  # payload ilegível: não é chamada a julgar
    if _eh_powershell(payload):
        return  # LIMITE: só há análise de shell POSIX (PreToolUse só entrega Bash; mesmo silêncio)
    comando = comando_do_payload(payload)
    if comando is None or not comando.strip():
        return
    subagente = bool(payload.get("agent_id"))  # dev/tester: livres, menos a pasta de estado
    try:
        root = raiz_do_payload(payload)
        cwd = payload.get("cwd")
        cwd = os.path.abspath(cwd) if isinstance(cwd, str) and cwd else root
        achado = primeiro_alvo_barrado(comando, root, cwd, subagente=subagente,
                                       cwds_alternativos=lambda: _cwds_alternativos(cwd))
    except Exception as erro:  # noqa: BLE001 — falha fechada: análise que quebra nega
        nega(payload, motivo_de_falha(erro))
        return
    if achado is not None:
        nega(payload, _mensagem(*achado))


if __name__ == "__main__":
    main()
