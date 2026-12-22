#!/usr/bin/env python3
"""Testes de lib/shell_tokens.py: compatibilidade das funções antigas e a função nova
`comandos_efetivos`/`expande_comandos` (wrappers com opção, shells aninhados, eval, $(...),
crases, heredoc/here-string/pipe para shell, xargs e find -exec).

Rodar: python3 plugins/forge/hooks/tests/test_shell_tokens.py
"""
import os
import shlex
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))

from shell_tokens import (  # noqa: E402
    comandos_efetivos, expande_comandos, segmentos, sem_prefixos, separa_opcoes, tokeniza,
)

casos, falhas = [], []


def caso(nome):
    def registra(fn):
        casos.append((nome, fn))
        return fn
    return registra


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def contem(cmd, argv):
    efetivos = comandos_efetivos(cmd)
    ok(argv in efetivos, f"{cmd!r}: esperava {argv} em {efetivos}")


@caso("tokeniza e sem_prefixos mantêm o comportamento para entradas simples")
def _compat():
    ok(tokeniza("git commit -m 'a b' && echo x > f")
       == ["git", "commit", "-m", "a b", "&&", "echo", "x", ">", "f"], "tokens simples mudaram")
    ok(sem_prefixos(["sudo", "FOO=1", "git", "push"]) == (["FOO=1"], ["git", "push"]),
       "sem_prefixos mudou")
    ok(segmentos(tokeniza("a | b && c ; d")) == [["a"], ["b"], ["c"], ["d"]], "segmentos mudou")
    ok(tokeniza("grep 'cat > x' f") == ["grep", "cat > x", "f"], "string citada virou operador")


@caso("F7: ANSI-C quoting é decodificado")
def _ansi_c():
    ok(tokeniza("echo x > $'src/a.ts'") == ["echo", "x", ">", "src/a.ts"], "$'..' simples")
    ok(tokeniza("tee $'src/a\\x2ets'") == ["tee", "src/a.ts"], "$'..' com \\x")
    ok(tokeniza("echo \"$'x'\"") == ["echo", "$'x'"], "$'..' entre aspas duplas é literal")


@caso("P1: comentário e pontuação escapada não viram comando/operador")
def _comentario_e_escape():
    ok(tokeniza("echo ola # cat > src/a.ts") == ["echo", "ola"], "comentário não removido")
    ok(tokeniza("echo a#b") == ["echo", "a#b"], "# no meio da palavra não é comentário")
    ok(">" not in tokeniza("echo x \\> src/a.ts"), "\\> virou redirecionamento")
    ok(tokeniza("echo '# não é comentário'") == ["echo", "# não é comentário"], "# entre aspas")


@caso("separa_opcoes lê agrupamentos, valor anexo e opção longa com =")
def _separa_opcoes():
    pos, val = separa_opcoes(["-sSLo", "out", "url"], {"-o"})
    ok(pos == ["url"] and val["-o"] == "out" and "-L" in val, f"agrupamento: {pos} {val}")
    pos, val = separa_opcoes(["--output=x", "-oy", "--", "-z"], {"-o", "--output"})
    ok(pos == ["-z"] and val["--output"] == "x" and val["-o"] == "y", f"anexo/--: {pos} {val}")


@caso("F3: wrappers com opção e valor são atravessados")
def _wrappers():
    ok(comandos_efetivos("timeout -s KILL 5 git push") == [["git", "push"]], "timeout -s N")
    ok(comandos_efetivos("nice -n 5 ionice -c 3 stdbuf -o0 setsid git push") == [["git", "push"]],
       "nice/ionice/stdbuf/setsid")
    ok(comandos_efetivos("env -i -u HOME FOO=1 sudo -nu root git commit -m x")
       == [["git", "commit", "-m", "x"]], "env -i -u / sudo -nu")
    ok(comandos_efetivos("flock /tmp/l git push") == [["git", "push"]], "flock ARQ")
    for cmd in ("taskset -c 0 git push", "taskset 0x1 git push", "taskset --cpu-list 0-3 git push",
                "chrt -f 99 git push", "chrt -T 5 -D 9 -d 0 git push", "/usr/bin/env -u X git push",
                "command -p git push", "time -p git push", "nohup -- git push"):
        ok(comandos_efetivos(cmd) == [["git", "push"]], f"wrapper: {cmd}")
    crase = comandos_efetivos("echo x # it's\necho `git push`")
    ok(["git", "push"] in crase, f"aspa em comentário não esconde a crase seguinte: {crase}")
    ok(comandos_efetivos("if true; then git push; fi")[1] == ["git", "push"], "then")
    envs = expande_comandos("sudo -n nice -n 5 touch a")[0].envoltorios
    ok(envs == ("sudo", "nice"), f"envoltorios: {envs}")


@caso("F1: bash -c, eval, $(...), crase, heredoc, here-string e pipe para sh são expandidos")
def _aninhados():
    ok(comandos_efetivos("nice -n 5 sudo -u x bash -c 'git push && rm a'")
       == [["bash", "-c", "git push && rm a"], ["git", "push"], ["rm", "a"]], "exemplo da doc")
    for cmd in ("bash -lc 'git push'", "/bin/sh -o pipefail -c 'git push'", "eval 'git push'",
                "eval \"$(echo 'git push')\"", "echo `git push`", "echo \"$(git push)\"",
                "sh <<EOF\ngit push\nEOF", "bash <<< 'git push'", "printf 'git push' | sh",
                "echo 'git push' | bash", "cat <<EOF | sh\ngit push\nEOF",
                "cat > a.md <<EOF\n$(git push)\nEOF", "flock /tmp/l -c 'git push'",
                "su -c 'git push' deploy", "script -qc 'git push' /dev/null",
                "watch -n1 git push", "parallel ::: 'git push'", "npx -c 'git push'",
                "python3 -c \"import os; os.system('git push')\"", "diff <(git push) b"):
        contem(cmd, ["git", "push"])
    # GNU parallel acrescenta cada item ao comando (ou troca o {}): `git push a`, como o shell.
    contem("parallel git push ::: a", ["git", "push", "a"])
    contem("parallel git push {} main ::: origin", ["git", "push", "origin", "main"])


@caso("aninhamento profundo é seguido até o limite e nunca explode")
def _profundidade():
    cmd = "git push"
    for _ in range(4):
        cmd = "bash -c " + shlex.quote(cmd)
    contem(cmd, ["git", "push"])
    profundo = cmd
    for _ in range(4):
        profundo = "eval " + shlex.quote(profundo)
    ok(["git", "push"] not in [c.argv for c in expande_comandos(profundo, None, [])],
       "além do limite deveria parar")
    try:  # R5 F-ORQ-6: sem a lista `ilegiveis`, passar do limite não libera em silêncio
        comandos_efetivos(profundo)
        ok(False, "além do limite deveria levantar ValueError")
    except ValueError:
        pass


@caso("xargs simula os itens do stdin e find -exec vira comando")
def _xargs_find():
    contem("echo origin | xargs git push", ["git", "push", "origin"])
    contem("xargs -I{} cp {} src/", ["cp", "*", "src/"])
    contem("find src -name '*.ts' | xargs sed -i s/a/b/", ["sed", "-i", "s/a/b/", "src/*.ts"])
    contem("find . -name x -exec git add {} +", ["git", "add", "./x"])
    contem("find src -exec tee {} \\;", ["tee", "src/*"])


@caso("cwd estimado segue cd, inclusive dentro de bash -c")
def _cwd():
    efetivos = expande_comandos("cd src && bash -c 'cd lib && touch a'", "/r")
    toque = [c for c in efetivos if c.argv[:1] == ["touch"]]
    ok(toque and toque[0].cwd == "/r/src/lib", f"cwd: {[c.cwd for c in toque]}")


@caso("menção entre aspas, comentário e comando ilegível não viram comando")
def _nao_comandos():
    ok(comandos_efetivos("grep 'git push' x") == [["grep", "git push", "x"]], "menção")
    ok(comandos_efetivos("echo ola # git push") == [["echo", "ola"]], "comentário")
    ok([c.argv for c in expande_comandos("echo 'aberta", None, [])] == [], "ilegível com lista: vazio")
    try:  # R5 F-ORQ-6: sem `ilegiveis`, ilegível levanta (a guarda falha fechada)
        comandos_efetivos("echo 'aberta")
        ok(False, "ilegível sem lista deveria levantar")
    except ValueError:
        pass
    ok(["git", "push"] not in comandos_efetivos("cat <<'EOF' > a.md\ngit push\nEOF"),
       "corpo de heredoc para arquivo não é comando")


@caso("V-F1: function, coproc, busybox/toybox, rtk e trap revelam o comando que rodam")
def _construcoes_vf1():
    for cmd in ("trap 'rm -rf src' EXIT; sleep 1", "trap -- 'rm -rf src' INT TERM"):
        contem(cmd, ["rm", "-rf", "src"])
    for cmd in ("function f { rm src/a.ts; }; f", "function f() { rm src/a.ts; }; f",
                "coproc rm src/a.ts", "coproc C { rm src/a.ts; }", "busybox rm src/a.ts",
                "toybox rm src/a.ts", "rtk proxy rm src/a.ts"):
        contem(cmd, ["rm", "src/a.ts"])
    contem("rtk lint --fix src", ["eslint", "--fix", "src"])
    contem("rtk git status", ["git", "status"])
    ok(expande_comandos("coproc rm a")[0].envoltorios == ("coproc",), "coproc é envoltório")
    ok(sem_prefixos(["coproc", "rm", "a"]) == ([], ["rm", "a"]), "coproc em sem_prefixos")


@caso("V-F1: trap que só ecoa, trap -p/-, e função que só lê não inventam escrita")
def _construcoes_vf1_legitimas():
    ok(comandos_efetivos("trap 'echo fim' EXIT") == [["trap", "echo fim", "EXIT"], ["echo", "fim"]],
       "trap com echo")
    ok(comandos_efetivos("trap - EXIT") == [["trap", "-", "EXIT"]], "trap - restaura o padrão")
    ok(comandos_efetivos("trap -p") == [["trap", "-p"]], "trap -p só lista")
    ok(comandos_efetivos("function f { cat a.ts; }; f") == [["cat", "a.ts"], ["f"]],
       "função que só lê")
    ok(comandos_efetivos("busybox ls src") == [["ls", "src"]], "applet de leitura")


@caso("D24a F-1: heredoc só abre fora de aspas, comentário e aritmética; delimitador é a palavra")
def _heredoc_lido_como_o_shell():
    import shell_tokens as st
    escondidos = ["# grava com <<EOF\necho x > src/a.ts", 'grep -rn "<<EOF" scripts\necho x > src/a.ts',
                  "echo $((1<<n))\necho x > src/a.ts", "(( x = 1<<2 ))\necho x > src/a.ts",
                  "echo ${x:-<<EOF}\necho x > src/a.ts", "cat <<END-X.Y\nbody\nEND-X.Y\necho x > src/a.ts",
                  "cat <<EOF\nE\\\nOF\necho x > src/a.ts\nEOF", "cat <<< 'a b'\necho x > src/a.ts"]
    for cmd in escondidos:
        ok("src/a.ts" in st.tokeniza(cmd), f"linha seguinte some: {cmd!r}")
    dados = ["cat <<EOF\necho x > src/a.ts\nEOF", "cat <<\\EOF > NOTAS.md\ncat > src/a.ts\nEOF",
             "cat <<'EOF' > NOTAS.md\necho x > src/a.ts\nEOF", "cat <<-EOF\n\techo x > src/a.ts\n\tEOF",
             "cat <<A <<'B'\nA0 > src/a.ts\nA\nB0 > src/a.ts\nB", "x=$(cat <<'EOF'\n> src/a.ts\nEOF\n)",
             "cat <<EOF\na\\\\\nEOF"]
    for cmd in dados:
        ok("src/a.ts" not in st.tokeniza(cmd + "\necho fim"), f"corpo virou comando: {cmd!r}")
        ok("fim" in st.tokeniza(cmd + "\necho fim"), f"linha depois do terminador: {cmd!r}")
    ok(st.tokeniza("cat <<'EOF' > NOTAS.md\nx\nEOF") == ["cat", "<<", "EOF", ">", "NOTAS.md"], "controle")
    for cmd in ("cat <<EOF\necho x", "cat <<EOF", "cat <<EOF\n EOF", "cat <<-EOF\n  EOF", "cat << ;"):
        try:
            st.tokeniza(cmd)
            ok(False, f"heredoc sem terminador deveria ser ilegível: {cmd!r}")
        except ValueError:
            pass
    ok(["rm", "x"] in st.comandos_efetivos("bash <<\\EOF\nrm x\nEOF"), "corpo de <<\\EOF para o bash")


# Linear cresce ~4x quando a entrada cresce 4x; quadrático, ~16x. Razão de tempo de CPU não depende
# da velocidade da máquina; o teto absoluto só pega travamento.
_RAZAO_MAXIMA = 10
_PISO_DE_TEMPO = 0.002  # s: abaixo disto a razão é ruído
_TETO_DE_TEMPO = 15.0  # s


def _tempos_de_cpu(fn, pequeno, grande):
    """Melhor de 3 de cada entrada, intercaladas e sem GC."""
    import gc
    import time
    melhores = [float("inf"), float("inf")]
    ligado = gc.isenabled()
    gc.disable()
    try:
        for _ in range(3):
            for i, texto in enumerate((pequeno, grande)):
                gc.collect()
                inicio = time.process_time()
                fn(texto)
                melhores[i] = min(melhores[i], time.process_time() - inicio)
    finally:
        if ligado:
            gc.enable()
    return melhores


def _ok_linear(fn, pequeno, grande, rotulo):
    t1, t4 = _tempos_de_cpu(fn, pequeno, grande)
    medido = f"{rotulo}: N={t1:.4f}s 4N={t4:.4f}s"
    ok(t4 < _TETO_DE_TEMPO, f"lento, {medido}")
    ok(t4 < _RAZAO_MAXIMA * max(t1, _PISO_DE_TEMPO), f"não linear, {medido}")


@caso("D24a F-1: leitura linear (4x a entrada, 130 KB com 30 mil `<<`, custa ~4x)")
def _heredoc_linear():
    import shell_tokens as st

    def tokeniza_tolerante(texto):
        try:
            st.tokeniza(texto)
        except ValueError:
            pass

    def expande(texto):
        st.expande_comandos(texto, None, [])

    def entradas(n):
        return ("<<a " * (30 * n) + "\n" + "b" * (10 * n), "#<<a\n" * (26 * n),
                "cat <<EOF\n" + "x\n" * (65 * n), "cat <<a <<b " * (10 * n) + "\n" + "a\n" * (5 * n),
                "\\\n" * (65 * n))

    for pequeno, grande in zip(entradas(250), entradas(1000)):
        for nome, fn in (("tokeniza", tokeniza_tolerante), ("expande_comandos", expande)):
            _ok_linear(fn, pequeno, grande, f"{nome} {grande[:20]!r}")

    # Uma única palavra gigante: o `shlex` da stdlib monta o token com `+=` (quadrático), então a
    # razão mede só a nossa varredura, e o caminho completo fica sob o teto.
    pequeno, grande = "{a," * 7500, "{a," * 30000
    _ok_linear(st._normaliza, pequeno, grande, "_normaliza '{a,'")
    for fn in (tokeniza_tolerante, expande):
        ok(_tempos_de_cpu(fn, pequeno, grande)[1] < _TETO_DE_TEMPO, "lento: palavra '{a,'")


@caso("D24a NUL e chaves: palavra cortada no NUL e alternativas de {a,b} e {1..3}")
def _nul_e_chaves():
    import shell_tokens as st
    toks = st.tokeniza("echo x > $'src/a.ts\\x00'.md")
    ok("src/a.ts" in toks and "src/a.ts.md" in toks and not any("\0" in t for t in toks), toks)
    ok(not any("\0" in c.argv[-1] for c in st.expande_comandos("cp a $'b\\0c'")), "NUL no argv")
    ok("/tmp/../var/tmp/r/src/a.ts" in st.tokeniza("tee /tmp/{x,../var/tmp/r/src/a.ts}"), "tee")
    ok(st.sem_redirecoes(st.tokeniza("echo x > /tmp/{a,../r/b}"))[1] == ["/tmp/a", "/tmp/../r/b"], "alvo")
    ok(st.comandos_efetivos("cp f{,.bak}") == [["cp", "f", "f.bak"]], "f{,.bak}")
    ok(st.comandos_efetivos("echo a{b,{c,d}}e") == [["echo", "abe", "ace", "ade"]], "aninhada")
    ok(st.comandos_efetivos("echo {1..100000}") == [["echo", "1", "100000"]], "sequência")
    for literal in ("echo '{a,b}'", 'echo "{a,b}"', "echo \\{a,b}", "echo ${x}", "echo {a}", "echo {}"):
        ok(st.tokeniza(literal)[-1] in ("{a,b}", "${x}", "{a}", "{}"), literal)
    ok(st.tokeniza("{ ls; }") == ["{", "ls", ";", "}"], "grupo")
    ok(st.tokeniza("find . -exec rm {} +")[-2:] == ["{}", "+"], "find {}")
    ok(st.alternativas_de_chaves("/tmp/{x,y}") == ["/tmp/x", "/tmp/y"], "API")
    try:
        st.tokeniza("echo " + "{a,b}" * 12)
        ok(False, "expansão gigante deveria ser ilegível")
    except ValueError:
        pass


@caso("D26a: disfarces de shell revelam o comando que rodam (envoltórios, pares, zsh, source)")
def _disfarces_de_shell():
    push, deploy = ["git", "push", "origin", "main"], ["cdk", "deploy"]
    for cmd, argv in [
            ("rtk proxy git push origin main", push), ("rtk run 'git push origin main'", push),
            ("rtk summary cdk deploy", deploy), ("rtk err git push origin main", push),
            ("env -S 'git push origin main'", push), ("env --split-string='cdk deploy'", deploy),
            ("timeout 1e3 git push origin main", push), ("timeout inf cdk deploy", deploy),
            ("function f { git push origin main; }; f", push), ("git $'push' origin main", push),
            ("$'cdk' deploy", deploy), ('git $"push" origin main', push),
            ("{git,push} origin main", push), ("gi\\\nt push origin main", ["git", "push", "origin",
                                                                          "main"]),
            ("git pu\\\nsh origin main", push), ("=git push origin main", push),
            ("noglob git push origin main", push), ("repeat 1 git push origin main", push),
            ("nocorrect git push origin main", push),
            ("$(echo git push origin main)", push), ("`echo cdk deploy`", deploy),
            ('eval "$(echo git push origin main)"', push),
            ("source <(echo git push origin main)", push), (". <(echo cdk deploy)", deploy),
            ("watch -n 60 git push origin main", push),
            ("script -qc 'git push origin main' /dev/null", push), ("flock /tmp/l cdk deploy", deploy),
            ("ssh bastion 'cd app && git push origin main'", push),
            ("ssh -p 22 u@bastion git push origin main", push),
            ("npx cross-env NODE_ENV=prod cdk deploy", deploy), ("npx dotenv -- cdk deploy", deploy),
            ("doppler run -- cdk deploy", deploy), ("op run -- git push origin main", push),
            ("mise exec -- cdk deploy", deploy), ("direnv exec . cdk deploy", deploy),
            ("saml2aws exec -- cdk deploy", deploy), ("dotenvx run -- cdk deploy", deploy),
            ("infisical run -- cdk deploy", deploy), ("aws-vault exec prod -- cdk deploy", deploy),
            ("nix-shell --run 'cdk deploy'", deploy), ("strace -f git push origin main", push),
            ("parallel ::: 'git push origin main'", push), ("/usr/ba[s]h -c 'cdk deploy'",
                                                              None)]:
        if argv:
            contem(cmd, argv)
    ok(["git", "push"] not in comandos_efetivos("ssh bastion uptime"), "ssh de leitura")
    ok(comandos_efetivos("parallel echo ::: a b") == [["echo", "a"], ["echo", "b"]], "parallel echo")
    ok(comandos_efetivos("echo a\\\nb") == [["echo", "ab"]], "`\\<NL>` some sem espaço")
    ok(comandos_efetivos("doppler run -- pnpm build") == [["pnpm", "build"]], "doppler")


@caso("D26a: junta_continuacoes, nomes_do_glob e o parâmetro ilegiveis")
def _continuacao_glob_e_ilegiveis():
    import shell_tokens as st
    ok(st.junta_continuacoes("gi\\\nt") == "git", "junta sem espaço")
    ok(st.junta_continuacoes("a\\\\\nb") == "a\\\\\nb", "barra escapada não junta")
    conhecidos = ["git", "gh", "cdk"]
    ok(st.nomes_do_glob("/usr/bin/gi[t]", conhecidos) == ["git"], "gi[t]")
    ok(st.nomes_do_glob("g?", conhecidos) == ["gh"], "g?")
    ok(st.nomes_do_glob("git", conhecidos) == [], "sem glob")
    achados = []
    st.expande_comandos("echo 'aberta", None, achados)
    ok(achados == [st.ASPAS_MALFORMADAS], achados)
    achados = []
    cmd = "git push"
    for _ in range(st.PROFUNDIDADE_MAXIMA + 2):
        cmd = "bash -c " + shlex.quote(cmd)
    st.expande_comandos(cmd, None, achados)
    ok(st.ANINHADO_DEMAIS in achados, achados)
    achados = []
    st.expande_comandos(" ".join(["$(echo a)"] * 600), None, achados)
    ok(st.COMANDOS_DEMAIS in achados, achados)
    achados = []
    st.expande_comandos("git status", None, achados)
    ok(achados == [], "comando legível não anota nada")


@caso("D26a: variantes_do_comando é API do núcleo (as duas guardas importam dele)")
def _variantes_no_nucleo():
    import shell_tokens as st
    ok(st.variantes_do_comando("D=src; touch $D/a.ts") == ["D=src; touch src/a.ts"], "VAR=x")
    ok(st.variantes_do_comando("for f in a b; do touch $f; done")[0].count("touch") == 1, "for")
    ok(st.variantes_do_comando("touch $NAO_DEFINIDA_XYZ") == ["touch "], "não definida vale vazio")
    ok(st.variantes_do_comando("read X; touch $X") == ["read X; touch $X"], "read fica dinâmica")


@caso("R5: NUL cru, limite de reanálise, heredoc em string, xargs sh -c, envoltórios, cwd e variável vazia")
def _r5_nucleo():
    import shell_tokens as st

    def levanta(cmd, motivo):
        try:
            st.expande_comandos(cmd, "/r")
        except ValueError as erro:
            return motivo in str(erro)
        return False

    def efetivos(cmd, cwd="/r"):
        return [(e.argv, e.cwd, e.segmento) for e in st.expande_comandos(cmd, cwd)]

    # F-NUL: NUL cru torna o comando ilegível (tokeniza e expande); `$'..\\0..'` segue como antes
    for cmd in ("git comm\0it -m x", "pn\0pm dev", "echo x > src/a.t\0s"):
        ok(levanta(cmd, st.NUL), f"NUL deveria levantar: {cmd!r}")
        achados = []
        st.expande_comandos(cmd, None, achados)
        ok(achados == [st.NUL], achados)
    ok(comandos_efetivos("echo ok") == [["echo", "ok"]], "controle sem NUL")
    st.expande_comandos("echo x > $'a.ts\\x00'.md", "/r")  # `\\x00` escapado em $'..': não levanta
    # F-ORQ-6: sem a lista, ilegível levanta; com a lista, só anota
    fundo = "echo x > src/a.ts"
    for _ in range(6):
        fundo = "bash -c " + shlex.quote(fundo)
    ok(levanta(fundo, st.ANINHADO_DEMAIS), "6 níveis de bash -c")
    achados = []
    st.expande_comandos(fundo, "/r", achados)
    ok(st.ANINHADO_DEMAIS in achados, achados)
    ok(comandos_efetivos("bash -c 'echo ok'") == [["bash", "-c", "echo ok"], ["echo", "ok"]], "controle")
    # F-ORQ-2: heredoc no corpo de `bash -c` e de `$(...)` é analisado, com o redirecionamento
    for cmd in ("bash -c 'cat > src/a.ts <<EOF\nx\nEOF'", "echo $(cat > src/a.ts <<EOF\nx\nEOF\n)",
                "op run -- sh -c 'cat > src/a.ts <<EOF\nx\nEOF'"):
        interno = [e for e in efetivos(cmd) if e[0] == ["cat"]]
        ok(interno and st.sem_redirecoes(interno[0][2])[1] == ["src/a.ts"], f"alvo perdido: {cmd!r}")
    ok(["rm", "x"] in comandos_efetivos("echo $(sh <<EOF\nrm x\nEOF\n)"), "corpo de heredoc em $(...)")
    ok(["cat"] in comandos_efetivos("git commit -m \"$(cat <<'EOF'\nfix: don't (x\nEOF\n)\""), "msg de commit")
    ok(comandos_efetivos("cat <<EOF\nx\nEOF") == [["cat"]], "controle: heredoc simples")
    # F-ORQ-3: xargs sh -c sem script literal (o script vem do stdin) é ilegível
    for cmd in ("echo 'echo x > src/a.ts' | xargs -0 sh -c", "echo y | xargs -I{} sh -c {}",
                "echo y | xargs -I{} bash -c '{}'", "echo y | xargs bash -c"):
        ok(levanta(cmd, st.SCRIPT_DO_STDIN), f"xargs sem script literal: {cmd!r}")
    ok(["rm", "a"] in comandos_efetivos("echo a | xargs -I{} sh -c 'rm {}'"), "script literal segue lido")
    ok(st.expande_comandos("xargs -a /tmp/cmds sh -c", "/r") != [], "xargs -a arquivo: não é do stdin")
    ok(["echo", "a"] in comandos_efetivos("echo a | xargs -I{} echo {}"), "controle: xargs -I{} echo {}")
    # F-ORQ-4: envoltórios novos
    embrulhados = ["proxychains tee a", "proxychains4 -q -f c.conf tee a", "fakeroot -u tee a",
                   "unshare -r -m --propagation private tee a", "firejail --net=none tee a",
                   "bwrap --ro-bind / / --setenv A B --dev /dev tee a", "chronic -e tee a",
                   "systemd-run --user -P --wait tee a", "devbox run tee a", "nix develop -c tee a",
                   "nix develop --command tee a", "nix shell nixpkgs#jq nixpkgs#git -c tee a",
                   "nix run nixpkgs#coreutils -- tee a", "uv run --with x tee a", "uv run --directory d tee a",
                   "pnpm exec tee a", "pnpm -r exec tee a", "npm exec -- tee a", "yarn exec tee a",
                   "bunx tee a", "poetry run tee a", "pipx run --spec x tee a", "corepack tee a",
                   "pdm run tee a", "hatch run test:tee a", "rye run tee a", "conda run -n x tee a",
                   "mamba run -n x tee a"]
    for cmd in embrulhados:
        ok(["tee", "a"] in [c.argv[:2] for c in st.expande_comandos(cmd, "/r")] or
           ["tee", "a"] in comandos_efetivos(cmd), f"envoltório não desembrulhado: {cmd!r}")
    ok(comandos_efetivos("uv run pytest") == [["pytest"]], "controle: uv run pytest")
    ok(comandos_efetivos("pnpm dev") == [["pnpm", "dev"]], "pnpm dev segue o comando")
    ok(comandos_efetivos("nix build .#x") == [["nix", "build", ".#x"]], "nix build segue o comando")
    # F-ID-3: env -C/sudo -D mudam o cwd do comando efetivo
    ok(efetivos("env -C src ls") == [(["ls"], "/r/src", ["env", "-C", "src", "ls"])], efetivos("env -C src ls"))
    ok([e[1] for e in efetivos("env --chdir=/x git commit")] == ["/x"], "env --chdir")
    ok([e[1] for e in efetivos("sudo -D sub tee a")] == ["/r/sub"], "sudo -D")
    ok([e[1] for e in efetivos("sudo --chdir=/y git push")] == ["/y"], "sudo --chdir")
    ok([e[1] for e in efetivos("env -C a env -C b ls")] == ["/r/a/b"], "encadeado")
    ok([e[1] for e in efetivos("env -C d bash -c 'ls'")] == ["/r/d", "/r/d"], "o bash -c herda")
    ok([e[1] for e in efetivos("cd q && env -C d ls")][-1] == "/r/q/d", "cd + env -C")
    ok([e[1] for e in efetivos("env ls")] == ["/r"], "controle: env sem -C")
    # variável não definida: vazia (como o shell); `> $X` vazio não grava
    os.environ["HOME"] = "/home/teste"
    os.environ.pop("SAIDA_R5", None)
    ok(st.variantes_do_comando("cmd > $SAIDA_R5") == ["cmd "], st.variantes_do_comando("cmd > $SAIDA_R5"))
    ok(st.variantes_do_comando("bash -c 'echo x > $SAIDA_R5'") == ["bash -c 'echo x '"], "aninhado")
    ok(st.variantes_do_comando("cmd > $SAIDA_R5 2>&1") == ["cmd  2>&1"], "fd depois")
    ok(st.variantes_do_comando('cmd > "${SAIDA_R5}"') == ['cmd > "${SAIDA_R5}"'], "entre aspas: dinâmica")
    ok(st.variantes_do_comando('tee "$SAIDA_R5"') == ['tee "$SAIDA_R5"'], "tee entre aspas: dinâmica")
    ok(st.variantes_do_comando("cmd > $HOME/x.log") == ["cmd > /home/teste/x.log"], "controle: HOME")
    ok(st.variantes_do_comando("cmd > $SAIDA_R5/x") == ["cmd > /x"], "dentro do caminho vale vazio")
    ok(st.variantes_do_comando("read X; cmd > $X") == ["read X; cmd > $X"], "read: dinâmica")
    ok(st.variantes_do_comando("cmd > $(mktemp)") != [], "controle: mktemp")
    ok(st.variantes_do_comando('eval "$L"; cmd > $S') == ['eval "$L"; cmd > $S'], "eval: dinâmica")


def _cwd_de(cmd, comando, base="/r/x"):
    """cwd estimado do último comando efetivo cujo argv[0] é `comando`."""
    return [e.cwd for e in expande_comandos(cmd, base, []) if e.argv[:1] == [comando]][-1]


@caso("R6: cd dentro de ( ... ) volta ao fechar o subshell")
def _():
    ok(_cwd_de("(cd ../com && git log -1); git commit -m x", "git") == "/r/x", "commit no cwd original")
    ok(_cwd_de("(cd a; (cd b); y); z", "y") == "/r/x/a", "aninhado: y vê só o cd de a")
    ok(_cwd_de("(cd a; (cd b); y); z", "z") == "/r/x", "z volta ao original")
    ok(_cwd_de("echo $(cd a; ls); z", "z") == "/r/x", "$( ) não vaza o cd")
    ok(_cwd_de("(cd sub && make); ls", "ls") == "/r/x", "controle: ls roda no original")
    ok(_cwd_de("(cd sub && make)", "make") == "/r/x/sub", "controle: make roda em sub")
    ok(_cwd_de("cd sub && make", "make") == "/r/x/sub", "cd no nível do comando persiste")
    ok(_cwd_de("{ cd sub; }; ls", "ls") == "/r/x/sub", "{ ...; } persiste")


@caso("R6: pushd empilha e popd desempilha")
def _():
    ok(_cwd_de("pushd a; pushd b; x", "x") == "/r/x/a/b", "dois pushd")
    ok(_cwd_de("pushd a; pushd b; popd; x", "x") == "/r/x/a", "popd volta a a")
    ok(_cwd_de("pushd a; popd; x", "x") == "/r/x", "popd volta ao original")
    ok(_cwd_de("pushd a; popd; popd; x", "x") == "/r/x", "popd sem pilha não muda")
    ok(_cwd_de("(pushd a; popd); (pushd b); x", "x") == "/r/x", "pilha do subshell some")
    ok(_cwd_de("pushd -n a; x", "x") == "/r/x", "pushd -n não muda o cwd")


@caso("R6: VAR=x de prefixo e `env VAR=x` chegam ao corpo reanalisado")
def _():
    import shell_tokens as st
    esperado = ["X=src bash -c 'echo x > src/a.ts'"]
    ok(st.variantes_do_comando("X=src bash -c 'echo x > $X/a.ts'") == esperado, "prefixo + bash -c")
    ok(st.variantes_do_comando("env X=src bash -c 'echo x > $X/a.ts'") == ["env X=src bash -c 'echo x > src/a.ts'"], "env")
    ok(st.variantes_do_comando("F=src/a.ts xargs sh -c 'echo x > $F'") == ["F=src/a.ts xargs sh -c 'echo x > src/a.ts'"], "xargs sh -c")
    ok(st.variantes_do_comando("X=src nohup bash -c 'echo x > $X/a.ts'") == ["X=src nohup bash -c 'echo x > src/a.ts'"], "nohup")
    ok(st.variantes_do_comando("X=1 bash -c 'echo $X'") == ["X=1 bash -c 'echo 1'"], "controle: sem escrita")
    # a atribuição de prefixo vale só para o comando dela: sem corpo de shell, não define a variável
    os.environ.pop("Y_R6", None)
    ok(st.variantes_do_comando("Y_R6=src ls; cat > $Y_R6/a") == ["Y_R6=src ls; cat > /a"], "prefixo de comando simples não vaza")


@caso("R6: fd -x/-X/--exec/--exec-batch reanalisa o comando como o -exec do find")
def _():
    ok(["tee", "src/*"] in comandos_efetivos("fd . src -x tee {}"), comandos_efetivos("fd . src -x tee {}"))
    ok(["sh", "-c", "echo x > src/*"] in comandos_efetivos("fd . src -X sh -c 'echo x > {}'"), "-X")
    ok(["rm", "*"] in comandos_efetivos("fd --exec rm {/} \\; foo"), "--exec com terminador")
    ok(["rm", "./*"] in comandos_efetivos("fd -e ts --exec-batch rm"), "--exec-batch sem marcador")
    ok(["cat", "./*"] in comandos_efetivos("fd -Hx cat"), "-Hx")
    ok(comandos_efetivos("fd -e ts") == [["fd", "-e", "ts"]], "controle: fd sem -x")
    ok(comandos_efetivos("fd -e x pattern src") == [["fd", "-e", "x", "pattern", "src"]], "controle: -e x é valor")


@caso("R6: find -fprint/-fprint0/-fprintf/-fls expõem o arquivo gravado")
def _():
    import shell_tokens as st
    ok(st.alvos_de_escrita_do_find(["."] + ["-fprint", "out.txt"]) == ["out.txt"], "-fprint")
    ok(st.alvos_de_escrita_do_find(["-fprint0", "a", "-fls", "b"]) == ["a", "b"], "-fprint0 e -fls")
    ok(st.alvos_de_escrita_do_find([".", "-fprintf", "f", "%p"]) == ["f"], "-fprintf")
    ok(["tee", "src/a.ts"] in comandos_efetivos("find . -fprint src/a.ts"), "aparece como tee")
    ok(["tee", "f"] in comandos_efetivos("find . -fprintf f '%p'"), "-fprintf como tee")
    ok(st.alvos_de_escrita_do_find([".", "-name", "x", "-print"]) == [], "controle: -print")
    ok(comandos_efetivos("find . -name x -print") == [["find", ".", "-name", "x", "-print"]], "controle: sem tee")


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
