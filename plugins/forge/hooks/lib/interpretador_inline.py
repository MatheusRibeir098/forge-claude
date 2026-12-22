"""Interpretador com código inline que grava arquivo (`python -c`, `node -e`, `perl -e`, heredoc).

Usado por DOIS hooks, para que a regra não diverja:
  - guarda-scout.py                   (nega qualquer gravação inline do scout);
  - deny-orchestrator-bash-writes.py  (nega só se o alvo for código de produto).

`motivo_interpretador` é o detector (o mesmo que morava no scout). `alvos_inline` extrai os
caminhos que o código grava (primeiro argumento literal da chamada); quando um caminho não é
literal (variável, concatenação, f-string), a ocorrência vira `sem_alvo` e quem decide nega.
"""
import os
import re
import shlex

_INTERPRETADOR = re.compile(r"^(python[\d.]*|node|nodejs|deno|bun|perl|ruby|php)$")
FLAGS_INLINE = frozenset("-c -e -E -r -p -pe -ne --eval --print".split())
# Escrita óbvia em código inline (porta do guarda_papeis do Codex). `open(x)`/`open(x, "r")`
# (leitura) nunca casam.
_ESCRITA_INLINE = re.compile(
    r"""\bopen\s*\(\s*[^,()]+,\s*(?:mode\s*=\s*)?['"][rbtU]*[wax+][rbtU+]*['"]"""
    r"|\.write_(?:text|bytes)\s*\("
    r"|\bos\.(?:remove|unlink|rename|replace|mkdir|makedirs|rmdir|removedirs|truncate|chmod"
    r"|symlink|link)\s*\("
    r"|\bshutil\.(?:copy\w*|move|rmtree)\s*\("
    r"|\.(?:writeFile|writeFileSync|appendFile|appendFileSync|createWriteStream|unlink|unlinkSync"
    r"|rmSync|rmdirSync|mkdirSync|copyFile|copyFileSync|renameSync)\s*\("
    r"|\bDeno\.(?:writeTextFile|writeFile|remove|mkdir)\w*\s*\("
    r"|\bfile_put_contents\s*\(|\bunlink\s*\(|\bFile\.(?:write|delete|rename)\b"
    r"|\bfopen\s*\([^)]*['\"][wax]|\bopen\s*\(?\s*\w+\s*,\s*['\"]\s*\+?>"
)


def eh_interpretador(nome):
    return bool(_INTERPRETADOR.match(nome))


def le_stdin(args):
    """Sem nenhum argumento posicional (`python3 -`, `python3`): o código vem do stdin."""
    return not [a for a in args if not a.startswith("-")]


def roda_codigo_inline(nome, args):
    """O interpretador recebe código por `-c`/`-e`... ou pelo stdin (heredoc, pipe)."""
    return eh_interpretador(nome) and bool(FLAGS_INLINE & set(args) or le_stdin(args))


def motivo_interpretador(nome, args, texto):
    if not eh_interpretador(nome):
        return None
    if not (FLAGS_INLINE & set(args) or le_stdin(args)):
        return None
    if _ESCRITA_INLINE.search(texto) or grava_por_execucao(texto):
        return f"`{nome}` com código inline que grava arquivo"
    return None


# --- gravação por outro programa (`os.system`, `subprocess`, `child_process`) -------------------
# O código inline não grava ele mesmo: manda um programa gravar. Só vira achado se o programa for
# de escrita (ou não der para saber qual é: shell=True, f-string, variável).

_CHAMADA_EXEC = re.compile(
    r"\bos\.(?:system|popen|exec\w*|spawn\w*|posix_spawn\w*)\s*\("
    r"|\bsubprocess\.(?:run|call|check_call|check_output|Popen|getoutput|getstatusoutput)\s*\("
    r"|\b(?:execSync|spawnSync|execFileSync)\s*\("
    r"|(?:(?<![\w.])|(?<=child_process\.))(?:exec|spawn|execFile)\s*\(")
_SHELL_TRUE = re.compile(r"\bshell\s*=\s*True\b")
_PROGRAMAS_QUE_GRAVAM = frozenset(
    "touch rm rmdir mv cp ln mkdir chmod chown chgrp tee dd install truncate shred rsync scp "
    "unlink mktemp patch sftp".split())
# Programa que roda outro: não dá para saber o que grava.
_PROGRAMAS_ENVOLTORIO = frozenset(
    "sh bash zsh dash ash ksh env xargs nohup sudo time nice python python3 node nodejs perl ruby "
    "php deno bun awk gawk eval exec".split())
_PACOTES_QUE_GRAVAM = frozenset(
    "install i add remove rm uninstall update upgrade ci link publish init create".split())
_GERENCIADORES = frozenset("npm pnpm yarn bun pip pip3 uv poetry cargo gem go brew apt apt-get".split())
_GIT_QUE_LE = frozenset(
    "status log show diff blame grep ls-files ls-tree ls-remote rev-parse rev-list cat-file "
    "describe shortlog for-each-ref name-rev merge-base show-ref version help".split())
_SEPARADORES = re.compile(r"[;&|\n]+")


def _fim_do_parenteses(texto, abre):
    """Índice do `)` que fecha o `(` em `abre`, respeitando aspas; None se não fecha."""
    profundidade, aspa, i = 0, "", abre
    while i < len(texto):
        c = texto[i]
        if aspa:
            i += 1 if c == "\\" else 0
            aspa = "" if c == aspa else aspa
        elif c in "'\"`":
            aspa = c
        elif c == "(":
            profundidade += 1
        elif c == ")":
            profundidade -= 1
            if profundidade == 0:
                return i
        i += 1
    return None


_TEXTO_LITERAL = re.compile(r"""\s*(['"])((?:\\.|(?!\1).)*)\1\s*(?:[,)]|$)""", re.S)
_PRIMEIRO_DA_LISTA = re.compile(r"""\s*[\[(]\s*(['"])((?:\\.|(?!\1).)*)\1""", re.S)


def _programa_grava(programa, args):
    nome = os.path.basename(programa)
    posicionais = [a for a in args if not a.startswith("-")]
    if nome in _PROGRAMAS_QUE_GRAVAM or nome in _PROGRAMAS_ENVOLTORIO:
        return True
    if nome == "sed":
        return any(a.startswith("-i") or a == "--in-place" for a in args)
    if nome == "find":
        return any(a in ("-delete", "-exec", "-execdir", "-ok") or a.startswith("-fprint")
                   for a in args)
    if nome in ("curl", "wget"):
        return any(a.startswith(("-o", "-O", "--output", "-d", "--data")) for a in args)
    if nome in _GERENCIADORES:
        return bool(posicionais) and posicionais[0] in _PACOTES_QUE_GRAVAM
    if nome == "git":
        valor_de_c = {i + 1 for i, a in enumerate(args) if a in ("-C", "-c")}
        verbo = next((a for i, a in enumerate(args) if not a.startswith("-") and i not in valor_de_c),
                     "")
        return bool(verbo) and verbo not in _GIT_QUE_LE
    return False


def _comando_de_shell_grava(comando):
    """Texto de shell literal (`os.system('...')`): True se algum comando dele grava."""
    if re.search(r"[>`]|\$\(", comando):
        return True
    for parte in _SEPARADORES.split(comando):
        try:
            argv = shlex.split(parte)
        except ValueError:
            return True
        if argv and _programa_grava(argv[0], argv[1:]):
            return True
    return False


_FUNCOES_DE_SHELL = frozenset({"system", "popen", "getoutput", "getstatusoutput", "exec", "execSync"})


def _chamada_grava(chamada, corpo):
    """`chamada` é o início casado (`os.system(`, `subprocess.run(`, `execSync(`); `corpo`, o que
    está entre os parênteses."""
    base = chamada.rstrip("( \t").rpartition(".")[2]
    if chamada.startswith("os.") and base.startswith(("exec", "spawn", "posix_spawn")):
        return True
    texto_literal = _TEXTO_LITERAL.match(corpo)
    if base in _FUNCOES_DE_SHELL or _SHELL_TRUE.search(corpo):
        return not texto_literal or _comando_de_shell_grava(texto_literal.group(2))
    lista = _PRIMEIRO_DA_LISTA.match(corpo) or texto_literal  # `run(['rm', x])`, `spawn('rm', [x])`
    if not lista:
        return True  # programa que não é literal: não dá para saber
    return _programa_grava(lista.group(2), re.findall(r"""['"]([^'"]*)['"]""", corpo)[1:])


def grava_por_execucao(texto):
    """True se o código inline manda um programa gravar (`os.system('touch x')`,
    `subprocess.run(['git', 'commit'])`, `subprocess.run(..., shell=True)`, `execSync(...)`)."""
    for achado in _CHAMADA_EXEC.finditer(texto):
        chamada = achado.group(0)
        if chamada.startswith(("exec", "spawn")) and "child_process" not in texto:
            continue  # `re.exec(...)` não é processo
        fim = _fim_do_parenteses(texto, achado.end() - 1)
        corpo = texto[achado.end():fim if fim is not None else len(texto)]
        if _chamada_grava(chamada, corpo):
            return True
    return False


# --- alvos --------------------------------------------------------------------------------------

_PRIMEIRO = re.compile(r"""\s*\(?\s*[rRbBfFuU]{0,2}(?:'([^'\\\n]*)'|"([^"\\\n]*)"|`([^`\\\n]*)`)"""
                       r"""\s*(?=[,)]|$)""")
_SEGUNDO = re.compile(r"""\s*,\s*[rRbBfFuU]{0,2}(?:'([^'\\\n]*)'|"([^"\\\n]*)"|`([^`\\\n]*)`)"""
                      r"""\s*(?=[,)]|$)""")
_DINAMICO = re.compile(r"[{$%]")
_PERL_ABRE = re.compile(r"""open\s*\(?\s*[A-Za-z_]\w*\s*,\s*(['"])\s*\+?>""")
_PATH_DO_RECEPTOR = re.compile(
    r"""Path\(\s*[rRbBfFuU]{0,2}(?:'([^'\\\n]*)'|"([^"\\\n]*)")\s*\)\s*$""")
_NOME_DA_CHAMADA = re.compile(r"(\w+)\s*\(?\s*$")

_NAO_E_CODIGO = frozenset({"mkdir", "makedirs", "mkdirSync", "rmdir", "removedirs", "rmdirSync",
                           "chmod"})
_APAGA = frozenset({"remove", "unlink", "unlinkSync", "rmSync", "rmtree", "delete", "removeSync"})
_AMBOS = frozenset({"rename", "replace", "renameSync", "move"})
_DESTINO = frozenset({"copy", "copy2", "copyfile", "copytree", "copyfileobj", "copymode",
                      "copystat", "copyFile", "copyFileSync", "symlink", "link"})


def _literal(m):
    valor = next((g for g in m.groups() if g is not None), "")
    return None if not valor or _DINAMICO.search(valor) else valor


def _literais(texto, pos, quantos):
    """Os `quantos` primeiros argumentos literais da chamada que começa em `pos`, ou None."""
    achados = []
    for k in range(quantos):
        m = (_PRIMEIRO if k == 0 else _SEGUNDO).match(texto, pos)
        valor = _literal(m) if m else None
        if valor is None:
            return None
        achados.append(valor)
        pos = m.end()
    return achados


def _alvos_do_perl(texto, m):
    quote = _PERL_ABRE.match(texto, m.start()).group(1)
    fim = texto.find(quote, m.end())
    resto = texto[m.end():fim if fim >= 0 else len(texto)].lstrip("> \t")
    if resto.startswith("&"):
        return []  # `>&STDOUT`: duplica um descritor, não grava arquivo
    if resto:
        return [(resto, False)] if not _DINAMICO.search(resto) else None
    achado = _literais(texto, fim + 1, 1) if fim >= 0 else None
    return [(achado[0], False)] if achado else None


def _alvos_da_ocorrencia(texto, m):
    """[(caminho, apaga)] que a ocorrência grava; [] se não é código; None se o alvo não é literal."""
    achado = m.group(0)
    if _PERL_ABRE.match(achado):
        return _alvos_do_perl(texto, m)
    if achado.startswith(("open", "fopen")):
        lits = _literais(texto, m.start() + achado.index("("), 1) if "(" in achado else None
        return [(lits[0], False)] if lits else None
    if achado.startswith(".write_"):
        receptor = _PATH_DO_RECEPTOR.search(texto[:m.start()])
        return [(next(g for g in receptor.groups() if g), False)] if receptor else None
    nome = _NOME_DA_CHAMADA.search(achado)
    funcao = nome.group(1) if nome else ""
    if funcao in _NAO_E_CODIGO:
        return []
    quantos = 2 if funcao in _AMBOS | _DESTINO else 1
    lits = _literais(texto, m.end(), quantos)
    if lits is None:
        return None
    if funcao in _DESTINO:
        return [(lits[1], False)]
    return [(lit, funcao in _APAGA | _AMBOS) for lit in lits]


def alvos_inline(texto):
    """([(caminho, apaga)], sem_alvo): o que o código inline grava e se alguma gravação tem
    alvo que não é literal (nesse caso o chamador deve negar)."""
    alvos, sem_alvo = [], False
    for m in _ESCRITA_INLINE.finditer(texto):
        achados = _alvos_da_ocorrencia(texto, m)
        if achados is None:
            sem_alvo = True
        else:
            alvos += achados
    return alvos, sem_alvo or grava_por_execucao(texto)
