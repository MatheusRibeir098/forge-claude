#!/usr/bin/env python3
"""Guarda do `dev`: subir a aplicação, abrir navegador/E2E, tirar screenshot e bater na app por
HTTP é papel do `tester`, não do `dev`.

POR QUE: sem esta regra o `dev` valida a si mesmo (juiz em causa própria) e alonga a invocação,
e as invocações longas são as mais caras (o contexto é reenviado a cada turno). O `dev` MANTÉM
tsc/build/lint, teste unitário e qualquer script próprio — é o `build_ok` que ele reporta.

COMO: o comando é expandido por `lib/shell_tokens.py` (`comandos_efetivos`): segmentos (`&&`, `;`,
`|`, `&`...), wrappers (`nice -n`, `timeout N`, `xargs`, `env -i`...) e o que roda por dentro
(`bash -c`, `eval`, `$(...)`, heredoc para shell). Cada comando efetivo é analisado pelo seu
INÍCIO: o programa executado e os argumentos que mudam o que ele faz. Texto dentro de aspas ou
em argumento de outro programa nunca casa (`git commit -m "..."`,
`grep -rn screenshot src/`, `cat playwright.config.ts`, `pnpm add -D playwright`).

Quem decide é `sobe_app(tokens)`: recebe os tokens de UM comando simples e devolve o motivo ou
None. Shell aninhado que só aparece depois de um lançador (`pnpm exec bash -c "..."`) é
reanalisado por `_analisa_texto`, com a mesma expansão da lib.

FALHA FECHADO: comando que o shlex não lê (`echo it's fine; pnpm dev`, `pnpm dev '`) não libera
tudo: é quebrado por linha/`;`/`&&`/`|`... e o trecho ainda ilegível passa por uma checagem
textual conservadora (`_analisa_ilegivel`). Erro inesperado na análise de um comando legível
também nega; só payload ilegível (JSON quebrado, `command` que não é texto) passa.
Limite conhecido: texto ilegível que só aparece dentro de here-string/heredoc/pipe para shell é
ignorado pela lib (o de `bash -c`/`eval` é reanalisado aqui e cai na checagem textual).

O QUE CONTA COMO SUBIR A APP: binário/subcomando de servidor, script de pacote com nome de
servidor (`dev*`, `start*`, `serve`, `server`, `api`, `backend`, `web`, `api:dev`), alvo de
`make`/`just`/`task` (`dev`, `serve`, `start`, `run-server`, `up`), `docker compose up`,
`docker run -p`, gerenciador de processos (`pm2 start`, `foreman|overmind|honcho start`,
`concurrently`, `run-p`, `run-s`, `npm-run-all`, `node --run`: o alvo segue a regra dos scripts de
`npm run`) e script que é PONTO DE ENTRADA de servidor: arquivo `server.*`/`api.*` ou a própria
pasta (`node dist/server.js`, `node src/server`) e `server.*`, `main.*`, `index.*`, `app.*`,
`start.*` dentro de uma pasta `server/` ou `api/` (`tsx src/server/index.ts`). Dentro dessas pastas,
caminho com `scripts/`, `seed`, `migrat`, `backfill`, `fixture`, `.test.`, `.spec.` ou `types` é
tarefa de apoio e passa (`tsx src/server/db/seed.ts`, `node dist/api/scripts/seed.js`).
SERVIÇO DE APOIO é trabalho legítimo do `dev` (banco, cache, mock de nuvem para rodar teste):
`compose up -d postgres-test` (nome com radical de apoio ou terminado em `-test`/`-local`, e
nenhum serviço nomeado que seja a app), `docker run -p 5432:5432 postgres:16` (imagem com radical
de apoio) e sonda de espera `nc -z host porta` / `nc host porta` em porta de apoio (5432, 6379...).
Cliente HTTP em host local nega com porta fixa, em variável
(`localhost:$PORT`, `${PORT:-3000}`) ou sem porta; código inline (`python -c`, `node -e`,
`bun -e`, `deno eval`) nega se cria servidor OU cita host local (`localhost`, `127.x.x.x`,
`0.0.0.0`, `[::1]`).
LIMITE (de propósito): runners genéricos NÃO são negados — `go run .`, `cargo run`,
`python main.py`, `uv run main.py`, `node dist/index.js`, `bun run src/index.ts`. O `dev` precisa
rodar a CLI que está construindo, e pelo comando não há como separar CLI de servidor.
LIMITE: PowerShell (o `PreSkillShellCommand` também chega com `tool_name: "PowerShell"`) sai em
silêncio: a guarda só sabe analisar shell POSIX, e esta máquina não tem pwsh para validar uma
análise de PowerShell.

Age só em PreToolUse/PreSkillShellCommand, de subagente `dev` do Forge pela regra única de
`lib/papeis.py` (`dev`, `forge:dev`, `forge:Dev`, `plugin:forge:dev`, `forge-dev`; `outro:dev`
e `forge-visual:*` ficam de fora). Cobre Bash e Monitor (`tool_input.command`, mesmo shell, e o
`tool_input.ws.url` do Monitor por WebSocket), WebFetch em localhost e MCP de navegador. O hooks.json chama `guarda-dev-servidor.sh`, que só
sobe o Python quando o payload tem `agent_id` (a sessão-raiz sai sem pagar a partida do Python).
"""
import ipaddress
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))

from papeis import papel_do_forge  # noqa: E402
from saida_hook import motivo_de_falha, nega  # noqa: E402
from shell_tokens import (eh_redirecao, expande_comandos, sem_prefixos, tokeniza,  # noqa: E402
                          variantes_do_comando)

MAX_ANINHAMENTO = 3
AJUDA = {"--version", "-V", "--help", "-h"}
PALAVRAS_DE_SHELL = {"if", "then", "else", "elif", "do", "while", "until", "!", "{"}

# Flags que consomem o argumento seguinte (`--filter web`, `-C app`), por família de comando.
VALOR_GERENCIADOR = {"--filter", "-F", "-C", "--dir", "--prefix", "--cwd", "--workspace",
                     "--registry", "--loglevel", "--reporter", "--filter-prod"}
VALOR_LANCADOR = {"-p", "--package", "-c", "--call", "--node-options", "--registry", "--with",
                  "--python", "--from", "--directory", "--project", "--env-file", "--extra",
                  "--group", "-w", "--workspace"}
VALOR_FERRAMENTA = {"--app", "-A", "--config", "-c", "--cwd", "--root", "--mode", "--host",
                    "--port", "--project", "--configuration", "-n", "--namespace", "--context",
                    "--kubeconfig"}
# Monorepo (`lerna run`, `nx run-many`, `turbo run`): flags que consomem o argumento seguinte.
VALOR_MONOREPO = VALOR_FERRAMENTA | {"--scope", "--ignore", "--concurrency", "--since", "--filter",
                                     "--filter-prod", "-F", "--projects", "--exclude",
                                     "--batch-size", "--output-logs", "--cache-dir", "--env-mode"}
# ssh: opções de uma letra que consomem um valor (`-L` abre túnel, `-o LocalForward=` também).
VALOR_SSH = frozenset("bcDEeFIiJLlmOopQRSWwB")
VALOR_NODE = {"-r", "--require", "--import", "--loader", "--experimental-loader",
              "--conditions", "-C"}
VALOR_PYTHON = {"-W", "-X", "-Q"}
VALOR_TIMEOUT = {"-k", "-s", "--kill-after", "--signal"}

GERENCIADORES = {"pnpm", "npm", "yarn", "bun"}
LANCADORES = {"npx", "bunx", "pnpx", "uvx"}
RODADORES_PYTHON = {"uv", "poetry", "pipenv", "pdm", "rye", "hatch"}
ENVOLTORIOS = {"setsid", "stdbuf", "ionice", "chrt", "unbuffer"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
NODE_LIKE = {"node", "nodejs", "bun", "tsx", "ts-node", "ts-node-esm", "deno"}
EXT_SCRIPT = (".py", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx")
STEMS_SERVIDOR = {"server", "app"}
SCRIPTS_SERVIDOR = {"dev", "start", "serve", "preview", "develop"}
# Só sobem a app como nome inteiro (`api`) ou com sufixo de servidor (`api:dev`): `api:generate`
# e `web:build` são codegen/build.
SCRIPTS_SERVIDOR_EXATOS = {"server", "api", "backend", "web"}
# Pasta ou nome de script que indica servidor (`src/server/index.ts`, `dist/api.js`).
SEGMENTOS_SERVIDOR = {"server", "api"}
TESTE_NO_NOME = re.compile(r"(?:^test_|[._-](?:test|spec)$)")
# Entrada de servidor dentro de `server/` ou `api/`; o que é apoio (seed, migração, tipos, teste).
ENTRADAS_DE_SERVIDOR = {"server", "main", "index", "app", "start"}
APOIO_NO_CAMINHO = re.compile(r"scripts/|seed|migrat|backfill|fixture|\.test\.|\.spec\.|types")
# make/just/task: alvos que sobem a app e flags que consomem o argumento seguinte.
EXECUTORES_DE_ALVO = {"make", "gmake", "just", "task"}
ALVOS_SERVIDOR = {"dev", "serve", "start", "run-server", "up"}
VALOR_EXECUTOR = {"-C", "--directory", "-f", "--file", "--makefile", "-I", "--include-dir",
                  "-o", "--old-file", "-W", "--what-if", "--justfile", "-d", "--dir", "-t",
                  "--taskfile", "--working-directory"}
# docker/podman: flags globais e do compose que consomem o argumento seguinte.
CONTEINERES = {"docker", "podman"}
VALOR_DOCKER = {"--context", "-c", "-H", "--host", "--config", "-l", "--log-level", "-f",
                "--file", "-p", "--project-name", "--profile", "--env-file",
                "--project-directory", "--ansi", "--progress", "--parallel"}
PUBLICA_PORTA = re.compile(r"--publish(?:-all)?(?:=.*)?|-[a-zA-Z]*[pP](?:\d.*)?")
# `compose up -d postgres`: subir só serviços de apoio (banco, cache, fila) não sobe a app.
# O nome casa por padrão: contém um radical de apoio ou termina em -test/-local.
RADICAIS_DE_APOIO = ("postgres", "mysql", "maria", "redis", "valkey", "mongo", "dynamo",
                     "localstack", "minio", "rabbit", "kafka", "zookeeper", "elastic",
                     "opensearch", "mail", "memcache", "clickhouse", "wiremock", "mock",
                     "keycloak", "cache", "queue", "database")
# Radicais curtos só valem como palavra do nome (`test-db`, `pgadmin`), não no meio (`feedback`).
RADICAIS_CURTOS = ("db", "pg", "s3")
# Se o nome tem uma destas palavras é a app, mesmo com `-test` (`web`, `api-db`).
PALAVRAS_DA_APP = {"web", "app", "api", "frontend", "backend", "server", "ui", "site"}
PORTAS_DE_APOIO = {"5432", "3306", "6379", "27017", "9200", "9300", "5672", "15672", "4566",
                   "9000", "11211", "2181", "9092", "8983", "1025", "8025"}
VALOR_NC = {"-w", "-p", "-s", "-i", "-q", "-I", "-O", "-T", "-X", "-x", "-P"}
VALOR_RUN = VALOR_DOCKER | {
    "-e", "--env", "-v", "--volume", "--name", "--network", "--net", "-u", "--user", "-w",
    "--workdir", "--entrypoint", "--label", "--restart", "-m", "--memory", "--cpus", "--platform",
    "--mount", "--add-host", "--hostname", "--cap-add", "--cap-drop", "--expose", "--publish",
    "--ulimit", "--device", "--link", "--dns", "--shm-size", "--tmpfs", "--health-cmd",
    "--health-interval", "--log-driver", "-a", "--attach", "--gpus", "--ip", "--pid", "--cpuset-cpus"}
LETRAS_COM_VALOR = "pevuwlm"
# Gerenciadores de processo: `pm2 start`, `foreman start`...
GERENCIADORES_DE_PROCESSO = {"pm2": {"start", "restart", "reload"}, "foreman": {"start"},
                             "overmind": {"start"}, "honcho": {"start"}}
VALOR_PROCFILE = {"-f", "--procfile", "-d", "--root", "-e", "--env", "-p", "--port", "-m",
                  "--formation", "-t", "--timeout", "-s", "--socket", "-c", "--config"}
# run-p/run-s/npm-run-all: os alvos são scripts do package.json (mesma regra do `npm run`).
EXECUTORES_DE_SCRIPTS = {"run-p", "run-s", "npm-run-all", "npm-run-all2"}
VALOR_RUN_ALL = {"--max-parallel"}
# concurrently: cada argumento posicional é um comando (ou `npm:script`).
VALOR_CONCURRENTLY = {"-n", "--names", "-c", "--prefix-colors", "-p", "--prefix", "-m",
                      "--max-processes", "--kill-signal", "--restart-tries", "--restart-after",
                      "-s", "--success", "--timestamp-format", "--prefix-length", "-l",
                      "--teardown", "--default-input-target", "--hide", "-t", "-k"}
ATALHO_CONCURRENTLY = re.compile(r"^(?:npm|pnpm|yarn|bun|deno):(.+)$")
# Flags de `compose up` / `compose run` que consomem o argumento seguinte.
VALOR_COMPOSE_UP = VALOR_DOCKER | {"--scale", "--timeout", "-t", "--attach", "--no-attach",
                                   "--pull", "--wait-timeout", "--exit-code-from"}
VALOR_COMPOSE_RUN = {"-e", "--env", "-v", "--volume", "-u", "--user", "-w", "--workdir",
                     "--entrypoint", "--name", "-l", "--label", "--cap-add", "--cap-drop",
                     "--env-from-file", "--pull"}

# Sobem a aplicação em qualquer invocação (exceto pedido de ajuda/versão).
SEMPRE_SOBE = {
    "nodemon", "ts-node-dev", "uvicorn", "gunicorn", "hypercorn", "daphne", "waitress-serve",
    "serve", "http-server", "live-server", "browser-sync", "json-server", "webpack-dev-server",
    "rackup", "puma", "pm2-runtime", "pm2-dev",
}
# Sobem a aplicação quando o primeiro subcomando é um destes.
SUBCOMANDOS_SERVIDOR = {
    "next": {"dev", "start"}, "nuxt": {"dev", "preview", "start"}, "nuxi": {"dev", "preview"},
    "astro": {"dev", "preview"}, "ng": {"serve", "s", "e2e"}, "webpack": {"serve", "s"},
    "remix": {"dev"}, "expo": {"start"}, "gatsby": {"develop", "serve"},
    "storybook": {"dev"}, "vitepress": {"dev", "serve", "preview"},
    "docusaurus": {"start", "serve"}, "wrangler": {"dev"}, "vercel": {"dev"},
    "netlify": {"dev"}, "nx": {"serve", "dev"}, "flask": {"run"}, "fastapi": {"dev", "run"},
    "streamlit": {"run"}, "mkdocs": {"serve"}, "jekyll": {"serve", "s"},
    "hugo": {"server", "serve"}, "rails": {"server", "s"}, "vue-cli-service": {"serve"},
    "react-scripts": {"start"}, "django-admin": {"runserver"}, "deno": {"serve", "run"},
    "caddy": {"run", "file-server"},
    # túneis e emuladores locais que expõem ou abrem uma app
    "kubectl": {"port-forward"}, "oc": {"port-forward"}, "ngrok": {"http", "tcp", "tls", "start"},
    "cdk": {"watch"}, "serverless": {"offline"}, "sls": {"offline"},
    "firebase": {"emulators:start"}, "supabase": {"start"}, "localstack": {"start"},
}
# Sobem a aplicação, a não ser que um destes argumentos esteja presente (`vite build`).
SERVIDOR_EXCETO = {"vite": {"build", "optimize"}, "parcel": {"build"}}
MODULOS_PYTHON_SERVIDOR = {"http.server", "uvicorn", "gunicorn", "hypercorn", "daphne",
                           "aiohttp.web"}

# Navegadores e drivers: qualquer invocação (exceto ajuda/versão) abre navegador.
NAVEGADORES = {
    "chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome", "firefox",
    "geckodriver", "chromedriver", "selenium", "selenium-side-runner", "msedge",
    "microsoft-edge", "brave-browser", "xdg-open", "wkhtmltoimage", "wkhtmltopdf", "mcp-chrome",
    "chrome-headless-shell", "lighthouse", "pa11y", "scrot", "maim", "grim",
}
# Ferramentas de E2E: só estes subcomandos NÃO abrem navegador (instalar, versão).
E2E_SUBCOMANDOS_LIVRES = {
    "playwright": {"install", "install-deps", "uninstall"},
    "cypress": {"install", "verify", "version", "info", "cache"},
    "puppeteer": {"browsers"},
}
CLIENTES_HTTP = {"curl", "wget", "http", "https", "xh", "httpie"}
# Clientes TCP crus: o host vem solto (`nc -z localhost 3000`) ou num endereço (`TCP:localhost:80`).
CLIENTES_TCP = {"nc", "ncat", "netcat", "socat", "telnet", "grpcurl", "websocat"}
# curl: `--resolve nome:porta:ENDERECO` e `--connect-to` desviam a conexão para o endereço dado.
FLAGS_DE_DESVIO = ("--resolve", "--connect-to")
FLAGS_DE_SOCKET = ("--unix-socket", "--abstract-unix-socket")

# Alvo de URL ou `host[:porta]`: esquema, usuário e caminho opcionais; o host pode estar entre
# colchetes (IPv6). A porta pode ser variável (`localhost:$PORT`, `${PORT:-3000}`).
ALVO_URL = re.compile(
    r"^(?P<esquema>[a-z][a-z0-9+.\-]*://)?(?:[^/@\s]*@)?"
    r"(?P<host>\[[^\]\s]*\]|[^/:?#\s\[\]]+)"
    r"(?P<porta>:(?:\d+|\$\{?[\w:-]+\}?))?(?:[/?#].*)?$", re.I)
# Host dentro de um endereço composto (`TCP:localhost:80`, `x.test:80:127.0.0.1`, `ws://h:1`).
CANDIDATO_A_HOST = re.compile(
    r"(?:^|(?<=[:,=/@]))(\[[^\]\s]*\]|[^:,=/@\s\[\]]+)(?=$|[:,/])")
DEV_TCP = re.compile(r"/dev/(?:tcp|udp)/([^/\s]+)/")
# Host local citado em código inline (`fetch('http://localhost:3000')`, `('127.0.0.1', 80)`).
HOST_LOCAL_EM_CODIGO = re.compile(
    r"(?<![\w.\-])(?:localhost|127(?:\.\d{1,3}){1,3}|0\.0\.0\.0|2130706433|0x7f[0-9a-f]{6})"
    r"(?![\w\-])|\[(?:::1|::ffff:[0-9a-f.:]+)\]", re.I)
CODIGO_SERVIDOR = re.compile(
    r"http\.server|createServer|serve_forever|uvicorn\.run|\.listen\(|app\.run\(|socketserver")
MCP_NAVEGADOR = re.compile(r"^mcp__[\w\-]*(?:chrome|playwright|puppeteer|browser)[\w\-]*__", re.I)

MENSAGEM = (
    "Subir servidor, rodar browser/E2E, tirar screenshot ou bater na app por HTTP é papel do "
    "`tester`, não seu. Entregue o que você implementou com `build_ok` (pode e deve rodar "
    "tsc/build/lint e teste unitário) e devolva `comandos_para_subir` — o Forge invoca o "
    "`tester`, que valida em contexto limpo e descartável. Validar aqui dobra o tamanho da sua "
    "invocação, e o contexto reenviado é o maior custo do loop."
)
MENSAGEM_ERRO_DE_ANALISE = (
    "A guarda do `dev` não conseguiu analisar este comando e, na dúvida, negou. Reescreva-o de "
    "forma mais simples (sem aspas desbalanceadas nem aninhamento exótico). " + MENSAGEM
)
# Eventos que trazem um comando a ponto de rodar: a chamada de ferramenta e o comando injetado
# por skill (`!`cmd`` no SKILL.md), que dispara PreSkillShellCommand e não PreToolUse.
EVENTOS_DE_COMANDO = ("PreToolUse", "PreSkillShellCommand")

# Ferramentas que rodam `tool_input.command` no shell (o Monitor usa o mesmo ambiente do Bash).
FERRAMENTAS_DE_SHELL = {"Bash", "Monitor"}
# Fronteiras de comando usadas só quando o texto não tokeniza (análise por linha, `;`, `&&`...).
SEPARADORES_TEXTUAIS = re.compile(r"\n|;|&&|\|\|?|&|\(|\)|`|\$\(")


# ---------------------------------------------------------------------------------------
# Utilidades de argumentos
# ---------------------------------------------------------------------------------------

def _nome(token):
    return os.path.basename(token).lower()


def _eh_flag(token):
    return token.startswith("-") and len(token) > 1 and token != "--"


def _pede_ajuda(args, versao_curta=False):
    """`--help`/`--version`. `-v` só vale para binários (`vite -v`); num script é "verbose"."""
    return any(a in AJUDA or (versao_curta and a == "-v") for a in args)


def _indice_primeiro_posicional(args, com_valor):
    """Índice do primeiro argumento que não é flag nem valor de flag; -1 se não houver."""
    pular = False
    for i, a in enumerate(args):
        if pular:
            pular = False
        elif _eh_flag(a):
            pular = a in com_valor
        elif a != "--":
            return i
    return -1


def _posicionais(args, com_valor=frozenset()):
    saida, resto = [], list(args)
    while True:
        i = _indice_primeiro_posicional(resto, com_valor)
        if i < 0:
            return saida
        saida.append(resto[i])
        resto = resto[i + 1:]


def _a_partir_do_programa(args, com_valor):
    """`--yes vite --port 3` -> `vite --port 3` (flags do lançador ficam para trás)."""
    i = _indice_primeiro_posicional(args, com_valor)
    return args[i:] if i >= 0 else []


# ---------------------------------------------------------------------------------------
# Host local: o host é normalizado antes de comparar (inet_aton, IPv6, ponto final, *.localhost)
# ---------------------------------------------------------------------------------------

def _ipv4_inet_aton(host):
    """(inteiro de 32 bits, nº de partes) do IPv4 em qualquer forma do `inet_aton` (`127.1`,
    `0x7f000001`, `2130706433`, `0177.0.0.1`); None se o texto não for um IPv4."""
    partes = host.split(".")
    if not 1 <= len(partes) <= 4:
        return None
    valores = []
    for parte in partes:
        if re.fullmatch(r"0x[0-9a-f]*", parte):
            valores.append(int(parte[2:] or "0", 16))
        elif re.fullmatch(r"0[0-7]*", parte):
            valores.append(int(parte, 8))
        elif re.fullmatch(r"[1-9]\d*", parte):
            valores.append(int(parte))
        else:
            return None
    *iniciais, ultimo = valores
    if any(v > 255 for v in iniciais) or ultimo >= 256 ** (5 - len(valores)):
        return None
    ip = ultimo
    for posicao, valor in enumerate(iniciais):
        ip |= valor << (8 * (3 - posicao))
    return ip, len(partes)


def _ipv6_local(host):
    """`::1`, `::` e o IPv4 embutido (`::ffff:127.0.0.1`, `::127.0.0.1`) em 127/8 ou 0/8."""
    try:
        ip = int(ipaddress.IPv6Address(host.split("%")[0]))
    except ValueError:
        return False
    return ip >> 32 in (0, 0xFFFF) and (ip & 0xFFFFFFFF) >> 24 in (127, 0)


def eh_host_local(host, firme=True):
    """O host é a máquina local: `localhost`, `*.localhost`, 127/8, 0/8 (`0`, `0.0.0.0`) ou ::1,
    em qualquer escrita (hex, decimal, octal, forma curta, ponto final, IPv4 mapeado em IPv6).
    `firme=False` (argumento solto, sem esquema nem porta) ignora o que também é um número comum
    (`--max-time 0.5`, `--retry 3`): só vale 127/8, ou 4 partes em 0/8 (`0.0.0.0`)."""
    host = host.strip().lower().rstrip(".")
    if host.startswith("[") and host.endswith("]"):
        return _ipv6_local(host[1:-1])
    if ":" in host:
        return _ipv6_local(host)
    if host == "localhost" or host.endswith(".localhost"):
        return True
    achado = _ipv4_inet_aton(host)
    if achado is None:
        return False
    ip, partes = achado
    primeiro_octeto = ip >> 24
    return primeiro_octeto == 127 or (primeiro_octeto == 0 and (firme or partes == 4))


def _eh_url_local(texto):
    """URL ou `host[:porta]` apontando para a máquina local (Bash e WebFetch)."""
    achado = ALVO_URL.match(texto)
    if not achado:
        return False
    firme = bool(achado["esquema"] or achado["porta"])
    return eh_host_local(achado["host"], firme)


def _endereco_local(texto):
    """Algum host de um endereço composto (`TCP:localhost:80`, `ws://localhost:1`, `x:80:[::1]`)
    é local. O argumento inteiro também conta como host solto (`nc 127.1 80`, `telnet ::1`)."""
    if eh_host_local(texto, firme=False):
        return True
    return any(eh_host_local(c, firme=False) for c in CANDIDATO_A_HOST.findall(texto))


# ---------------------------------------------------------------------------------------
# Envoltórios: VAR=x, sudo, nohup, timeout 30, setsid, `then`, `do`...
# ---------------------------------------------------------------------------------------

def _sem_envoltorios(tokens):
    while tokens:
        _, tokens = sem_prefixos(tokens)
        if not tokens:
            break
        cabeca = _nome(tokens[0])
        if tokens[0] in PALAVRAS_DE_SHELL:
            tokens = tokens[1:]
        elif cabeca == "timeout":  # o primeiro posicional é a duração
            tokens = _a_partir_do_programa(tokens[1:], VALOR_TIMEOUT)[1:]
        elif cabeca in ENVOLTORIOS:
            tokens = _a_partir_do_programa(tokens[1:], set())
        else:
            break
    return tokens


# ---------------------------------------------------------------------------------------
# Detectores: cada um recebe (programa, argumentos, nível de aninhamento) e devolve o motivo
# ou None. `sobe_app` consulta todos, na ordem.
# ---------------------------------------------------------------------------------------

def _script_de_servidor(nome):
    """`dev`, `start:prod`, `dev:web` (prefixo de servidor) ou `api`, `web`, `api:dev` (nome de
    servidor inteiro ou com sufixo de servidor). `api:generate` e `build:dev` não sobem nada."""
    partes = nome.lower().split(":")
    if partes[0] in SCRIPTS_SERVIDOR:
        return True
    return partes[0] in SCRIPTS_SERVIDOR_EXATOS and (len(partes) == 1
                                                      or partes[1] in SCRIPTS_SERVIDOR)


def _gerenciador(prog, args, nivel):
    if prog not in GERENCIADORES:
        return None
    valor = VALOR_GERENCIADOR | ({"-w"} if prog == "npm" else set())
    i = _indice_primeiro_posicional(args, valor)
    if i < 0:
        return None
    sub, depois = args[i], args[i + 1:]
    if sub in ("exec", "dlx", "x"):
        return sobe_app(_a_partir_do_programa(depois, VALOR_LANCADOR), nivel)
    resto = _posicionais(depois, valor)
    if sub == "workspace":  # yarn workspace web dev | yarn workspace web run dev
        sub, resto = "run", [a for a in resto[1:] if a != "run"]
    if sub in ("run", "run-script"):
        return f"script `{resto[0]}`" if resto and _script_de_servidor(resto[0]) else None
    if _script_de_servidor(sub):
        return f"script `{sub}`"
    return None if prog == "npm" else sobe_app([sub, *depois], nivel)  # `pnpm vite`


def _lancador(prog, args, nivel):
    if prog in LANCADORES:
        return sobe_app(_a_partir_do_programa(args, VALOR_LANCADOR), nivel)
    if prog not in RODADORES_PYTHON:
        return None
    # uv run ..., poetry run ..., uv tool run ...
    i = _indice_primeiro_posicional(args, VALOR_LANCADOR)
    if i >= 0 and args[i] == "tool":
        args = args[i + 1:]
        i = _indice_primeiro_posicional(args, VALOR_LANCADOR)
    if i < 0 or args[i] != "run":
        return None
    return sobe_app(_a_partir_do_programa(args[i + 1:], VALOR_LANCADOR), nivel)


def _binario_servidor(prog, args, nivel):
    if prog in SEMPRE_SOBE:
        return None if _pede_ajuda(args, True) else f"servidor `{prog}`"
    if prog in SERVIDOR_EXCETO:
        livre = any(a in SERVIDOR_EXCETO[prog] for a in args)
        return None if livre or _pede_ajuda(args, True) else f"servidor `{prog}`"
    pos = _posicionais(args, VALOR_FERRAMENTA)
    if prog in SUBCOMANDOS_SERVIDOR and pos and pos[0] in SUBCOMANDOS_SERVIDOR[prog]:
        return None if _pede_ajuda(args, True) else f"servidor `{prog} {pos[0]}`"
    return _script_de_monorepo(prog, args)


def _alvos_do_nx(args):
    """Alvos de `nx run-many -t serve,build` / `--target=dev` / `--targets a,b`."""
    alvos = []
    for i, a in enumerate(args):
        flag, _, valor = a.partition("=")
        if flag in ("-t", "--target", "--targets"):
            alvos += (valor or (args[i + 1] if i + 1 < len(args) else "")).split(",")
    return alvos


def _scripts_do_monorepo(prog, pos, args):
    if prog == "deno":
        return pos[1:2] if pos[0] == "task" else []
    if prog == "turbo":  # `turbo run build dev` aceita vários; `turbo dev` é o atalho
        return pos[1:] if pos[0] == "run" else pos[:1]
    if prog == "lerna":
        return pos[1:2] if pos[0] == "run" else []
    if pos[0] == "run":  # nx run projeto:alvo[:configuracao]
        partes = pos[1].split(":") if len(pos) > 1 else []
        return partes[1:2]
    return _alvos_do_nx(args) if pos[0] in ("run-many", "affected") else []


def _script_de_monorepo(prog, args):
    """`turbo run dev`, `lerna run start`, `nx run app:serve`, `deno task dev`: o script vem
    após `run`/`task` (ou é o próprio atalho `turbo dev`)."""
    if prog not in ("turbo", "deno", "lerna", "nx"):
        return None
    pos = _posicionais(args, VALOR_MONOREPO)
    if not pos or _pede_ajuda(args):
        return None
    script = next((s for s in _scripts_do_monorepo(prog, pos, args)
                   if _script_de_servidor(s.split("@")[0])), None)
    return f"script `{script}`" if script else None


def _executor_de_alvo(prog, args, nivel):
    """`make dev`, `just serve`, `task up`: alvo com nome de servidor (`VAR=x` não é alvo)."""
    if prog not in EXECUTORES_DE_ALVO or _pede_ajuda(args):
        return None
    alvos = [a for a in _posicionais(args, VALOR_EXECUTOR) if "=" not in a]
    alvo = next((a for a in alvos if a in ALVOS_SERVIDOR), None)
    return f"alvo `{prog} {alvo}`" if alvo else None


def _eh_servico_de_apoio(nome):
    """Nome de serviço/imagem de apoio (`postgres-test`, `dynamodb-local`, `redis`): tem um radical
    de apoio ou termina em -test/-local, e nenhuma palavra que o torne a app (`web`, `api-db`)."""
    nome = nome.lower()
    palavras = re.split(r"[-_.]", nome)
    if PALAVRAS_DA_APP & set(palavras):
        return False
    if nome.endswith(("-test", "-local")) or any(r in nome for r in RADICAIS_DE_APOIO):
        return True
    return any(p.startswith(r) or p.endswith(r) for p in palavras for r in RADICAIS_CURTOS)


def _so_servicos_de_apoio(args):
    """`compose up -d postgres redis`: há serviço nomeado e todos são de apoio (banco, cache,
    fila). `up` sem serviço sobe tudo, inclusive a app."""
    servicos = _posicionais(args[args.index("up") + 1:], VALOR_COMPOSE_UP)
    return bool(servicos) and all(_eh_servico_de_apoio(s) for s in servicos)


def _compose_run_publica_porta(args):
    """`compose run --service-ports web` / `-p 3000:3000`: só as flags antes do serviço (o que
    vem depois é o comando do contêiner)."""
    depois = args[args.index("run") + 1:]
    i = _indice_primeiro_posicional(depois, VALOR_COMPOSE_RUN)
    flags = depois if i < 0 else depois[:i]
    return any(a == "--service-ports" or PUBLICA_PORTA.fullmatch(a) for a in flags)


def _imagem_do_run(args):
    """Nome da imagem de `docker run [flags] IMAGE [cmd]`, sem registry, tag nem digest."""
    depois = args[args.index("run") + 1:]
    pular = False
    for a in depois:
        if pular:
            pular = False
        elif _eh_flag(a):
            curta = re.fullmatch(r"-[a-zA-Z]+", a)
            pular = a in VALOR_RUN or bool(curta and a[-1] in LETRAS_COM_VALOR)
        else:
            return re.split(r"[:@]", a.rsplit("/", 1)[-1])[0]
    return ""


def _conteiner(prog, args, nivel):
    """`docker compose up`, `docker-compose up` e `docker run -p`. `docker compose config`,
    `docker run` sem porta publicada e `build` passam."""
    if prog == "docker-compose":
        pos = ["compose", *_posicionais(args, VALOR_DOCKER)]
    elif prog in CONTEINERES:
        pos = _posicionais(args, VALOR_DOCKER)
    else:
        return None
    pos = pos[1:] if pos[:1] == ["container"] else pos
    # No `run`, `-h` é hostname e recebe um valor: não é pedido de ajuda.
    ajuda = [a for a in args if a != "-h"] if pos[:1] == ["run"] else args
    if _pede_ajuda(ajuda):
        return None
    if pos[:2] == ["compose", "up"]:
        return None if _so_servicos_de_apoio(args) else f"`{prog} compose up`"
    if pos[:2] == ["compose", "run"] and _compose_run_publica_porta(args):
        return f"`{prog} compose run` com porta publicada"
    if pos[:1] == ["run"] and any(PUBLICA_PORTA.fullmatch(a) for a in args):
        imagem = _imagem_do_run(args)
        return None if imagem and _eh_servico_de_apoio(imagem) else f"`{prog} run` com porta publicada"
    return None


def _navegador(prog, args, nivel):
    if "screenshot" in prog:
        return f"screenshot `{prog}`"
    if prog == "open":
        return "navegador via `open`" if any(a.lower().startswith("http") for a in args) else None
    if prog in E2E_SUBCOMANDOS_LIVRES:
        return _e2e(prog, args)
    if prog in NAVEGADORES:
        return None if _pede_ajuda(args, True) else f"navegador `{prog}`"
    return None


def _e2e(prog, args):
    pos = _posicionais(args)
    if _pede_ajuda(args) or (pos and pos[0] in E2E_SUBCOMANDOS_LIVRES[prog]):
        return None
    return f"E2E `{prog}`"


def _codigo_inline(codigo):
    """Código que cria servidor ou fala com a app local (`fetch('http://localhost:3000')`)."""
    if CODIGO_SERVIDOR.search(codigo):
        return "servidor em código inline"
    return "app local em código inline" if HOST_LOCAL_EM_CODIGO.search(codigo) else None


def _segmento_de_servidor(caminho, stem):
    """Ponto de entrada de servidor: arquivo/pasta `server` ou `api` (`dist/server.js`,
    `src/server`) ou `server|main|index|app|start.*` dentro de `server/` ou `api/`
    (`src/server/index.ts`). Dentro dessas pastas, `scripts/`, seed, migração, backfill, fixture,
    teste e tipos são apoio e passam. Arquivo de teste nunca é servidor."""
    if TESTE_NO_NOME.search(stem):
        return False
    if stem in SEGMENTOS_SERVIDOR:
        return True
    partes = caminho.replace("\\", "/").lower().rstrip("/").split("/")
    pastas = [i for i, p in enumerate(partes[:-1]) if p in SEGMENTOS_SERVIDOR]
    if not pastas:
        return False
    if APOIO_NO_CAMINHO.search("/".join(partes[pastas[0]:])):
        return False
    return stem in ENTRADAS_DE_SERVIDOR


def _script(caminho, resto):
    """Script entregue a um interpretador (`python app.py`, `node dist/server.js`)."""
    nome = os.path.basename(caminho).lower()
    stem, ext = os.path.splitext(nome)
    if "screenshot" in nome:
        return f"screenshot `{nome}`"
    if _pede_ajuda(resto):
        return None
    if nome == "manage.py":  # `python api/manage.py migrate` é legítimo
        return "django runserver" if "runserver" in resto else None
    if stem in STEMS_SERVIDOR and ext in EXT_SCRIPT:
        return f"servidor `{nome}`"
    return f"servidor `{caminho}`" if _segmento_de_servidor(caminho, stem) else None


def _modulo_python(modulo, resto):
    pos = _posicionais(resto)
    if modulo in MODULOS_PYTHON_SERVIDOR:
        return f"servidor `python -m {modulo}`"
    if modulo in ("flask", "fastapi", "streamlit") and pos[:1] and pos[0] in SUBCOMANDOS_SERVIDOR[modulo]:
        return f"servidor `python -m {modulo}`"
    if modulo == "django" and "runserver" in resto:
        return "django runserver"
    if modulo in E2E_SUBCOMANDOS_LIVRES:
        return _e2e(modulo, resto)
    return None


def _python(args):
    for i, a in enumerate(args):
        if a == "-m" and i + 1 < len(args):
            return _modulo_python(args[i + 1], args[i + 2:])
        if a == "-c" and i + 1 < len(args):
            return _codigo_inline(args[i + 1])
        if not _eh_flag(a):
            break
    i = _indice_primeiro_posicional(args, VALOR_PYTHON)
    return _script(args[i], args[i + 1:]) if i >= 0 else None


def _node_like(prog, args):
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-e", "--eval", "-p", "--print") and i + 1 < len(args):
            return _codigo_inline(args[i + 1])
        if a == "--run" or a.startswith("--run="):  # `node --run dev` roda script do package.json
            alvo = a.partition("=")[2] or (args[i + 1] if i + 1 < len(args) else "")
            return f"script `{alvo}`" if alvo and _script_de_servidor(alvo) else None
        if a == "--test":  # `node --test src/api/x.test.js` é teste unitário
            return None
        if a == "--hot" or a.startswith("--watch"):
            return f"servidor `{prog} {a}`"
        if not _eh_flag(a):
            break
        i += 2 if a in VALOR_NODE else 1
    pos = args[i:]
    if prog == "tsx" and pos and pos[0] == "watch":
        return "servidor `tsx watch`"
    if prog == "deno" and pos[:1] == ["eval"]:
        return _codigo_inline(pos[1]) if len(pos) > 1 else None
    if prog in ("bun", "deno") and pos and pos[0] == "run":
        pos = pos[1:]
    return _script(pos[0], pos[1:]) if pos else None


def _php(args):
    if any(a == "-S" or (a.startswith("-S") and len(a) > 2) for a in args):
        return "servidor `php -S`"
    pos = _posicionais(args)
    return "servidor `php artisan serve`" if pos[:1] == ["artisan"] and "serve" in pos else None


def _shell_aninhado(prog, args, nivel):
    if prog == "eval":
        return _analisa_texto(" ".join(args), nivel + 1)
    if prog not in SHELLS:
        return None
    for i, a in enumerate(args):
        if re.fullmatch(r"-[a-zA-Z]*c", a) and i + 1 < len(args):
            return _analisa_texto(args[i + 1], nivel + 1)
    i = _indice_primeiro_posicional(args, set())
    return _script(args[i], args[i + 1:]) if i >= 0 else None


def _interprete(prog, args, nivel):
    if re.fullmatch(r"(?:python|pypy|py)[\d.]*", prog):
        return _python(args)
    if prog in NODE_LIKE:
        return _node_like(prog, args)
    if prog == "php":
        return _php(args)
    return None


def _cliente_http(prog, args, nivel):
    if prog not in CLIENTES_HTTP:
        return None
    for i, a in enumerate(args):
        flag, _, valor = a.partition("=")
        if flag in FLAGS_DE_SOCKET:
            return f"`{prog}` em socket unix (app local)"
        if flag in FLAGS_DE_DESVIO:
            alvo = valor or (args[i + 1] if i + 1 < len(args) else "")
            if _endereco_local(alvo):
                return f"`{prog}` desviado para a app local"
        elif _eh_url_local(valor if flag == "--url" else a):
            return f"`{prog}` na app local"
    return None


def _sonda_nc(args):
    """`nc -z host porta` (sonda sem dados, qualquer porta) ou `nc host porta` em porta de
    serviço de apoio (5432, 6379...): é esperar banco/cache, não falar com a app."""
    if any(re.fullmatch(r"-[a-zA-Z0-9]*z[a-zA-Z0-9]*", a) for a in args):
        return True
    pos = _posicionais(args, VALOR_NC)
    return len(pos) == 2 and pos[1] in PORTAS_DE_APOIO


def _cliente_tcp(prog, args, nivel):
    if prog not in CLIENTES_TCP:
        return None
    if prog in ("nc", "ncat", "netcat") and _sonda_nc(args):
        return None
    return f"`{prog}` na app local" if any(_endereco_local(a) for a in args) else None


def _gerenciador_de_processo(prog, args, nivel):
    """`pm2 start|restart|reload`, `foreman|overmind|honcho start`. `pm2 list|logs|status` passam."""
    subs = GERENCIADORES_DE_PROCESSO.get(prog)
    if not subs or _pede_ajuda(args):
        return None
    pos = _posicionais(args, VALOR_PROCFILE if prog != "pm2" else frozenset())
    return f"`{prog} {pos[0]}`" if pos and pos[0] in subs else None


def _executor_de_scripts(prog, args, nivel):
    """`run-p dev lint`, `npm-run-all --parallel dev`, `concurrently 'pnpm dev' 'tsc -w'`: o alvo
    segue a regra do `npm run`; cada argumento do `concurrently` é reanalisado como comando."""
    if _pede_ajuda(args):
        return None
    if prog in EXECUTORES_DE_SCRIPTS:
        alvos = [p.split()[0] for p in _posicionais(args, VALOR_RUN_ALL) if p.split()]
        alvo = next((t for t in alvos if _script_de_servidor(t)), None)
        return f"script `{alvo}` via `{prog}`" if alvo else None
    if prog != "concurrently":
        return None
    for comando in _posicionais(args, VALOR_CONCURRENTLY):
        atalho = ATALHO_CONCURRENTLY.match(comando)
        motivo = (f"script `{atalho[1]}` via `concurrently`" if atalho and _script_de_servidor(atalho[1])
                  else _analisa_texto(comando, nivel + 1))
        if motivo:
            return motivo
    return None


def _ssh_abre_tunel(args):
    """`ssh -L 3000:localhost:3000 host`, `-NL...`, `-o LocalForward=...`: túnel para a app. Só
    olha as opções, que vão até o primeiro posicional depois do host (aí começa o comando
    remoto: `ssh host ls -L` é o `ls`)."""
    host_visto, i = False, 0
    while i < len(args):
        a, i = args[i], i + 1
        if not _eh_flag(a):
            if host_visto:
                return False
            host_visto = True
            continue
        for j, letra in enumerate(a[1:], 1):
            if letra not in VALOR_SSH:
                continue
            if letra == "L":
                return True
            valor = a[j + 1:] or (args[i] if i < len(args) else "")
            i += 0 if a[j + 1:] else 1
            if letra == "o" and re.match(r"\s*localforward\b", valor, re.I):
                return True
            break
    return False


def _tunel_ou_emulador(prog, args, nivel):
    """`ssh -L` e `sam local start-api|start-lambda`."""
    if prog == "ssh":
        return "túnel `ssh -L`" if _ssh_abre_tunel(args) else None
    pos = _posicionais(args, VALOR_FERRAMENTA)
    if prog == "sam" and pos[:1] == ["local"] and pos[1:2] and pos[1] in ("start-api", "start-lambda"):
        return f"emulador `sam local {pos[1]}`"
    return None


def _acesso_dev_tcp(segmento):
    """`exec 3<>/dev/tcp/127.0.0.1/3000`, `echo > /dev/tcp/localhost/80`: o redirecionamento do
    bash abre a conexão. Só conta como destino de redirecionamento (nunca argumento de outro
    comando: `echo /dev/tcp/localhost/80`)."""
    for i, token in enumerate(segmento):
        achado = DEV_TCP.search(token)
        redireciona = re.match(r"\d*[<>&]", token) or (i > 0 and eh_redirecao(segmento[i - 1]))
        if achado and redireciona and eh_host_local(achado.group(1)):
            return "conexão `/dev/tcp` na app local"
    return None


def _motivo_do_segmento(segmento):
    """O que só aparece nos tokens originais do comando simples (os redirecionamentos e o `ssh`,
    que a lib desfaz em argv do comando remoto)."""
    motivo = _acesso_dev_tcp(segmento)
    if motivo:
        return motivo
    tokens = _sem_envoltorios(list(segmento))
    if tokens and _nome(tokens[0]) == "ssh":
        return _tunel_ou_emulador("ssh", tokens[1:], 0)
    return None


DETECTORES = (_shell_aninhado, _gerenciador, _lancador, _binario_servidor, _executor_de_alvo,
              _conteiner, _navegador, _interprete, _cliente_http, _cliente_tcp,
              _tunel_ou_emulador, _gerenciador_de_processo, _executor_de_scripts)


def sobe_app(tokens, nivel=0):
    """Motivo (str) se UM comando simples sobe a app, abre navegador/E2E, tira screenshot ou
    bate na app local por HTTP; None caso contrário. `tokens` vêm de `comandos_efetivos`."""
    tokens = _sem_envoltorios(list(tokens))
    if not tokens:
        return None
    prog, args = _nome(tokens[0]), tokens[1:]
    for detector in DETECTORES:
        motivo = detector(prog, args, nivel)
        if motivo:
            return motivo
    return None


MOTIVO_NUL = "comando com byte NUL: o shell o descarta e o comando real fica oculto"


def _legivel(texto):
    try:
        tokeniza(texto)
    except ValueError:
        return False
    return True


def _palavras_soltas(trecho):
    """Palavras de um trecho que não tokeniza, sem aspas nem barras (checagem textual)."""
    return re.sub(r"[\"'\\]", " ", trecho).split()


def _analisa_trecho_ilegivel(trecho, nivel):
    """Falha fechado: qualquer sufixo das palavras que suba a app nega (`echo x 'pnpm dev`)."""
    palavras = _palavras_soltas(trecho)
    for inicio in range(len(palavras)):
        motivo = sobe_app(palavras[inicio:], nivel)
        if motivo:
            return motivo
    return None


def _analisa_ilegivel(texto, nivel):
    """Texto que o shlex não lê (aspas desbalanceadas, `echo it's; pnpm dev`): em vez de liberar
    tudo, analisa cada trecho entre separadores; o trecho legível segue o caminho normal e o
    ilegível passa pela checagem textual conservadora."""
    for trecho in SEPARADORES_TEXTUAIS.split(texto):
        if not trecho.strip():
            continue
        motivo = (_analisa_texto(trecho, nivel) if _legivel(trecho)
                  else _analisa_trecho_ilegivel(trecho, nivel))
        if motivo:
            return motivo
    return None


def _analisa_texto(texto, nivel):
    """Motivo do primeiro comando efetivo de `texto` que sobe a app. Texto ilegível NÃO libera:
    vai para `_analisa_ilegivel` (falha fechado)."""
    if nivel > MAX_ANINHAMENTO:
        return None
    if "\0" in texto:  # o bash descarta o NUL: `pnpm d\0ev` roda `pnpm dev`; nada a analisar
        return MOTIVO_NUL
    if not _legivel(texto):
        return _analisa_ilegivel(texto, nivel)
    # O texto como veio e com as variáveis que ele mesmo define trocadas pelo valor
    # (`X=dev; pnpm run $X`, `U=http://localhost:3000; curl $U`).
    for variante in dict.fromkeys([texto, *variantes_do_comando(texto)]):
        if not _legivel(variante):
            continue
        for efetivo in expande_comandos(variante):
            motivo = ((sobe_app(efetivo.argv, nivel) if efetivo.argv else None)
                      or _motivo_do_segmento(efetivo.segmento))
            if motivo:
                return motivo
    return None


def analisa_comando(comando):
    """Motivo se algum comando efetivo do Bash sobe a app; None se estiver liberado."""
    return _analisa_texto(comando, 0)


# ---------------------------------------------------------------------------------------
# Hook
# ---------------------------------------------------------------------------------------

def eh_dev_do_forge(agent_type):
    """Papel `dev` do Forge pela regra única de `lib/papeis.py`: `dev`, `forge:dev`, `forge:Dev`,
    `plugin:forge:dev` e `forge-dev`. Outro plugin (`outro:dev`) e `forge-visual:*` não entram:
    o `dev` de outro plugin pode ter o papel de subir a app."""
    return papel_do_forge(agent_type) == "dev"


def _texto(entrada, campo):
    """`tool_input[campo]` se for texto; None se faltar ou tiver outro tipo (payload ilegível)."""
    valor = entrada.get(campo) if isinstance(entrada, dict) else None
    return valor if isinstance(valor, str) else None


def _motivo_ws(entrada):
    """Monitor por WebSocket (`tool_input.ws.url`) apontado para a app local."""
    ws = entrada.get("ws") if isinstance(entrada, dict) else None
    url = ws if isinstance(ws, str) else _texto(ws, "url")
    return "Monitor por WebSocket na app local" if url and _eh_url_local(url) else None


def motivo_da_chamada(dados):
    ferramenta = dados.get("tool_name")
    ferramenta = ferramenta if isinstance(ferramenta, str) else ""
    entrada = dados.get("tool_input")
    if ferramenta in FERRAMENTAS_DE_SHELL:
        comando = _texto(entrada, "command")
        return (analisa_comando(comando) if comando else None) or _motivo_ws(entrada)
    if ferramenta == "WebFetch":
        url = _texto(entrada, "url")
        return "WebFetch na app local" if url and _eh_url_local(url) else None
    if MCP_NAVEGADOR.match(ferramenta):
        return f"navegador via `{ferramenta}`"
    return None


def _chamada_de_dev(dados):
    if not isinstance(dados, dict) or dados.get("hook_event_name") not in EVENTOS_DE_COMANDO:
        return False
    agent_type = dados.get("agent_type")
    return bool(dados.get("agent_id")) and isinstance(agent_type, str) and eh_dev_do_forge(agent_type)


def main():
    """Payload ilegível (JSON quebrado, campo com tipo errado) passa: não é comando a julgar.
    Erro inesperado na análise de um comando legível nega: a guarda falha fechado."""
    try:
        dados = json.load(sys.stdin)
    except ValueError:
        return 0
    if not _chamada_de_dev(dados):
        return 0
    try:
        motivo = motivo_da_chamada(dados)
    except Exception as erro:  # noqa: BLE001 — falha fechada: análise que quebra nega
        nega(dados, f"{motivo_de_falha(erro)}. {MENSAGEM_ERRO_DE_ANALISE}")
        return 0
    if motivo:
        nega(dados, MENSAGEM)
    return 0


if __name__ == "__main__":
    sys.exit(main())
