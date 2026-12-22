"""Leitura de comandos de shell para os hooks de Bash (sem executar nada).

Tokeniza com `shlex.shlex(cmd, posix=True, punctuation_chars=True)`: aspas são removidas e os
operadores (`>`, `>>`, `&>`, `&&`, `|`, `;`, `(`...) viram tokens próprios. Strings entre aspas
que só mencionam comandos (`grep "cat > x"`) continuam sendo UM token com espaços — nunca
viram operador.

Cuidados antes de tokenizar (`_normaliza`):
  - corpos de heredoc são descartados (podem ter aspas desbalanceadas e não são comando). A
    leitura é uma passada linear (`_Varredura`): `<<` só abre heredoc fora de aspas, de
    comentário, de crase, de `${...}` e de aritmética; o delimitador é a palavra inteira sem
    aspas (`'EOF'`, `\\EOF`, `END-X.Y`); o corpo fecha só na linha IDÊNTICA ao delimitador
    (`<<-`: sem os tabs à esquerda); `<<<` é here-string;
  - comentários (`#` no início de uma palavra, fora de aspas) são descartados;
  - ANSI-C quoting (`$'src/a.ts'`) vira a string já decodificada, entre aspas simples;
  - pontuação escapada (`\\>`, `\\;`) e aspas contendo SÓ pontuação (`">"`, `'|'`) viram um
    marcador, porque depois de removidas as aspas/escapes seriam indistinguíveis do operador.

Expansão de chaves (`tee /tmp/{x,../repo/src/a.ts}`, `cp a{,.bak}`, `{1..3}`) fora de aspas é
feita por `tokeniza`: a palavra vira as alternativas, na ordem do shell, e um alvo de
redirecionamento com alternativas repete o operador (`> {a,b}` => `> a > b`; o zsh grava nos
dois). As guardas não precisam fazer nada: argv, segmentos e alvos de `tokeniza`,
`sem_redirecoes` e `expande_comandos` já trazem cada alternativa. Sequências grandes viram só o
primeiro e o último item (só dígitos/letras: não mudam de pasta). Para uma palavra solta, use
`alternativas_de_chaves`. NUL (`$'a.ts\\x00'.md`) corta a palavra como o shell: as leituras do
bash (corta a string `$'..'`) e do zsh (corta a palavra) entram como alternativas.

Comando ilegível => `tokeniza` levanta ValueError (inclusive heredoc sem terminador e expansão de
chaves com mais de `_MAXIMO_DE_ALTERNATIVAS`); quem chama deve falhar fechado ou calar.

`sem_prefixos` só conhece os prefixos simples (sudo, env, nice...) sem opção. Para o comando que
de fato roda — wrappers com opção (`nice -n 5`, `timeout 5`, `xargs -I{}`), shells aninhados
(`bash -c`, `eval`, `$(...)`, crases, heredoc/pipe para `sh`) e `find -exec` — use
`comandos_efetivos` (só o argv) ou `expande_comandos` (argv + segmento + cwd estimado).
"""
import fnmatch
import itertools
import math
import os
import re
import shlex
from typing import NamedTuple, Optional

_ASPAS_SO_PONTUACAO = re.compile(r"""(["'])[;&|<>()]+\1""")
_ATRIBUICAO = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PREFIXOS = {"sudo", "command", "builtin", "exec", "time", "nohup", "nice", "env", "coproc"}
_PONTUACAO = set(";&|<>()")
_INICIO_DE_PALAVRA = set(" \t\n;&|()")
_SO_DIGITOS = re.compile(r"^\d+$")
_MARCADOR = "__ASPAS__"
SUBSTITUICAO = "__SUBST__"  # lugar de um `$(...)`/crase no texto externo: valor dinâmico
# motivos que `expande_comandos(..., ilegiveis=[])` anota quando deixa um trecho sem ler
ASPAS_MALFORMADAS = "aspas malformadas"
ANINHADO_DEMAIS = "shell aninhado demais"
COMANDOS_DEMAIS = "comandos demais"
NUL = "byte nulo no comando"  # o spawn do Node recusa NUL em argumento: comando assim nunca roda
SCRIPT_DO_STDIN = "script de shell vindo do stdin do xargs"  # `xargs sh -c` / `xargs -I{} sh -c {}`
# `\<NL>` some sem deixar espaço (`gi\<NL>t` é `git`), exceto quando a barra está escapada
_CONTINUACAO = re.compile(r"(?<!\\)((?:\\\\)*)\\\n")

_ESCAPES_ANSI_C = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "e": "\x1b",
                   "E": "\x1b", "f": "\f", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
_ESCAPE_ANSI_C = re.compile(r"\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|.)",
                            re.S)


def junta_continuacoes(texto):
    """Junta as linhas continuadas por `\\<NL>` como o shell faz: sem espaço no lugar."""
    return _CONTINUACAO.sub(r"\1", texto)


# --- heredoc ----------------------------------------------------------------------------------

class _Heredoc(NamedTuple):
    delimitador: str
    entre_aspas: bool  # `<<'EOF'`, `<<"EOF"`, `<<\EOF`: corpo literal (sem `$(...)`)
    tira_tabs: bool    # `<<-EOF`: tabs à esquerda saem do corpo e do terminador
    dentro: bool = False  # aberto dentro de `$(...)`/`<(...)`: o corpo volta por marca (`_marca`)


_FIM_DA_PALAVRA = frozenset(" \t\n;&|<>()")
_ESPECIAIS = {  # o que muda o contexto da varredura, por contexto
    "cmd": re.compile(r"[\\'\"`$#()<\n]"),
    "aspas": re.compile(r"[\\\"`$]"),
    "param": re.compile(r"[\\'\"`${}]"),
    "param_em_aspas": re.compile(r"[\\\"`${}]"),
    "arit": re.compile(r"[\\`$()]"),
}
_CONTINUACOES = re.compile(r"(?:\\\n)*")
_MARCA_DO_CORPO = re.compile("\ue003(\\d+)\ue004")
_ATE_A_CRASE = re.compile(r"(?:\\.|[^`\\])*`?", re.S)
_ATE_A_ASPA_ANSI_C = re.compile(r"(?:\\.|[^'\\])*'?", re.S)
_ATE_A_ASPA_DUPLA = re.compile(r'(?:\\.|[^"\\])*"', re.S)
_ESCAPE_EM_ASPAS_DUPLAS = re.compile(r'\\(["\\$`])')


def _delimitador(texto, i):
    """(delimitador sem aspas, se tinha aspas/`\\`, índice depois da palavra) em texto[i:]:
    `'EOF'`, `"EOF"`, `\\EOF` e `E"O"F` são EOF. Aspas sem fim => ValueError."""
    partes, entre_aspas, n = [], False, len(texto)
    while i < n and texto[i] not in _FIM_DA_PALAVRA:
        c, fim = texto[i], i + 1
        if c == "\\" and i + 1 < n:
            partes.append(texto[i + 1])
            fim = i + 2
        elif c == "'":
            fim = texto.find("'", i + 1) + 1
            if not fim:
                raise ValueError("aspas sem fim no delimitador do heredoc")
            partes.append(texto[i + 1:fim - 1])
        elif c == '"':
            achou = _ATE_A_ASPA_DUPLA.match(texto, i + 1)
            if not achou:
                raise ValueError("aspas sem fim no delimitador do heredoc")
            fim = achou.end()
            partes.append(_ESCAPE_EM_ASPAS_DUPLAS.sub(r"\1", texto[i + 1:fim - 1]))
        else:
            partes.append(c)
        entre_aspas = entre_aspas or c in "\\'\""
        i = fim
    return "".join(partes), entre_aspas, i


def _linha_logica(texto, i, junta):
    """(linha a partir de i, índice do `\\n` que a encerra). Com `junta` (delimitador sem aspas),
    `\\` em número ímpar no fim junta a linha seguinte, como bash e zsh fazem."""
    partes, n = [], len(texto)
    while True:
        fim = texto.find("\n", i)
        fim = n if fim == -1 else fim
        linha = texto[i:fim]
        barras = len(linha) - len(linha.rstrip("\\"))
        if not (junta and barras % 2 and fim < n):
            return "".join(partes) + linha, fim
        partes.append(linha[:-1])
        i = fim + 1


class _Varredura:
    """Uma passada LINEAR que separa os corpos de heredoc do texto de comando.

    `<<` só abre heredoc em contexto de comando: fora de aspas, de comentário, de crase, de
    `${...}` e de aritmética (`$((..))`, `((..))`); dentro de `$(...)`/`<(...)` vale de novo.
    Vários heredocs na mesma linha são lidos em ordem, a partir da linha seguinte. `\\` + quebra
    de linha some fora de aspas simples, como no shell. `estrito`: heredoc sem terminador ou sem
    delimitador levanta ValueError; senão o corpo vai até o fim do texto (leitura tolerante)."""

    def __init__(self, texto, estrito):
        self.texto, self.n, self.estrito = texto, len(texto), estrito
        self.saida, self.terminadores, self.corpos, self.pendentes = [], set(), [], []
        self.pilha = [["cmd", 0]]

    def executa(self):
        i = 0
        while i < self.n:
            quadro = self.pilha[-1]
            achou = _ESPECIAIS[quadro[0]].search(self.texto, i)
            j = achou.start() if achou else self.n
            self.saida.append(self.texto[i:j])
            i = j if j == self.n else self._trata(j, quadro)
        self._le_corpos(self.n)  # `<<` na última linha: nenhum corpo
        return self

    def resultado(self, com_terminadores):
        """Texto sem os corpos; `com_terminadores` mantém a linha do terminador (assim a releitura
        reconhece o heredoc, agora vazio)."""
        if com_terminadores:
            return "".join(self.saida)
        return "".join(p for k, p in enumerate(self.saida) if k not in self.terminadores)

    def _copia(self, j, fim):
        self.saida.append(self.texto[j:fim])
        return fim

    def _emite(self, texto, fim):
        self.saida.append(texto)
        return fim

    def _apos_continuacoes(self, k):
        return _CONTINUACOES.match(self.texto, k).end()

    def _inicio_de_palavra(self, j):
        return j == 0 or self.texto[j - 1] in _INICIO_DE_PALAVRA

    def _trata(self, j, quadro):
        tipo, c = quadro[0], self.texto[j]
        if tipo == "cmd":
            return self._em_comando(j, c, quadro)
        if tipo == "aspas" and c == '"':
            self.pilha.pop()
            return self._copia(j, j + 1)
        if tipo.startswith("param") and c in "{}":
            return self._chave_do_parametro(j, c, quadro)
        if tipo == "arit" and c in "()":
            return self._parentese_aritmetico(j, c, quadro)
        return self._comum(j, c)

    def _em_comando(self, j, c, quadro):
        if c == "\n" and self.pendentes:  # a quebra vai junto com o terminador
            return self._le_corpos(j + 1)
        if c == "\n":
            return self._copia(j, j + 1)
        if c == "#" and self._inicio_de_palavra(j):
            fim = self.texto.find("\n", j)
            return self._copia(j, self.n if fim == -1 else fim)
        if c == "<":
            return self._menor(j)
        if c in "()":
            return self._parentese(j, c, quadro)
        return self._comum(j, c)

    def _comum(self, j, c):
        """`\\`, aspas, crase e `$` (o que vale em comando, aspas, `${...}` e aritmética)."""
        if c == "\\":
            linha = self.texto[j + 1:j + 2] == "\n"
            return self._emite("" if linha else self.texto[j:j + 2], j + 2)
        if c == "'":
            fim = self.texto.find("'", j + 1)
            return self._copia(j, self.n if fim == -1 else fim + 1)
        if c == '"':
            self.pilha.append(["aspas", 0])
            return self._copia(j, j + 1)
        if c == "`":
            return self._copia(j, _ATE_A_CRASE.match(self.texto, j + 1).end())
        if c == "$":
            return self._cifrao(j)
        return self._copia(j, j + 1)  # `#` no meio da palavra

    def _cifrao(self, j):
        k = self._apos_continuacoes(j + 1)
        c = self.texto[k:k + 1]
        em_aspas = self.pilha[-1][0] in ("aspas", "param_em_aspas")
        if c == "(":
            k2 = self._apos_continuacoes(k + 1)
            if self.texto[k2:k2 + 1] == "(":
                self.pilha.append(["arit", 0])
                return self._emite("$((", k2 + 1)
            self.pilha.append(["cmd", 1])
            return self._emite("$(", k + 1)
        if c == "{":
            self.pilha.append(["param_em_aspas" if em_aspas else "param", 1])
            return self._emite("${", k + 1)
        if c == "'" and not em_aspas:
            fim = _ATE_A_ASPA_ANSI_C.match(self.texto, k + 1).end()
            return self._emite("$" + self.texto[k:fim], fim)
        return self._emite("$", k)

    def _chave_do_parametro(self, j, c, quadro):
        quadro[1] += 1 if c == "{" else -1
        if not quadro[1]:
            self.pilha.pop()
        return self._copia(j, j + 1)

    def _parentese_aritmetico(self, j, c, quadro):
        if c == "(" or quadro[1]:
            quadro[1] += 1 if c == "(" else -1
            return self._copia(j, j + 1)
        self.pilha.pop()
        k = self._apos_continuacoes(j + 1)
        return self._emite("))", k + 1) if self.texto[k:k + 1] == ")" else self._copia(j, j + 1)

    def _parentese(self, j, c, quadro):
        k = self._apos_continuacoes(j + 1)
        if c == "(" and self.texto[k:k + 1] == "(" and self._inicio_de_palavra(j):
            self.pilha.append(["arit", 0])
            return self._emite("((", k + 1)
        if quadro[1]:  # dentro de `$(...)`/`<(...)`: conta para achar o fecha
            quadro[1] += 1 if c == "(" else -1
            if not quadro[1]:
                self.pilha.pop()
        return self._copia(j, j + 1)

    def _menor(self, j):
        k = self._apos_continuacoes(j + 1)
        proximo = self.texto[k:k + 1]
        if proximo == "(":
            self.pilha.append(["cmd", 1])
            return self._emite("<(", k + 1)
        if proximo != "<":
            return self._copia(j, j + 1)
        k2 = self._apos_continuacoes(k + 1)
        if self.texto[k2:k2 + 1] == "<":
            return self._emite("<<<", k2 + 1)
        return self._abre_heredoc(j, k2)

    def _abre_heredoc(self, j, k):
        """`<<` em texto[j:k]; lê `-`, brancos e a palavra do delimitador."""
        tira_tabs = self.texto[k:k + 1] == "-"
        k = self._apos_continuacoes(k + tira_tabs)
        while k < self.n and self.texto[k] in " \t":
            k += 1
        try:
            delimitador, entre_aspas, fim = _delimitador(self.texto, k)
            if fim == k:
                raise ValueError("heredoc sem delimitador")
        except ValueError:
            if self.estrito:
                raise
            return self._emite("<<- " if tira_tabs else "<< ", k)
        dentro = len(self.pilha) > 1 and self.pilha[-1][0] == "cmd"
        self.pendentes.append(_Heredoc(delimitador, entre_aspas, tira_tabs, dentro))
        self.saida.append("<<-" if tira_tabs else "<<")
        return self._copia(k, fim)

    def _le_corpos(self, i):
        """Lê os corpos pendentes a partir de i (a linha depois da do `<<`). Cada terminador vira um
        item da saída, com a quebra de linha anterior; devolve o índice da quebra que o segue."""
        pendentes, self.pendentes, fim = self.pendentes, [], i - 1
        for doc in pendentes:
            corpo, inicio, fim = self._le_corpo(fim + 1, doc)
            self.corpos.append((doc.entre_aspas, corpo))
            if inicio is None:
                if self.estrito:
                    raise ValueError(f"heredoc sem terminador: {doc.delimitador!r}")
                return self.n
            self.terminadores.add(len(self.saida))
            marca = f"\n\ue003{len(self.corpos) - 1}\ue004" if doc.dentro else ""
            self.saida.append(marca + "\n" + self.texto[inicio:fim])
        return max(fim, i)

    def _le_corpo(self, i, doc):
        """(corpo, início do terminador ou None se não fecha, índice da quebra depois dele)."""
        linhas = []
        while i < self.n:
            linha, fim = _linha_logica(self.texto, i, not doc.entre_aspas)
            if doc.tira_tabs:
                linha = linha.lstrip("\t")
            if linha == doc.delimitador:
                return "\n".join(linhas), i, fim
            linhas.append(linha)
            i = fim + 1
        return "\n".join(linhas), None, self.n


def sem_heredocs(cmd):
    """O comando sem os corpos e terminadores de heredoc (texto de dado, não comando). Leitura
    tolerante: heredoc sem terminador leva o resto do texto (`tokeniza` levantaria)."""
    return _Varredura(cmd, estrito=False).executa().resultado(com_terminadores=False)


# --- expansão de chaves -----------------------------------------------------------------------

_ABRE, _VIRGULA, _FECHA = "\ue000", "\ue001", "\ue002"  # marcas de `_limpa` para `tokeniza`
_SENTINELAS = re.compile("[\ue000-\ue002]")
_SEQUENCIA = re.compile(r"(-?\d+)\.\.(-?\d+)(?:\.\.-?\d+)?|([A-Za-z])\.\.([A-Za-z])(?:\.\.-?\d+)?")
_MAXIMO_DE_ALTERNATIVAS = 256
_MAXIMO_DE_GRUPOS = 32
_MAIOR_SEQUENCIA = 64  # caracteres entre as chaves de `{1..3}`


def _marca_chave(c, texto, i, saida, abertas):
    """Acompanha `{`, `,` e `}` fora de aspas; quando o `}` fecha uma expansão válida (vírgula no
    nível dela ou sequência), troca as três pela marca. `${` entra como None e nunca é marcado."""
    if c == "{":
        abertas.append(None if i and texto[i - 1] == "$" else [len(saida), []])
    elif c == "," and abertas and abertas[-1] is not None:
        abertas[-1][1].append(len(saida))
    elif c == "}" and abertas:
        aberta = abertas.pop()
        if aberta is not None and _expansao_valida(saida, aberta):
            saida[aberta[0]] = _ABRE
            for k in aberta[1]:
                saida[k] = _VIRGULA
            c = _FECHA
    saida.append(c)


def _expansao_valida(saida, aberta):
    inicio, virgulas = aberta
    if virgulas:
        return True
    return len(saida) - inicio <= _MAIOR_SEQUENCIA and bool(
        _SEQUENCIA.fullmatch("".join(saida[inicio + 1:])))


def _divide_chaves(palavra, inicio):
    """(índice do fecha, alternativas) do grupo marcado que abre em palavra[inicio]."""
    partes, atual, profundidade = [], inicio + 1, 0
    for k in range(inicio + 1, len(palavra)):
        c = palavra[k]
        if c == _ABRE:
            profundidade += 1
        elif c == _FECHA and profundidade:
            profundidade -= 1
        elif c == _FECHA:
            partes.append(palavra[atual:k])
            return k, partes if len(partes) > 1 else _extremos_da_sequencia(partes[0])
        elif c == _VIRGULA and not profundidade:
            partes.append(palavra[atual:k])
            atual = k + 1
    raise ValueError("chaves sem fecha")


def _extremos_da_sequencia(miolo):
    """`1..500` => 1 e 500. Bastam o primeiro e o último: nenhum item muda de pasta (só dígitos,
    sinal ou uma letra), e a lista inteira pode ter milhões de itens."""
    achou = _SEQUENCIA.fullmatch(miolo)
    if not achou:
        return [miolo]
    primeiro, ultimo = achou.group(1, 2) if achou.group(1) else achou.group(3, 4)
    return [primeiro] if primeiro == ultimo else [primeiro, ultimo]


def _alternativas(palavra):
    inicio = palavra.find(_ABRE)
    if inicio == -1:
        return [palavra]
    fim, partes = _divide_chaves(palavra, inicio)
    saida = []
    for parte in partes:
        saida += _alternativas(palavra[:inicio] + parte + palavra[fim + 1:])
        if len(saida) > _MAXIMO_DE_ALTERNATIVAS:
            raise ValueError("expansão de chaves grande demais")
    return saida


def _expande_palavra(palavra):
    """Alternativas de uma palavra já tokenizada (com as marcas), cortadas no primeiro NUL."""
    if palavra.count(_ABRE) > _MAXIMO_DE_GRUPOS:
        raise ValueError("expansão de chaves grande demais")
    return [alternativa.split("\0", 1)[0] for alternativa in _alternativas(palavra)]


def _expande_palavras(tokens):
    """Chaves e NUL em cada token. Alvo de redirecionamento com alternativas repete o operador
    (`> {a,b}` => `> a > b`: o zsh grava nos dois; o bash recusa, e ler os dois é o lado seguro)."""
    saida = []
    for token in tokens:
        alternativas = _expande_palavra(token)
        if len(alternativas) > 1 and saida and eh_redirecao(saida[-1]):
            operador = saida.pop()
            for alternativa in alternativas:
                saida += [operador, alternativa]
        else:
            saida += alternativas
    return saida


def alternativas_de_chaves(palavra):
    """As palavras em que o shell transforma `palavra` (texto de shell de UMA palavra, com aspas):
    `/tmp/{x,../y}` => ['/tmp/x', '/tmp/../y']; `'{a,b}'` => ['{a,b}']. ValueError se ilegível."""
    return tokeniza(palavra)


# --- tokenização ------------------------------------------------------------------------------


def _decodifica_ansi_c(corpo):
    def troca(achado):
        seq = achado.group(1)
        try:
            if seq[0] in "xuU" and len(seq) > 1:
                return chr(int(seq[1:], 16))
            if seq[0] in "01234567":
                return chr(int(seq, 8))
        except (ValueError, OverflowError):
            return achado.group(0)
        return _ESCAPES_ANSI_C.get(seq, "\\" + seq)
    return _ESCAPE_ANSI_C.sub(troca, corpo)


def _fim_ansi_c(texto, j):
    while j < len(texto) and texto[j] != "'":
        j += 2 if texto[j] == "\\" else 1
    return min(j, len(texto))


def _ansi_c(corpo):
    """`$'..'` decodificado, entre aspas. Com NUL, o bash corta a string ali e o zsh corta a
    palavra inteira (open/execve param no NUL): as duas leituras viram alternativas de chaves."""
    texto = _decodifica_ansi_c(corpo)
    if _SENTINELAS.search(texto):
        raise ValueError("caractere reservado em $'..'")
    if "\0" not in texto:
        return shlex.quote(texto)
    antes = texto.split("\0", 1)[0]
    return _ABRE + shlex.quote(antes) + _VIRGULA + shlex.quote(antes + "\0") + _FECHA


def _limpa(texto):
    """Tira comentários, decodifica `$'..'`, troca pontuação escapada pelo marcador e marca as
    expansões de chaves fora de aspas (ver `_marca_chave`)."""
    if _SENTINELAS.search(texto):
        raise ValueError("caractere reservado no comando")
    saida, i, n, aspas, chaves = [], 0, len(texto), "", []
    while i < n:
        c = texto[i]
        if aspas == "'":
            aspas = "" if c == "'" else aspas
        elif c == "\\" and i + 1 < n:
            fora = not aspas and texto[i + 1] in _PONTUACAO
            saida.append(_MARCADOR if fora else texto[i:i + 2])
            i += 2
            continue
        elif aspas == '"':
            aspas = "" if c == '"' else aspas
        elif c in "'\"":
            aspas = c
        elif texto.startswith("$'", i):
            fim = _fim_ansi_c(texto, i + 2)
            saida.append(_ansi_c(texto[i + 2:fim]))
            i = fim + 1
            continue
        elif texto.startswith('$"', i):
            i += 1  # `$"..."` (tradução do bash) é a própria string entre aspas duplas
            continue
        elif c == "#" and (i == 0 or texto[i - 1] in _INICIO_DE_PALAVRA):
            fim = texto.find("\n", i)
            i = n if fim == -1 else fim
            continue
        elif c in "{,}":
            _marca_chave(c, texto, i, saida, chaves)
            i += 1
            continue
        elif c in _FIM_DA_PALAVRA:
            chaves.clear()
        saida.append(" ; " if c == "\n" and not aspas else c)
        i += 1
    return "".join(saida)


def _normaliza(cmd):
    if "\0" in cmd:
        raise ValueError("byte nulo no comando")
    texto = _limpa(_Varredura(cmd, estrito=True).executa().resultado(com_terminadores=False))
    return _ASPAS_SO_PONTUACAO.sub(_MARCADOR, texto)


def tokeniza(cmd):
    """Tokens do comando, sem aspas, com as expansões de chaves já feitas e cada palavra cortada
    no primeiro NUL. ValueError se ilegível."""
    lex = shlex.shlex(_normaliza(cmd), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    return _expande_palavras(list(lex))


def so_pontuacao(token):
    return bool(token) and all(c in _PONTUACAO for c in token)


def eh_redirecao(token):
    return so_pontuacao(token) and ("<" in token or ">" in token)


def _itens_do_comando(tokens):
    """Em ordem: (segmento, anterior se ligado por `|`/`|&` senão None, None) para cada comando
    simples e (None, None, token) para cada separador (`(`, `)`, `&&`...), para quem precisa
    saber onde um subshell abre e fecha."""
    saida, atual, anterior, separador = [], [], None, None
    for tok in list(tokens) + [";"]:
        if so_pontuacao(tok) and not eh_redirecao(tok):
            if atual:
                saida.append((atual, anterior if separador in ("|", "|&") else None, None))
                anterior = atual
            saida.append((None, None, tok))
            atual, separador = [], tok
        else:
            atual.append(tok)
    return saida


def segmentos_com_pipe(tokens):
    """[(segmento, segmento anterior se ligado por `|`/`|&`, senão None)], na ordem do comando."""
    return [(segmento, anterior) for segmento, anterior, _ in _itens_do_comando(tokens)
            if segmento is not None]


def segmentos(tokens):
    """Quebra a lista de tokens em comandos simples (`&&`, `||`, `;`, `|`, `(`, `)`, `&`)."""
    return [segmento for segmento, _ in segmentos_com_pipe(tokens)]


def sem_prefixos(segmento):
    """Remove `VAR=x` iniciais e wrappers simples (sudo, command, env...). Devolve
    (atribuicoes, resto). Não pula opções de wrapper: para isso use `comandos_efetivos`."""
    i, atribuicoes = 0, []
    while i < len(segmento):
        if _ATRIBUICAO.match(segmento[i]):
            atribuicoes.append(segmento[i])
        elif segmento[i] not in _PREFIXOS:
            break
        i += 1
    return atribuicoes, segmento[i:]


def sem_redirecoes(segmento):
    """(argumentos sem redirecionamentos, alvos de redirecionamento de SAÍDA) de um segmento.

    `2>&1`/`>&2` (duplicação de descritor) e redirecionamentos de entrada/heredoc não são alvos.
    """
    args, alvos, i = [], [], 0
    while i < len(segmento):
        tok = segmento[i]
        if not eh_redirecao(tok):
            args.append(tok)
            i += 1
            continue
        if args and _SO_DIGITOS.match(args[-1]):
            args.pop()  # o descritor de `2>file`
        proximo = segmento[i + 1] if i + 1 < len(segmento) else None
        i += 2
        if proximo is None or ("<" in tok and ">" not in tok):
            continue  # entrada/heredoc: o próximo token é a fonte/delimitador
        if tok.endswith("&") and (_SO_DIGITOS.match(proximo) or proximo == "-"):
            continue
        alvos.append(proximo)
    return args, alvos


def resolve(caminho, cwd):
    caminho = os.path.expanduser(caminho)
    return os.path.normpath(caminho if os.path.isabs(caminho) else os.path.join(cwd, caminho))


def novo_cwd_do_cd(args, cwd):
    """cwd efetivo depois de um `cd` (args já sem o próprio `cd`)."""
    alvos = [a for a in args if not a.startswith("-")]
    if not alvos:
        return cwd if args else os.path.expanduser("~")
    return resolve(alvos[0], cwd)


def _indice_da_pilha(args, tamanho):
    """Índice (na pilha sem o topo = cwd) que `popd +N`/`-N` tira, ou None se não há `+N`/`-N`."""
    for a in args:
        if len(a) > 1 and a[0] in "+-" and a[1:].isdigit():
            n = int(a[1:])
            return n - 1 if a[0] == "+" else tamanho - 1 - n
    return None


def _pushd(args, cwd, pilha):
    alvos = [a for a in args if not a.startswith(("-", "+"))]
    if alvos and "-n" in args:
        pilha.insert(0, resolve(alvos[0], cwd))  # `-n`: só empilha, o cwd não muda
        return cwd
    if alvos:
        pilha.insert(0, cwd)
        return resolve(alvos[0], cwd)
    if pilha and "-n" not in args:  # sem diretório: troca o cwd com o topo da pilha
        topo, pilha[0] = pilha[0], cwd
        return topo
    return cwd


def _popd(args, cwd, pilha):
    indice = _indice_da_pilha(args, len(pilha))
    if indice is not None and indice >= 0:
        if indice < len(pilha):
            del pilha[indice]
        return cwd
    if not pilha:
        return cwd
    topo = pilha.pop(0)
    return cwd if "-n" in args else topo


def cwd_depois_de(argv, cwd, pilha):
    """cwd depois de `cd`/`pushd`/`popd` (`argv` sem wrappers); `pilha` é a pilha do `pushd`
    (lista, topo no índice 0) e é alterada no lugar. Outro comando não muda o cwd."""
    nome = os.path.basename(argv[0]) if argv else ""
    if nome == "cd":
        return novo_cwd_do_cd(argv[1:], cwd)
    if nome == "pushd":
        return _pushd(argv[1:], cwd, pilha)
    return _popd(argv[1:], cwd, pilha) if nome == "popd" else cwd


# --- opções -----------------------------------------------------------------------------------

def _le_agrupamento(tok, args, i, com_valor, valores):
    """Agrupamento de opções curtas (`-nu root`, `-o0`, `-sSLo f`). A primeira letra que toma
    valor leva o resto do agrupamento ou, se for a última, o próximo argumento."""
    for pos, letra in enumerate(tok[1:], start=1):
        opcao = "-" + letra
        if opcao in com_valor:
            valor = tok[pos + 1:]
            if not valor and i < len(args):
                valor, i = args[i], i + 1
            valores[opcao] = valor
            return i
        valores[opcao] = ""
    return i


def _le_opcao(args, i, com_valor, valores):
    """Lê a opção em args[i] (longa ou agrupamento curto) e devolve o índice seguinte."""
    tok, i = args[i], i + 1
    if not tok.startswith("--"):
        return _le_agrupamento(tok, args, i, com_valor, valores)
    nome, igual, valor = tok.partition("=")
    if nome in com_valor and not igual and i < len(args):
        valor, i = args[i], i + 1
    valores[nome] = valor
    return i


def separa_opcoes(args, com_valor):
    """(posicionais, {opção: valor}) — toda opção vista entra no dicionário (`""` se é só flag).

    `com_valor` são as opções que tomam argumento (`-o`, `--output`); aceita `-ofile`,
    `-o file`, `--output=file`, `--output file` e agrupamentos (`-sSLo file`). Depois de `--`
    tudo é posicional.
    """
    posicionais, valores, i = [], {}, 0
    while i < len(args):
        if args[i] == "--":
            posicionais += args[i + 1:]
            break
        if args[i].startswith("-") and len(args[i]) > 1:
            i = _le_opcao(args, i, com_valor, valores)
        else:
            posicionais.append(args[i])
            i += 1
    return posicionais, valores


# --- wrappers ---------------------------------------------------------------------------------

class _Envoltorio(NamedTuple):
    com_valor: frozenset = frozenset()    # opções que tomam o próximo argumento
    texto_shell: frozenset = frozenset()  # opções cujo valor é um comando de shell (`flock -c`)
    posicionais: int = 0                  # argumentos antes do comando (duração do `timeout`)
    resto: str = "comando"                # "texto": `watch`/`parallel` rodam o resto em `sh -c`;
    #                                       "ignorado": `su`/`script`, o comando vem só do `-c`
    com_dois: frozenset = frozenset()     # opções com DOIS argumentos (`bwrap --bind SRC DEST`)
    com_tres: frozenset = frozenset()     # opções com TRÊS (`bwrap --overlay A B C`)
    chdir: frozenset = frozenset()        # opções cujo valor é o cwd do comando (`env -C`)


def _f(texto):
    return frozenset(texto.split())


_E = _Envoltorio
_ENVOLTORIOS = {
    "sudo": _E(_f("-u --user -g --group -C --close-from -D --chdir -h --host -p --prompt -r --role "
                  "-t --type -U --other-user -T --command-timeout"), chdir=_f("-D --chdir")),
    "doas": _E(_f("-u -C")),
    "env": _E(_f("-u --unset -C --chdir"), _f("-S --split-string"), chdir=_f("-C --chdir")),
    "nice": _E(_f("-n --adjustment")),
    "ionice": _E(_f("-c --class -n --classdata -p --pid -P --pgid -u --uid")),
    "timeout": _E(_f("-s --signal -k --kill-after"), posicionais=1),
    "stdbuf": _E(_f("-i --input -o --output -e --error")),
    "time": _E(_f("-f --format -o --output")),
    "exec": _E(_f("-a")),
    "taskset": _E(posicionais=1),  # máscara/lista de CPUs (`-c` só muda o formato dela)
    "chrt": _E(_f("-T --sched-runtime -P --sched-period -D --sched-deadline"), posicionais=1),
    "setsid": _E(), "nohup": _E(), "command": _E(), "builtin": _E(), "unbuffer": _E(),
    "flock": _E(_f("-w --timeout -E --conflict-exit-code"), _f("-c --command"), posicionais=1),
    "xargs": _E(_f("-a --arg-file -d --delimiter -E -I -L --max-lines -n --max-args -P "
                   "--max-procs -s --max-chars --process-slot-var")),
    "npx": _E(_f("-p --package"), _f("-c --call")),
    "su": _E(_f("-s --shell -g --group -G --supp-group -w --whitelist-environment"),
             _f("-c --command --session-command"), resto="ignorado"),
    "script": _E(_f("-E --echo -I --log-in -O --log-out -B --log-io -T --log-timing -m "
                    "--logging-format -o --output-limit"), _f("-c --command"), resto="ignorado"),
    "watch": _E(_f("-n --interval -q --equexit"), resto="texto"),
    "parallel": _E(_f("-j --jobs -S --sshlogin --delay --timeout -a --arg-file --colsep -d "
                      "--delimiter -I --joblog --results --tmpdir -E"), resto="texto"),
    "noglob": _E(), "nocorrect": _E(), "repeat": _E(posicionais=1),  # modificadores do zsh
    "cross-env": _E(), "cross-env-shell": _E(resto="texto"), "dotenv": _E(_f("-e -v")),
    "strace": _E(_f("-e -o -p -s -u -E -a -b -I -O -P -S -X")),
    "ssh": _E(_f("-b -c -D -E -e -F -I -i -J -L -l -m -O -o -p -Q -R -S -W -w -B"),
              posicionais=1, resto="texto"),  # o resto roda no shell do host remoto
    "nix-shell": _E(_f("-p --packages -A --attr -I --include --arg --argstr -E --expr"),
                    _f("--run --command"), resto="ignorado"),
    "proxychains": _E(_f("-f")), "proxychains4": _E(_f("-f")),
    "fakeroot": _E(_f("-l --lib -f --faked -i -s -b --fd-base")),
    "unshare": _E(_f("-R --root -w --wd -S --setuid -G --setgid --propagation --setgroups --map-user "
                     "--map-group --map-users --map-groups --owner --monotonic --boottime -l "
                     "--load-interp"), chdir=_f("-w --wd")),
    "firejail": _E(),  # as opções do firejail levam o valor com `=` (`--net=eth0`)
    "bwrap": _E(_f("--args --argv0 --userns --userns2 --pidns --uid --gid --hostname --chdir "
                   "--unsetenv --lock-file --sync-fd --remount-ro --overlay-src --tmp-overlay "
                   "--ro-overlay --exec-label --file-label --proc --dev --tmpfs --mqueue --dir "
                   "--seccomp --add-seccomp-fd --block-fd --userns-block-fd --info-fd "
                   "--json-status-fd --cap-add --cap-drop --perms --size"),
                chdir=_f("--chdir"),
                com_dois=_f("--setenv --bind --bind-try --dev-bind --dev-bind-try --ro-bind "
                            "--ro-bind-try --bind-fd --ro-bind-fd --file --bind-data "
                            "--ro-bind-data --symlink --chmod"),
                com_tres=_f("--overlay")),
    "chronic": _E(),
    "systemd-run": _E(_f("-H --host -M --machine -C --capsule -u --unit -p --property --description "
                         "--slice --expand-environment --service-type --uid --gid --nice "
                         "--working-directory --root-directory -E --setenv --output --json "
                         "--job-mode --background --path-property --socket-property --on-active "
                         "--on-boot --on-startup --on-unit-active --on-unit-inactive "
                         "--on-calendar --timer-property"), chdir=_f("--working-directory")),
    "bunx": _E(_f("-p --package")), "corepack": _E(),
    "uvx": _E(_f("--from --with -w --with-editable --with-requirements -p --python --directory "
                 "--project --env-file --index --default-index -i --index-url --extra-index-url "
                 "-f --find-links --cache-dir --config-file --color"), chdir=_f("--directory")),
}
# `programa SUBCOMANDO [opções] cmd`: `uv run`, `pnpm exec`... Opções do programa que levam valor
# e vêm ANTES do subcomando (`pnpm -C dir exec`) ficam em `_GLOBAIS`.
_UV_COM_VALOR = _f("--extra --no-extra --group --no-group --only-group --no-editable-package "
                   "--env-file -w --with --with-editable --with-requirements --package "
                   "--python-platform --index --default-index -i --index-url --extra-index-url -f "
                   "--find-links --index-strategy --keyring-provider -P --upgrade-package "
                   "--upgrade-group --resolution --prerelease --prerelease-package "
                   "--fork-strategy --exclude-newer --exclude-newer-package --no-sources-package "
                   "--reinstall-package --link-mode -C --config-setting --config-settings-package "
                   "--no-build-isolation-package --no-build-package --no-binary-package "
                   "--cache-dir --refresh-package -p --python --color --allow-insecure-host "
                   "--directory --project --config-file")
_SUBCOMANDOS = {
    ("uv", "run"): _E(_UV_COM_VALOR, chdir=_f("--directory")),
    ("pnpm", "exec"): _E(_f("-F --filter -C --dir --reporter --workspace-concurrency"),
                         chdir=_f("-C --dir")),
    ("pnpm", "dlx"): _E(_f("-p --package --reporter")),
    ("npm", "exec"): _E(_f("--package -w --workspace --prefix"), _f("-c --call")),
    ("yarn", "exec"): _E(), ("yarn", "dlx"): _E(_f("-p --package")),
    ("poetry", "run"): _E(), ("pipx", "run"): _E(_f("--spec --python --pip-args --index-url "
                                                     "--path --pypackages")),
    ("pdm", "run"): _E(_f("--venv -p --project")), ("hatch", "run"): _E(_f("-i --include -x "
                                                                           "--exclude -e --env")),
    ("rye", "run"): _E(),
    ("conda", "run"): _E(_f("-n --name -p --prefix --cwd"), chdir=_f("--cwd")),
    ("mamba", "run"): _E(_f("-n --name -p --prefix -a --attach --cwd -e --env"),
                         chdir=_f("--cwd")),
    ("devbox", "run"): _E(_f("-c --config -e --env --env-file")),
}
_GLOBAIS = {"uv": _E(_f("--directory --project -p --python --config-file --cache-dir --color"),
                     chdir=_f("--directory")),
            "pnpm": _E(_f("-C --dir -F --filter --workspace-concurrency --reporter"),
                       chdir=_f("-C --dir")),
            "npm": _E(_f("-w --workspace --prefix --workspaces-update")),
            "poetry": _E(_f("-C --directory -P --project"), chdir=_f("-C --directory")),
            "pdm": _E(_f("-p --project")), "conda": _E(_f("-c --channel")), "mamba": _E(),
            "yarn": _E(), "pipx": _E(), "hatch": _E(_f("-e --env")), "rye": _E(), "devbox": _E(_f(
                "-c --config -e --env --env-file"))}
# `nix develop -c CMD`, `nix shell PACOTES -c CMD`, `nix run PACOTE -- CMD`: o comando é o que vem
# depois do marcador.
_NIX_MARCADORES = {"develop": _f("-c --command"), "shell": _f("-c --command"), "run": _f("--")}
# `doppler run [--] cmd`: o par (programa, subcomando) roda o resto; o número é de posicionais
# do wrapper antes do comando quando não há `--` (`direnv exec DIR cmd`, `aws-vault exec PERFIL`).
_PARES_QUE_EXECUTAM = {("doppler", "run"): 0, ("op", "run"): 0, ("mise", "exec"): 0,
                       ("mise", "x"): 0, ("direnv", "exec"): 1, ("saml2aws", "exec"): 0,
                       ("dotenvx", "run"): 0, ("infisical", "run"): 0, ("aws-vault", "exec"): 1}
_GLOB = re.compile(r"[*?\[]")
_PALAVRAS_RESERVADAS = frozenset({"{", "}", "!", "if", "then", "else", "elif", "do", "while",
                                  "until"})
# `coproc NOME { ...; }`: o NOME só existe quando vem seguido de um comando composto.
_ABRE_COMPOSTO = _PALAVRAS_RESERVADAS | {"for", "case", "select"}
# Binários que rodam o applet do argumento seguinte (`busybox rm x` é `rm x`).
_MULTIPLEXADORES = frozenset({"busybox", "toybox"})
# rtk: estes subcomandos rodam o resto como comando; os do mapa trocam de nome (`rtk lint --fix`
# é `eslint --fix`); qualquer outro (`rtk git ...`) é o próprio programa de mesmo nome.
_RTK_EXECUTA_O_RESTO = frozenset({"proxy", "err", "test", "summary"})
_RTK_APLICATIVOS = {"lint": "eslint"}
_FIM_DO_PARALLEL = frozenset({":::", "::::", ":::+", "::::+"})


def _pula_opcoes(argv, i, spec, valores):
    """Pula as opções do wrapper a partir de argv[i]; devolve o índice do primeiro não-opção."""
    while i < len(argv) and argv[i].startswith("-") and len(argv[i]) > 1:
        if argv[i] == "--":
            return i + 1
        if argv[i] in spec.com_dois or argv[i] in spec.com_tres:
            i += 3 if argv[i] in spec.com_dois else 4
            continue
        i = _le_opcao(argv, i, spec.com_valor | spec.texto_shell, valores)
    return min(i, len(argv))


def _opcoes_soltas(argv, i, spec, valores):
    """`su user -c 'cmd'`: a opção do comando pode vir depois de um posicional."""
    for k in range(i, len(argv)):
        if argv[k].startswith("-"):
            _pula_opcoes(argv, k, spec, valores)


def _pula_rtk(argv, i, nomes):
    """`rtk proxy X` roda X; `rtk lint` roda o eslint; `rtk git ...` roda o git."""
    nomes.append("rtk")
    sub = argv[i] if i < len(argv) else ""
    if sub in _RTK_EXECUTA_O_RESTO:
        return argv, i + 1
    if sub == "run":  # `rtk run 'linha'` é um `sh -c`
        return argv[:i] + ["sh", "-c", " ".join(argv[i + 1:])], i
    if sub in _RTK_APLICATIVOS:
        return argv[:i] + [_RTK_APLICATIVOS[sub]] + argv[i + 1:], i
    return argv, i


def _pula_sintaxe(argv, i, nomes):
    """Pula o que não é o comando em argv[i]: `VAR=x`, palavra reservada, `function NOME`,
    `coproc [NOME]`, `busybox`/`toybox` e `rtk`. (argv, índice seguinte), ou None se é comando."""
    tok = argv[i]
    if _ATRIBUICAO.match(tok) or tok in _PALAVRAS_RESERVADAS:
        return argv, i + 1
    if tok == "function":
        return argv, i + 2  # a palavra e o nome; o corpo (`{ ...; }`) segue sendo analisado
    if tok == "coproc":
        nomes.append(tok)
        tem_nome = i + 2 < len(argv) and argv[i + 2] in _ABRE_COMPOSTO
        return argv, i + (2 if tem_nome else 1)
    nome = os.path.basename(tok)
    if nome in _MULTIPLEXADORES:
        nomes.append(nome)
        return argv, i + 1
    par = (nome, argv[i + 1] if i + 1 < len(argv) else "")
    if par in _PARES_QUE_EXECUTAM:
        nomes.append(nome)
        return argv, _depois_do_par(argv, i + 2, _PARES_QUE_EXECUTAM[par])
    return _pula_rtk(argv, i + 1, nomes) if nome == "rtk" else None


def _depois_do_par(argv, i, posicionais):
    """Índice do comando de `doppler run [opções] -- cmd` (depois do `--`) ou, sem `--`, depois
    das flags e dos posicionais do wrapper."""
    if "--" in argv[i:]:
        return argv.index("--", i) + 1
    while i < len(argv) and argv[i].startswith("-"):
        i += 1
    return min(i + posicionais, len(argv))


def _com_nome_expandido(argv, i):
    """O nome do comando como o shell o vê: `=git` (zsh) vira `git`. As chaves (`{git,push} x`)
    já vêm expandidas de `tokeniza`; glob no nome (`gi[t]`) fica: ver `nomes_do_glob`."""
    if len(argv[i]) > 1 and argv[i][0] == "=" and argv[i][1] != "=":
        return argv[:i] + [argv[i][1:]] + argv[i + 1:]
    return argv


def nomes_do_glob(token, conhecidos):
    """Programas de `conhecidos` que um nome de comando com glob (`/usr/bin/gi[t]`, `g?t`) pode
    ser; [] se o nome não tem glob. A guarda decide: tratar como o programa ou falhar fechado."""
    nome = os.path.basename(token)
    if not _GLOB.search(nome):
        return []
    return sorted(n for n in conhecidos if fnmatch.fnmatchcase(n, nome))


def _texto_do_resto(resto):
    """O que `watch X`/`ssh host X` rodam (o resto, como texto de shell); `parallel CMD ::: A B`
    roda CMD com cada item e, sem CMD, cada item é o próprio comando."""
    corte = next((k for k, a in enumerate(resto) if a in _FIM_DO_PARALLEL), len(resto))
    comando = " ".join(resto[:corte])
    itens = [a for a in resto[corte + 1:] if a not in _FIM_DO_PARALLEL][:_MAXIMO_DE_ITENS]
    if not itens:
        return [comando]
    if not comando:
        return itens
    return [comando.replace("{}", item) if "{}" in comando else f"{comando} {item}"
            for item in itens]


def _depois_do_marcador_nix(argv, i):
    """`nix develop|shell -c CMD`, `nix run PACOTE -- CMD`: índice do CMD, ou None (`nix build`,
    `nix develop` sem `-c`, `nix run PACOTE` sem `--`: o próprio `nix` segue sendo o comando)."""
    for k in range(i + 1, len(argv)):
        if argv[k] in _NIX_MARCADORES:
            marcadores = _NIX_MARCADORES[argv[k]]
            achou = next((m for m in range(k + 1, len(argv)) if argv[m] in marcadores), None)
            return None if achou is None else achou + 1
    return None


def _subcomando(argv, i, valores):
    """(spec, índice depois do subcomando) se argv[i] é `uv run`, `pnpm exec`, `conda run`...;
    senão None. As opções do programa antes do subcomando entram em `valores`."""
    nome = os.path.basename(argv[i])
    globais = _GLOBAIS.get(nome)
    if globais is None:
        return None
    j = _pula_opcoes(argv, i + 1, globais, valores)
    spec = _SUBCOMANDOS.get((nome, argv[j] if j < len(argv) else ""))
    return (spec, j + 1) if spec else None


def _sem_ambiente_do_hatch(argv, i, nome):
    """`hatch run test:pytest` roda `pytest` no ambiente `test`."""
    if nome == "hatch" and i < len(argv) and ":" in argv[i] and not argv[i].startswith(("/", ".")):
        return argv[:i] + [argv[i].split(":", 1)[1]] + argv[i + 1:]
    return argv


def _mudancas_de_cwd(valores, spec):
    """Diretórios que as opções `chdir` do wrapper (`env -C`, `sudo -D`) põem como cwd."""
    return [valores[o] for o in spec.chdir if valores.get(o)]


def _sem_envoltorios(argv):
    """(comando real, nomes dos wrappers, textos de shell embutidos, replstr do xargs ou None,
    diretórios que o próprio wrapper adotou como cwd: `env -C`, `sudo -D`).

    replstr: None sem xargs; "" com xargs sem `-I` (itens vão para o fim); senão o `-I R`.
    """
    i, nomes, textos, xargs, diretorios = 0, [], [], None, []
    while i < len(argv):
        argv = _com_nome_expandido(argv, i)
        pulado = _pula_sintaxe(argv, i, nomes)
        if pulado:
            argv, i = pulado
            continue
        nome = os.path.basename(argv[i])
        if nome == "nix" and (depois := _depois_do_marcador_nix(argv, i)) is not None:
            nomes.append(nome)
            i = depois
            continue
        valores = {}
        achou = _subcomando(argv, i, valores)
        spec, inicio = achou if achou else (_ENVOLTORIOS.get(nome), i + 1)
        if spec is None:
            break
        nomes.append(nome)
        if achou:
            diretorios += _mudancas_de_cwd(valores, _GLOBAIS[nome])
            valores = {}
        i = _pula_opcoes(argv, inicio, spec, valores)
        i = _pula_opcoes(argv, min(i + spec.posicionais, len(argv)), spec, valores)
        if achou:
            argv = _sem_ambiente_do_hatch(argv, i, nome)
        diretorios += _mudancas_de_cwd(valores, spec)
        if spec.resto == "ignorado":
            _opcoes_soltas(argv, i, spec, valores)
        textos += [valores[o] for o in spec.texto_shell if valores.get(o)]
        if nome == "xargs":
            xargs = valores.get("-I") or ""
        if spec.resto == "texto":
            return [], nomes, textos + _texto_do_resto(argv[i:]), xargs, diretorios
        if spec.resto == "ignorado":
            return [], nomes, textos, xargs, diretorios
    return argv[i:], nomes, textos, xargs, diretorios


# --- find -------------------------------------------------------------------------------------

_FIND_PREFIXO = frozenset({"-H", "-L", "-P"})
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_FIM_DO_EXEC = frozenset({";", "+", _MARCADOR})


def caminhos_do_find(args):
    """Caminhos que um `find` (args sem o próprio `find`) alcança, para avaliar escrita:
    `<início>/<valor do -name>` ou `<início>/*`. Sem início explícito, o início é `.`."""
    i = 0
    while i < len(args) and (args[i] in _FIND_PREFIXO or args[i].startswith(("-O", "-D"))):
        i += 2 if args[i] == "-D" else 1
    inicios = []
    while i < len(args) and not args[i].startswith(("-", "(", "!")) and args[i] != _MARCADOR:
        inicios.append(args[i])
        i += 1
    padrao = next((args[k + 1] for k in range(i, len(args) - 1)
                   if args[k] in ("-name", "-iname")), "*")
    return [os.path.join(inicio, padrao) for inicio in inicios or ["."]]


def _execs_do_find(args):
    """argv de cada `-exec/-execdir/-ok ... ;|+`, com `{}` trocado pelo caminho do find."""
    alvo = caminhos_do_find(args)[0]
    execs, atual = [], None
    for a in args:
        if atual is None:
            atual = [] if a in _FIND_EXEC else None
        elif a in _FIM_DO_EXEC:
            execs.append(atual)
            atual = None
        else:
            atual.append(a.replace("{}", alvo))
    if atual:
        execs.append(atual)
    return [e for e in execs if e]


_FIND_GRAVA = {"-fprint": 1, "-fprint0": 1, "-fprintf": 1, "-fls": 1}  # a 1ª palavra é o arquivo


def alvos_de_escrita_do_find(args):
    """Arquivos em que o `find` grava por conta própria: `-fprint F`, `-fprint0 F`, `-fprintf F
    FORMATO` e `-fls F` (ele abre F para escrita, como um `> F`). Vem de `args` sem o `find`."""
    return [args[k + 1] for k, a in enumerate(args[:-1]) if a in _FIND_GRAVA]


# `fd -x|-X|--exec|--exec-batch CMD ... [;]` roda CMD por arquivo (-x) ou uma vez com todos (-X).
_FD_EXEC = re.compile(r"^(?:--exec(?:-batch)?|-[HIusigFaLp01q]*[xX])$")
_FD_COM_VALOR = frozenset({
    "-e", "--extension", "-t", "--type", "-E", "--exclude", "-d", "--max-depth", "--min-depth",
    "--exact-depth", "-S", "--size", "-c", "--color", "-j", "--threads", "--changed-within",
    "--changed-before", "--newer", "--older", "-o", "--owner", "--base-directory",
    "--path-separator", "--search-path", "--ignore-file", "-l", "--max-results", "--format",
    "--and", "--strip-cwd-prefix", "--hyperlink", "--gen-completions"})
_FD_MARCA = re.compile(r"\{(/\.|//|/|\.)?\}")
_FD_NOME_DO_ARQUIVO = frozenset({"/", "/."})


def _partes_do_fd(args):
    """(argv de cada comando de `-x/-X/--exec/--exec-batch`, args do fd sem eles)."""
    comandos, fora, atual = [], [], None
    for a in args:
        if atual is not None:
            if a in _FIM_DO_EXEC:
                comandos.append(atual)
                atual = None
            else:
                atual.append(a)
        elif _FD_EXEC.match(a):
            atual = []
        else:
            fora.append(a)
    if atual is not None:
        comandos.append(atual)
    return comandos, fora


def _execs_do_fd(args):
    """argv de cada comando que o fd roda, com o marcador (`{}`, `{.}`, `{/}`, `{//}`, `{/.}`)
    trocado pelo caminho que o fd alcança (`<pasta>/*`); sem marcador o fd acrescenta o caminho."""
    comandos, fora = _partes_do_fd(args)
    posicionais = separa_opcoes(fora, _FD_COM_VALOR)[0]
    pasta = (posicionais[1:] or ["."])[0]
    caminho = os.path.join(pasta, "*")

    def troca(m):
        marca = m.group(1) or ""
        return pasta if marca == "//" else "*" if marca in _FD_NOME_DO_ARQUIVO else caminho
    return [[_FD_MARCA.sub(troca, a) for a in c] if any(_FD_MARCA.search(a) for a in c)
            else c + [caminho] for c in comandos if c]


# --- o que o comando executa por dentro -------------------------------------------------------

PROFUNDIDADE_MAXIMA = 5  # bash -c / eval / $(...) aninhados (mesmo limite do Codex)
_MAXIMO_DE_COMANDOS = 500
_MAXIMO_DE_ITENS = 20
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ash", "ksh", "mksh"})
_FLAG_SHELL_C = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")
_OPCOES_SHELL_COM_VALOR = frozenset({"-o", "+o", "-O", "+O", "--rcfile", "--init-file"})
_INTERPRETADOR = re.compile(r"^(python[\d.]*|perl|ruby|node|nodejs|php|bun|deno)$")
_CHAMADA_DE_SHELL = re.compile(
    r"""\b(?:system|popen|execSync|exec|spawnSync|check_output|check_call|getoutput|"""
    r"""getstatusoutput|run|call|Popen|shell_exec|passthru)\s*\(\s*(['"])(.*?)(?<!\\)\1""", re.S)


def _heredocs(texto):
    """([(delimitador entre aspas, corpo)], texto sem os corpos — a linha do terminador fica,
    para que `tokeniza` reconheça o fim do heredoc). Leitura tolerante: heredoc sem terminador
    leva o resto do texto como corpo, e `tokeniza` do texto devolvido levanta (ilegível)."""
    varredura = _Varredura(texto, estrito=False).executa()
    return varredura.corpos, varredura.resultado(com_terminadores=True)


def _parentese_que_fecha(texto, inicio):
    profundidade, aspas, i = 1, "", inicio
    while i < len(texto):
        c = texto[i]
        if c == "\\" and aspas != "'":
            i += 1
        elif aspas:
            aspas = "" if c == aspas else aspas
        elif c in "'\"":
            aspas = c
        elif c == "(":
            profundidade += 1
        elif c == ")":
            profundidade -= 1
            if profundidade == 0:
                return i
        i += 1
    return len(texto)


def _extrai_substituicoes(texto, ignora_aspas=False):
    """(texto com `$(...)`, crases e `<(...)`/`>(...)` trocados por SUBSTITUICAO, conteúdos).
    `ignora_aspas`: corpo de heredoc sem aspas no delimitador, onde aspas são literais."""
    saida, internos, aspas, i, n = [], [], "", 0, len(texto)
    while i < n:
        c, prox = texto[i], texto[i + 1:i + 2]
        if c == "\\" and aspas != "'":
            saida.append(texto[i:i + 2])
            i += 2
            continue
        if aspas == "'":
            aspas = "" if c == "'" else aspas
        elif c == '"' and not ignora_aspas:
            aspas = "" if aspas == '"' else '"'
        elif c == "'" and not aspas and not ignora_aspas:
            aspas = "'"
        elif c == "#" and not aspas and not ignora_aspas and (i == 0 or texto[i - 1] in _INICIO_DE_PALAVRA):
            fim = texto.find("\n", i)  # comentário (`# it's`): a aspa dele não abre string
            fim = n if fim == -1 else fim
            saida.append(texto[i:fim])
            i = fim
            continue
        elif prox == "(" and (c == "$" or (c in "<>" and not aspas)):
            fim = _parentese_que_fecha(texto, i + 2)
            internos.append(texto[i + 2:fim])
            saida.append(SUBSTITUICAO)
            i = fim + 1
            continue
        elif c == "`":
            fim = texto.find("`", i + 1)
            fim = n if fim == -1 else fim
            internos.append(texto[i + 1:fim])
            saida.append(SUBSTITUICAO)
            i = fim + 1
            continue
        saida.append(c)
        i += 1
    return "".join(saida), internos


def _argv_de(segmento):
    return _sem_envoltorios(sem_redirecoes(segmento)[0])[0]


def _impresso_por_echo(textos):
    """O que `echo X`/`printf X` imprimem: o texto que `eval "$(...)"` ou `... | sh` executaria."""
    saidas = []
    for texto in textos:
        try:
            segs = segmentos(tokeniza(texto))
        except ValueError:
            continue
        for argv in map(_argv_de, segs):
            if argv and os.path.basename(argv[0]) in ("echo", "printf"):
                saidas.append(" ".join(argv[1:]))
    return saidas


def _script_posicional(argumentos):
    """True se o shell recebe um arquivo de script (então não lê comandos do stdin)."""
    i = 0
    while i < len(argumentos):
        a = argumentos[i]
        i += 1
        if a in _OPCOES_SHELL_COM_VALOR:
            i += 1
        elif a == "-s":
            return False
        elif not a.startswith(("-", "+")):
            return True
    return False


def _textos_do_stdin(segmento, anterior, corpos):
    """Texto que um shell sem `-c` nem script lê do stdin: heredoc, here-string ou `echo ... |`."""
    textos = []
    if "<<<" in segmento:
        k = segmento.index("<<<")
        textos += segmento[k + 1:k + 2]
    if "<<" in segmento or (anterior and "<<" in anterior):
        textos += [corpo for _, corpo in corpos]
    if anterior:
        textos += _impresso_por_echo([shlex.join(_argv_de(anterior))])
    return textos


def _textos_do_shell(args, segmento, anterior, corpos, ecos):
    for k, arg in enumerate(args):
        if _FLAG_SHELL_C.match(arg):
            texto = args[k + 1] if k + 1 < len(args) else ""
            return [texto] + (ecos if SUBSTITUICAO in texto else [])
    if _script_posicional(args):
        return []
    return _textos_do_stdin(segmento, anterior, corpos)


_LE_STDIN = frozenset({"/dev/stdin", "-", "/dev/fd/0", "/proc/self/fd/0"})


def _textos_do_source(args, segmento, anterior, corpos, ecos):
    """`source <(echo X)`/`. <(echo X)` rodam o que o echo imprime; `. /dev/stdin` lê o stdin."""
    if not args:
        return []
    if SUBSTITUICAO in args[0]:
        return list(ecos)
    return _textos_do_stdin(segmento, anterior, corpos) if args[0] in _LE_STDIN else []


def _acao_do_trap(args):
    """O comando de `trap 'cmd' SINAL...` (o shell o roda quando o sinal chega), ou ""."""
    if args[:1] == ["--"]:
        args = args[1:]
    if not args or args[0].startswith("-"):
        return ""  # `trap -p`, `trap -l` e `trap - EXIT` (restaura o padrão) não rodam nada
    return args[0]


def _textos_internos(argv, segmento, anterior, corpos, ecos):
    """Textos de shell que o comando executa: `bash -c X`, `eval X`, `trap X SINAL`, stdin do
    shell, `find -exec`, `system("X")` de interpretador e `$(echo X)` em posição de comando."""
    nome, args = os.path.basename(argv[0]), argv[1:]
    textos = list(ecos) if SUBSTITUICAO in argv[0] else []
    if nome in ("eval", "trap"):
        texto = " ".join(args) if nome == "eval" else _acao_do_trap(args)
        return textos + [texto] + (ecos if SUBSTITUICAO in texto else []) if texto else textos
    if nome in ("source", "."):
        return textos + _textos_do_source(args, segmento, anterior, corpos, ecos)
    if nome == "find":
        gravados = [shlex.join(["tee", f]) for f in alvos_de_escrita_do_find(args)]
        return textos + [shlex.join(e) for e in _execs_do_find(args)] + gravados
    if nome in ("fd", "fdfind"):
        return textos + [shlex.join(e) for e in _execs_do_fd(args)]
    if _INTERPRETADOR.match(nome):
        return textos + [m.group(2) for m in _CHAMADA_DE_SHELL.finditer(" ".join(args))]
    if nome in _SHELLS:
        return textos + _textos_do_shell(args, segmento, anterior, corpos, ecos)
    return textos


def _itens_do_pipe(anterior):
    """Itens que o xargs lê do stdin: args de `echo`/`printf`, caminhos do `find`, ou `*`."""
    argv = _argv_de(anterior) if anterior else []
    nome = os.path.basename(argv[0]) if argv else ""
    if nome == "echo":
        itens = [p for a in argv[1:] if not a.startswith("-") for p in a.split()]
    elif nome == "printf":
        itens = [p for a in argv[2:] for p in a.split()]
    elif nome == "find":
        itens = caminhos_do_find(argv[1:])
    else:
        itens = []
    return itens[:_MAXIMO_DE_ITENS] or ["*"]


def _aplica_xargs(argv, replstr, anterior):
    """O(s) comando(s) que o xargs roda: `-I R` troca R por cada item; sem `-I`, acrescenta."""
    if replstr is None:
        return [argv]
    itens = _itens_do_pipe(anterior)
    argv = argv or ["echo"]
    if replstr:
        return [[a.replace(replstr, item) for a in argv] for item in itens]
    return [argv + itens]


class ComandoEfetivo(NamedTuple):
    """Um comando que o shell de fato roda, já sem wrappers."""
    argv: list            # sem `VAR=x`, wrappers, palavras reservadas e redirecionamentos
    segmento: list        # tokens originais do comando simples (COM os redirecionamentos)
    cwd: Optional[str]    # cwd estimado (`cd x &&` anteriores); None se não foi informado
    envoltorios: tuple    # wrappers descartados, na ordem (ex.: ("sudo", "xargs"))
    profundidade: int     # 0 = texto original; 1+ = dentro de bash -c/eval/$(...)/heredoc
    atribuicoes: tuple = ()  # `VAR=x` antes do comando real, inclusive as do `env` (`env -i GIT_DIR=x git`)


def _atribuicoes_antes_do_comando(argv_completo, argv):
    """`VAR=x` que precedem o comando real (as do início e as que vêm depois de `env`)."""
    prefixo = argv_completo[:len(argv_completo) - len(argv)]
    return tuple(t for t in prefixo if _ATRIBUICAO.match(t))


def _anota(ilegiveis, motivo):
    if ilegiveis is not None:
        ilegiveis.append(motivo)


def _shell_sem_script_literal(argv, replstr):
    """True se `xargs ... sh -c` roda um script que só o stdin dá: `-c` sem script (`xargs sh -c`:
    o primeiro item é o script) ou script que é o próprio `-I R` (`xargs -I{} sh -c {}`)."""
    if replstr is None or not argv or os.path.basename(argv[0]) not in _SHELLS:
        return False
    for k, arg in enumerate(argv[1:], start=1):
        if _FLAG_SHELL_C.match(arg):
            texto = argv[k + 1] if k + 1 < len(argv) else None
            return texto is None or bool(replstr and texto.strip().startswith(replstr))
    return False


def _restaura_corpos(corpos, restaura_pai):
    """Corpos de heredoc com as marcas do nível de cima trocadas pelos corpos de verdade."""
    if restaura_pai is None:
        return corpos
    return [(entre_aspas, restaura_pai(corpo)) for entre_aspas, corpo in corpos]


def _expande(texto, cwd, profundidade, saida, ilegiveis, restaura_pai=None):
    if profundidade == 0 and "\0" in texto:
        return _anota(ilegiveis, NUL)
    if profundidade > PROFUNDIDADE_MAXIMA:
        return _anota(ilegiveis, ANINHADO_DEMAIS)
    if len(saida) >= _MAXIMO_DE_COMANDOS:
        return _anota(ilegiveis, COMANDOS_DEMAIS)
    corpos, sem_corpos = _heredocs(texto)
    corpos = _restaura_corpos(corpos, restaura_pai)
    externo, substituicoes = _extrai_substituicoes(sem_corpos)
    try:
        tokens = tokeniza(externo)
    except ValueError:
        return _anota(ilegiveis, ASPAS_MALFORMADAS)
    ecos = _impresso_por_echo(substituicoes) if substituicoes else []
    pendentes = [(s, cwd) for s in substituicoes]
    for entre_aspas, corpo in corpos:
        if not entre_aspas:
            pendentes += [(s, cwd) for s in _extrai_substituicoes(corpo, ignora_aspas=True)[1]]
    pilha, abertos = [], []  # pilha do pushd; (cwd, pilha) de cada `(` ainda aberto
    for segmento, anterior, separador in _itens_do_comando(tokens):
        if segmento is None:  # `(` abre um subshell: o `cd` de dentro some ao fechar o `)`
            for c in separador:
                if c == "(":
                    abertos.append((cwd, list(pilha)))
                elif c == ")" and abertos:
                    cwd, pilha = abertos.pop()
            continue
        argv_completo = sem_redirecoes(segmento)[0]
        argv, nomes, textos, replstr, diretorios = _sem_envoltorios(argv_completo)
        cwd_do_comando = cwd
        for diretorio in diretorios:  # `env -C dir`/`sudo -D dir`: o comando roda em dir
            cwd_do_comando = None if cwd_do_comando is None else resolve(diretorio, cwd_do_comando)
        atribuicoes = _atribuicoes_antes_do_comando(argv_completo, argv)
        prefixo = argv_completo[:len(argv_completo) - len(argv)]
        le_arquivo = any(t in ("-a", "--arg-file") or t.startswith("--arg-file=") for t in prefixo)
        if not le_arquivo and _shell_sem_script_literal(argv, replstr):
            _anota(ilegiveis, SCRIPT_DO_STDIN)
        for comando in _aplica_xargs(argv, replstr, anterior):
            saida.append(ComandoEfetivo(comando, segmento, cwd_do_comando, tuple(nomes),
                                        profundidade, atribuicoes))
            if comando:
                textos = textos + _textos_internos(comando, segmento, anterior, corpos, ecos)
        pendentes += [(t, cwd_do_comando) for t in textos]
        if argv and cwd is not None:
            cwd = cwd_depois_de(argv, cwd, pilha)
    restaura = lambda t: _MARCA_DO_CORPO.sub(  # noqa: E731
        lambda m: corpos[int(m.group(1))][1] if int(m.group(1)) < len(corpos) else m.group(0), t)
    for interno, cwd_interno in pendentes:
        _expande(interno, cwd_interno, profundidade + 1, saida, ilegiveis, restaura)


def expande_comandos(cmd, cwd=None, ilegiveis=None):
    """Cada comando que `cmd` faz o shell rodar, como `ComandoEfetivo`, na ordem de leitura.

    O que é desfeito/expandido:
      - `VAR=x` iniciais, palavras reservadas (`{`, `then`, `do`...) e wrappers com as opções e
        posicionais deles: sudo, env (-i/-u), nice -n, ionice, timeout N, stdbuf, time, exec,
        taskset MÁSCARA, chrt PRIORIDADE, setsid, nohup, command, builtin, unbuffer, flock ARQ,
        xargs, npx, su -c, script -c, nix-shell --run, strace, cross-env, dotenv, noglob,
        nocorrect e repeat N (zsh), os pares `doppler run`, `op run`, `mise exec`, `direnv exec
        DIR`, `saml2aws exec`, `aws-vault exec PERFIL` e `rtk proxy|err|test|summary|run`;
        watch, ssh HOST e parallel rodam o resto como texto de shell (`parallel ::: X` roda X);
      - nome do comando: chaves do bash (`{git,push}` => `git push`) e `=git` do zsh; glob no
        nome fica para a guarda (`nomes_do_glob`); `\\<NL>` junta a palavra sem espaço;
        `$'..'` e `$"..."` viram a string;
      - `xargs`: os itens do stdin são simulados (args de `echo`/`printf` ou caminhos do
        `find` do pipe anterior; desconhecido => `*`). `-I R` troca R; sem `-I`, acrescenta;
      - reanálise recursiva (até PROFUNDIDADE_MAXIMA níveis) do que roda por dentro:
        `bash|sh|zsh|dash... -c X`, `eval X`, `$(...)`, crases, `<(...)`/`>(...)`, heredoc,
        here-string e `echo|printf ... |` para um shell sem `-c`, `find -exec ... ;|+`
        (`{}` vira o caminho do find), `system("X")` em `python -c`/`perl -e`/`node -e` e
        `eval "$(echo X)"`, `source <(echo X)`/`. <(echo X)` e `. /dev/stdin`;
      - `cd`/`pushd` atualizam o `cwd` estimado dos comandos seguintes (se `cwd` foi dado).
    Os `$(...)`/crases do texto externo aparecem como SUBSTITUICAO nos argv (valor dinâmico).
    O próprio comando externo também é listado (`bash -c 'x'` gera `bash -c x` e `x`).
    Comando ilegível: SEM `ilegiveis` levanta ValueError (o motivo é a mensagem; quem chama falha
    fechado); com `ilegiveis` (uma lista), o motivo de cada trecho deixado sem ler é anotado nela
    (ASPAS_MALFORMADAS, ANINHADO_DEMAIS, COMANDOS_DEMAIS, NUL, SCRIPT_DO_STDIN) e a análise segue
    com o que deu para ler.
    """
    saida, motivos = [], [] if ilegiveis is None else ilegiveis
    _expande(cmd, cwd, 0, saida, motivos)
    if ilegiveis is None and motivos:
        raise ValueError(motivos[0])
    return saida


def comandos_efetivos(cmd):
    """argv de cada comando efetivo de `cmd` (ver `expande_comandos`), sem os vazios.

    Ex.: `nice -n 5 sudo -u x bash -c 'git push && rm a'` =>
         [['bash', '-c', 'git push && rm a'], ['git', 'push'], ['rm', 'a']]
    """
    return [c.argv for c in expande_comandos(cmd) if c.argv]


# --- variáveis do próprio comando (API pública: as guardas de escrita e de identidade usam) -----
_REFERENCIA = re.compile(
    r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::?[-=]([^}$`]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_NOME_DE_VARIAVEL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# Valor que dá para pôr no texto do comando sem mudar a sintaxe dele (sem espaço nem aspas).
_VALOR_SEGURO = re.compile(r"^[A-Za-z0-9_./*?@%+,:=~{}$-]*$")
_MKTEMP = re.compile(r"\$\(\s*mktemp(?:\s+-[A-Za-z]+)*\s*\)|`\s*mktemp(?:\s+-[A-Za-z]+)*\s*`")
_LEITORES = _f("read mapfile readarray getopts select")
_DECLARADORES = _f("export declare typeset local readonly")
_SEM_VALOR_FIXO = _f("PWD OLDPWD RANDOM SECONDS LINENO")  # mudam dentro do próprio comando
_MAXIMO_DE_VARIANTES = 20
_PASSADAS_DE_TROCA = 3
# Construções que definem variável por um caminho que `variaveis_do_comando` não enxerga: com elas
# no comando, "não definida" não é garantia e a variável continua dinâmica.
_DEFINE_POR_FORA = re.compile(
    r"\b(?:eval|source|let|getopts|printf\s+-v)\b|(?<![\w$])\.\s|\(\(|:=|\+=|\]=|\bdeclare\s+-n"
    r"|\b(?:export|declare|typeset|local|readonly)\s+[^;&|\n]*[$`]")


def _ligacoes(efetivo):
    """(nome, valor) que um comando efetivo define; valor None = só se sabe em execução."""
    argv = efetivo.argv
    if not argv:
        return [tuple(a.split("=", 1)) for a in efetivo.atribuicoes]
    nome = os.path.basename(argv[0])
    if nome in _DECLARADORES:
        return [tuple(a.split("=", 1)) for a in argv[1:] if _ATRIBUICAO.match(a)]
    if nome == "for" and len(argv) > 1:
        return [(argv[1], v) for v in (argv[3:] if argv[2:3] == ["in"] else []) or [None]]
    if nome in _LEITORES:
        return [(a, None) for a in argv[1:] if _NOME_DE_VARIAVEL.match(a)]
    return []


def variaveis_do_comando(efetivos):
    """{nome: valores possíveis} das variáveis que o comando define: `VAR=x` solto, `export/
    local/declare VAR=x` e a lista literal do `for v in a b`; `read`/`mapfile`/`for` sem lista
    dão None. Vale a união de todas, em qualquer ordem: num laço, a do fim vale na volta seguinte."""
    variaveis = {}
    for efetivo in efetivos:
        for nome, valor in _ligacoes(efetivo) + _herdadas_pelo_corpo(efetivo):
            variaveis.setdefault(nome, set()).add(valor)
    return variaveis


def _herdadas_pelo_corpo(efetivo):
    """`VAR=x` de prefixo (`X=a bash -c '..$X..'`, `env X=a sh -c`, `X=a xargs sh -c`) de um comando
    que roda texto de shell: o corpo, reanalisado em outro nível, enxerga X."""
    argv = efetivo.argv
    if not (efetivo.atribuicoes and argv and _textos_internos(argv, efetivo.segmento, None, [], [])):
        return []
    return [tuple(a.split("=", 1)) for a in efetivo.atribuicoes]


def _valores_conhecidos(nome, variaveis):
    """Valores de `$nome` que dá para pôr no texto, ou None (fica dinâmica)."""
    if nome in variaveis:
        valores = variaveis[nome]
        seguros = None not in valores and all(_VALOR_SEGURO.match(v) for v in valores)
        return sorted(valores) if seguros else None
    if nome in _SEM_VALOR_FIXO:
        return None
    valor = str(os.getuid()) if nome == "UID" else os.environ.get(nome)
    return [valor] if valor and _VALOR_SEGURO.match(valor) else None


def _nao_definidas(nomes, variaveis, comando):
    """Nomes que o shell expande para vazio: nem o comando nem o ambiente (`os.environ`) os
    definem. `$X` vazio como alvo de `>` é "redirecionamento ambíguo": nada é gravado."""
    if _DEFINE_POR_FORA.search(comando):
        return set()
    return {n for n in nomes if n not in variaveis and n not in _SEM_VALOR_FIXO and n != "UID"
            and not os.environ.get(n)}


def _redirecionamento_para_vazia(texto, vazias):
    """Tira `> $X`/`>> $X`/`&> ${X}` de variável vazia sem aspas: o shell recusa ("redirecionamento
    ambíguo") e não grava. Só vale quando a variável é a palavra inteira do alvo."""
    for nome in vazias:
        alvo = rf"(?:\$\{{{nome}\}}|\${nome})"  # sem aspas: com aspas o alvo vazio é o próprio cwd
        texto = re.sub(rf"(?<![<>&\w])(?:\d*|&)>>?\|?[ \t]*{alvo}(?![\w$/.{{}}-])", "", texto)
    return texto


def _entre_aspas_duplas(texto, pos):
    """True se texto[pos] está dentro de `"..."` (contagem simples das aspas duplas antes dele)."""
    antes = texto[:pos]
    return (antes.count('"') - antes.count('\\"')) % 2 == 1


def _troca(texto, escolha, vazias=frozenset()):
    def valor(m):
        nome, padrao = m.group(1) or m.group(3), m.group(2)
        if nome in escolha:
            return escolha[nome]
        if padrao is not None and _VALOR_SEGURO.match(padrao):
            return padrao
        livre = nome in vazias and padrao is None and not _entre_aspas_duplas(m.string, m.start())
        return "" if livre else m.group(0)
    for _ in range(_PASSADAS_DE_TROCA):  # `D=src; F=$D/a.ts` precisa de duas
        novo = _REFERENCIA.sub(valor, texto)
        if novo == texto:
            break
        texto = novo
    return texto


def variantes_do_comando(comando, cwd=None):
    """O comando com as variáveis trocadas pelos valores: as que ele mesmo define e as do
    ambiente, uma variante por combinação (`for f in a b` gera duas). `$(mktemp)` vira um nome
    no TMPDIR. Variável que nem o comando nem o ambiente definem vale vazio, como no shell (`> $X`
    some: redirecionamento ambíguo). Referência de valor só conhecido na execução fica no texto
    (o chamador a trata como dinâmica); mais de _MAXIMO_DE_VARIANTES combinações => o comando
    como veio."""
    comando = _MKTEMP.sub("${TMPDIR:-/tmp}/tmp.mktemp", comando)
    variaveis = variaveis_do_comando(expande_comandos(comando, cwd, []))
    # Todos os nomes citados, inclusive os de `${X:-...$Y}`, que só casam depois de trocar o Y.
    nomes = dict.fromkeys(re.findall(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)", comando))
    vazias = _nao_definidas(nomes, variaveis, comando)
    comando = _redirecionamento_para_vazia(comando, vazias)
    opcoes = {n: v for n in nomes if (v := _valores_conhecidos(n, variaveis))}
    if math.prod(len(v) for v in opcoes.values()) > _MAXIMO_DE_VARIANTES:
        return [comando]
    combinacoes = itertools.product(*opcoes.values())
    return list(dict.fromkeys(_troca(comando, dict(zip(opcoes, c)), vazias) for c in combinacoes))
