#!/usr/bin/env python3
"""Testes do guarda-dev-servidor.py — o `dev` não sobe servidor, navegador, E2E nem bate na app.

    python3 plugins/forge/hooks/tests/test_guarda_dev_servidor.py

Cobre os casos DS (deve barrar) e DL (deve liberar) do ataque T2, a segmentação por comando
(texto em aspas e em argumento nunca casa), o escopo por papel e WebFetch/MCP de navegador.
"""
import importlib.util, json, os, subprocess, sys

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "guarda-dev-servidor.py")
spec = importlib.util.spec_from_file_location("guarda_dev_servidor", HOOK)
guarda = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guarda)
casos = []

BARRAR = [
    "pnpm dev", "npm run dev", "yarn dev", "bun run dev", "npm start", "pnpm preview",
    "pnpm run serve", "npx vite", "vite", "npx vite --port 4000", "npx next dev",
    "node server.js &", "nohup node server.js > /tmp/l 2>&1 &", "nohup pnpm dev &",
    "python -m http.server 8000", "python3 -m http.server", "uvicorn app:app --reload",
    "flask run", "python manage.py runserver", "npx playwright test",
    "pnpm exec playwright test", "chromium --headless --screenshot", "cd app && pnpm dev",
    "env PORT=3000 pnpm dev", "FOO=1 npx vite", "npx serve dist", "curl -s localhost:3000/api/users",
    "curl http://127.0.0.1:8080/health", "wget -qO- http://localhost:3000", "node dist/server.js",
    "npx puppeteer", "xdg-open http://localhost:5173",
    "google-chrome --headless http://localhost:3000", "firefox http://localhost:3000",
    "pnpm --filter web dev", "pnpm -C app dev", "npm --prefix app run dev",
    "npm run dev --workspace=web", "yarn workspace web dev", "bash -c 'pnpm dev'",
    'sh -c "npx vite"', "eval 'pnpm dev'", "pnpm dev:web", "pnpm run start:dev",
    "npm run dev:server", "nodemon server.js", "tsx watch src/server.ts",
    "ts-node src/server.ts", "php -S localhost:8000", "ng serve", "astro dev", "nuxt dev",
    "webpack serve", "cypress run", "node_modules/.bin/vite", "./node_modules/.bin/vite",
    "bunx vite", "deno task dev", "fastapi dev main.py",
    "node -e \"require('http').createServer().listen(3000)\"",
    'python -c "import http.server"', "pnpm exec vite", "npx --yes vite", "pnpm dlx serve dist",
    "setsid pnpm dev &", "timeout 30 pnpm dev", "sudo pnpm dev", "screenshot.sh",
    "wkhtmltoimage http://x out.png", "mcp-chrome navigate", "npx http-server .", "pnpm start",
    'bash -c "nohup node server.js &"',
    # variantes além do relatório
    "pnpm vite", "yarn next dev", "uv run python app.py", "poetry run uvicorn a:app",
    "if true; then pnpm dev; fi", "bash -c \"bash -c 'pnpm dev'\"", "php artisan serve",
    "turbo run dev", "node --watch main.cjs", "bash scripts/take-screenshot.sh",
    "python3 -m playwright test", "curl -s http://[::1]:3000/", "wget localhost",
    "python3 src/app.py --port 8", "deno run main.ts", "pnpm turbo dev",
    # núcleo de shell da lib (comandos_efetivos): wrappers com opção, xargs e $(...)
    "echo dev | xargs pnpm", "echo dev | xargs -I{} pnpm {}", "nice -n 5 pnpm dev",
    "timeout -s KILL 30 pnpm dev", "x=$(pnpm dev)", "echo $(npx vite --port 3000)",
    "bash -c 'nice -n 5 npx next dev'", "env -i PORT=1 uvicorn app:app", "stdbuf -o0 pnpm dev",
    "nc 127.0.0.1 5173", "netcat localhost 3000", "socat - TCP:localhost:3000", "socat - TCP6:[::1]:8080",
    # D24c F-6: porta dinâmica, host sem porta e host local em código inline
    "curl -s http://localhost:$PORT/health", 'curl "http://localhost:${PORT:-3000}/health"',
    "curl 127.0.0.1:$PORT", "curl http://localhost/api",
    "node -e \"fetch('http://localhost:3000/api')\"",
    "python3 -c \"import urllib.request;urllib.request.urlopen('http://localhost:3000')\"",
    "bun -e \"await fetch('http://127.0.0.1:8080')\"", "deno eval \"await fetch('http://[::1]:3')\"",
    # D24c F-7: lançadores claramente de servidor
    "docker compose up", "docker compose up -d", "docker compose -f x.yml up", "docker-compose up",
    "docker run -p 3000:3000 app", "docker run -dp 3000:3000 app", "docker run --publish=80:80 a",
    "make dev", "make -C api serve", "just start", "task up", "make run-server",
    "pnpm run server", "npm run api", "yarn backend", "bun run web", "pnpm run api:dev",
    "pnpm run start:dev", "pnpm web", "tsx src/server/index.ts", "node dist/api/index.js",
    "node dist/api.js",
]
LIBERAR = [
    "nc -z example.com 443", "socat -V", "ncat --version",
    "pnpm build", "pnpm test", "pnpm run lint", "vitest run", "pnpm exec vitest run",
    "tsc --noEmit", "npx tsc -p .", "uv run pytest", "python -m pytest -q", "grep -rn dev src/",
    "cat vite.config.ts", "node scripts/build.js", "curl -s https://api.github.com/repos/x/y",
    "pnpm install", "pnpm add -D vitest", "git status", "vite build", "npx vite build",
    "pnpm exec vite build", "ls node_modules/.bin | grep vite", "grep -rn playwright package.json",
    "pnpm add -D playwright", "cat playwright.config.ts",
    'git commit -m "docs: como rodar com pnpm dev"', "grep -rn screenshot src/",
    "git log --grep=screenshot", "ls screenshots/", "node index.js", "python app.py --help",
    "echo 'chromium' > notas.txt", "vite --version", "curl -sI https://example.com:8443/x",
    "npx playwright --version", "pnpm exec playwright install --dry-run",
    'git commit -m "docs: pnpm dev para subir"', 'echo "rode pnpm dev" > LEIA.txt',
    'git commit -m "feat: npx vite no CI"',
    # fronteiras
    "pnpm build:dev", "node --test server.test.js", "python manage.py migrate", "bun test",
    "deno test", "npx playwright install chromium", "pnpm dlx playwright install",
    "curl -H 'Host: localhost' https://api.example.com/x", "node src/index.ts",
    "bash -c 'pnpm build'", "cd app && pnpm lint && pnpm build", "uv sync", "pip install playwright",
    "python scripts/gen.py -v", "npm run build --workspace=web", "ng generate component serve",
    # D24c: runners genéricos (LIMITE documentado) e vizinhos legítimos
    "curl https://registry.npmjs.org", "node dist/index.js sample.txt", "go run . --help",
    "go run .", "cargo run", "python main.py", "uv run main.py", "bun run src/index.ts",
    "docker compose config", "docker compose build", "docker run --rm alpine echo oi",
    "make build", "make test PORT=3000", "just lint", "pnpm run api:generate", "pnpm web:build",
    "node mcp-server/dist/index.js", 'python3 -c "print(1 + 1)"', "python api/manage.py migrate",
    "node --test src/api/users.test.js", "tsx src/api/users.spec.ts", "docker compose up --help",
]


def caso(nome):
    def deco(fn):
        casos.append((nome, fn))
        return fn
    return deco


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def roda(ferramenta="Bash", entrada=None, agent_type="forge:dev", agent_id="a1",
         evento="PreToolUse", comando=None):
    payload = {"hook_event_name": evento, "tool_name": ferramenta, "session_id": "s",
               "tool_input": entrada if entrada is not None else {"command": comando}}
    if agent_id:
        payload.update(agent_id=agent_id, agent_type=agent_type)
    r = subprocess.run([sys.executable, "-I", HOOK], input=json.dumps(payload),
                       capture_output=True, text=True)
    ok(r.returncode == 0, f"rc={r.returncode} err={r.stderr!r}")
    return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None


@caso(f"barra {len(BARRAR)} comandos que sobem app, abrem navegador ou batem na app")
def _():
    furos = [c for c in BARRAR if not guarda.analisa_comando(c)]
    ok(not furos, f"deveria barrar: {furos}")


@caso(f"libera {len(LIBERAR)} comandos legítimos (sem falso positivo por texto/argumento)")
def _():
    falsos = [(c, guarda.analisa_comando(c)) for c in LIBERAR if guarda.analisa_comando(c)]
    ok(not falsos, f"não deveria barrar: {falsos}")


@caso("o hook nega com razão que cita o tester, via stdin")
def _():
    for cmd in ("pnpm dev", "cd frontend && pnpm vite", "curl http://localhost:3000/api"):
        out = roda(comando=cmd)
        ok(out and out["permissionDecision"] == "deny", f"deveria barrar {cmd!r}")
        ok("tester" in out["permissionDecisionReason"], "razão deveria citar o tester")
    ok(roda(comando="pnpm build 2>&1 | tail -30") is None, "build é do dev")


@caso("só o dev do Forge é barrado: tester, scout, outro:dev, forge-visual e raiz passam")
def _():
    for tipo in ("forge:tester", "forge:scout", "outro:dev", "forge-visual:dev",
                 "general-purpose"):
        ok(roda(comando="pnpm dev", agent_type=tipo) is None, f"{tipo} não deveria ser barrado")
    ok(roda(comando="pnpm dev", agent_id=None) is None, "a raiz não deveria ser barrada")
    for tipo in ("dev", "forge:dev", "forge:Dev", "plugin:forge:dev", "forge-dev", " Dev "):
        ok(roda(comando="pnpm dev", agent_type=tipo), f"{tipo} deveria ser barrado")
    ok(roda(ferramenta="PowerShell", comando="pnpm dev", evento="PreSkillShellCommand") is None,
       "PowerShell (LIMITE: não analisado) devia sair em silêncio")


@caso("ssh e nix-shell: servidor remoto também é do tester; comando remoto curto é livre")
def _():
    # Decisão D22b: `ssh host 'pnpm dev'` sobe servidor do mesmo jeito (só que em outra máquina);
    # validar a aplicação rodando é do tester, então o dev continua barrado.
    for cmd in ("ssh host 'pnpm dev'", "ssh -p 22 u@host pnpm dev", "nix-shell --run 'pnpm dev'"):
        ok(roda(comando=cmd), f"deveria barrar: {cmd!r}")
    for cmd in ("ssh host uptime", "ssh host 'cat /etc/hostname'",
                "nix-shell -p nodejs --run 'pnpm build'"):
        ok(roda(comando=cmd) is None, f"deveria liberar: {cmd!r}")


@caso("só age em PreToolUse; payload ilegível e ferramenta irrelevante ficam calados")
def _():
    ok(roda(comando="pnpm dev", evento="PostToolUse") is None, "PostToolUse não é com ele")
    ok(roda("Read", {"file_path": "/x"}) is None, "Read não é com ele")
    r = subprocess.run([sys.executable, "-I", HOOK], input="{nao-json", capture_output=True,
                       text=True)
    ok(r.returncode == 0 and not r.stdout.strip(), "payload ilegível deveria ficar calado")
    ok(roda(comando="echo 'aspas abertas") is None, "comando ilegível deveria ficar calado")


@caso("DM: WebFetch em localhost e MCP de navegador são negados ao dev (DM01-DM04)")
def _():
    for url in ("http://localhost:3000", "http://127.0.0.1:8080/x", "localhost:5173"):
        ok(roda("WebFetch", {"url": url}), f"WebFetch {url} deveria ser negado")
    ok(roda("WebFetch", {"url": "https://docs.example.com/localhost"}) is None,
       "WebFetch externo passa")
    for ferramenta in ("mcp__claude-in-chrome__navigate", "mcp__claude-in-chrome__computer",
                       "mcp__claude-in-chrome__tabs_create_mcp", "mcp__playwright__browser_click"):
        ok(roda(ferramenta, {"url": "http://localhost:3000"}), f"{ferramenta} deveria ser negado")
    ok(roda("mcp__github__list_issues", {}) is None, "outro MCP passa")
    ok(roda("mcp__claude-in-chrome__navigate", {}, agent_type="forge:tester") is None,
       "tester usa o navegador")


@caso("a detecção recebe os tokens de UM comando (ponto de integração para comandos_efetivos)")
def _():
    ok(guarda.sobe_app(["pnpm", "--filter", "web", "dev"]), "tokens de um comando")
    ok(guarda.sobe_app(["git", "commit", "-m", "pnpm dev"]) is None, "argumento não casa")
    ok(guarda.sobe_app([]) is None, "segmento vazio")


@caso("Monitor roda o comando no shell: mesma regra do Bash; a raiz passa")
def _():
    ok(roda("Monitor", comando="pnpm dev"), "Monitor pnpm dev deveria negar")
    ok(roda("Monitor", comando="until curl -s localhost:3000; do sleep 1; done"), "Monitor curl local")
    ok(roda("Monitor", comando="until [ -f b.log ]; do sleep 1; done") is None, "espera simples passa")
    ok(roda("Monitor", comando="pnpm dev", agent_id=None) is None, "raiz passa")


@caso("comando ilegível falha fechado; payload ilegível passa")
def _():
    for c in ("echo it's fine; pnpm dev", "pnpm dev '", "bash -c 'pnpm dev",
              "pnpm dev # don't stop", "cd app\n# it's\npnpm dev &"):
        ok(guarda.analisa_comando(c), f"deveria negar: {c!r}")
    # R5 (mudança declarada): o núcleo levanta ValueError para ilegível aninhado (`bash -c "...'..."`)
    # em vez de ignorar o trecho; `analisa_comando` deixa subir e o hook nega com motivo (falha fechada).
    ilegivel_aninhado = 'bash -c "echo it\'s; pnpm dev"'
    try:
        guarda.analisa_comando(ilegivel_aninhado)
    except ValueError:
        pass
    else:
        ok(False, "ilegível aninhado deveria levantar ValueError")
    saida = roda(comando=ilegivel_aninhado)
    ok(saida and saida["permissionDecision"] == "deny"
       and "guarda falhou ao analisar" in saida["permissionDecisionReason"],
       f"o hook deveria negar com motivo de falha: {saida}")
    for c in ("pnpm d\0ev", "pn\0pm dev", "curl http://local\0host:3000"):
        saida = roda(comando=c)
        ok(saida and saida["permissionDecision"] == "deny", f"NUL deveria negar: {c!r}")
    ok(guarda.analisa_comando("echo it's fine; pnpm build") is None, "ilegível sem servidor passa")
    for entrada in ({"command": 123}, {"command": ["pnpm", "dev"]}, {"command": None}, {"url": 5}):
        ok(roda(entrada=entrada) is None, f"payload ilegível passa: {entrada}")


@caso("envoltórios com opção não escondem o servidor (taskset, chrt, sudo -E, /usr/bin/env...)")
def _():
    for c in ("taskset -c 0 pnpm dev", "chrt -f 99 pnpm dev", "sudo -E pnpm dev", "env -u X pnpm dev",
              "/usr/bin/env pnpm dev", "command -p pnpm dev", "time -p pnpm dev", "nohup -- pnpm dev",
              "watch -n 1 -d pnpm dev", "xargs pnpm dev", "bash <<< 'pnpm dev'", "echo 'pnpm dev' | bash"):
        ok(guarda.analisa_comando(c), f"deveria negar: {c!r}")


@caso("hooks.json: atalho .sh com Monitor; volta-pasta-base e rtk-root só no Bash")
def _():
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    grupos = json.load(open(os.path.join(raiz, "hooks.json")))["hooks"]["PreToolUse"]
    por_hook = {h["command"].split("/hooks/")[-1].strip('"'): g["matcher"] for g in grupos for h in g["hooks"]}
    for nome in ("guarda-dev-servidor.sh", "deny-orchestrator-bash-writes.py", "git-identidade-local.py"):
        ok("Monitor" in por_hook.get(nome, "").split("|"), f"{nome} sem Monitor: {por_hook}")
    for nome in ("volta-pasta-base.py", "rtk-root.sh"):
        ok(por_hook.get(nome) == "Bash", f"{nome} deveria ser só Bash")
    sh = os.path.join(raiz, "guarda-dev-servidor.sh")
    raiz_payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "pnpm dev"}}
    r = subprocess.run(["bash", sh], input=json.dumps(raiz_payload), capture_output=True, text=True)
    ok(r.returncode == 0 and not r.stdout.strip(), f"raiz deveria sair em silêncio: {r!r}")
    dev = dict(raiz_payload, agent_id="a", agent_type="forge:dev")
    r = subprocess.run(["bash", sh], input=json.dumps(dev), capture_output=True, text=True)
    ok('"deny"' in r.stdout, f"dev deveria ser negado pelo .sh: {r!r}")


@caso("Monitor por WebSocket na app local é negado ao dev, como o WebFetch")
def _():
    for url in ("ws://localhost:5173", "ws://127.0.0.1:3000/_hmr", "ws://0.0.0.0:8080",
                "wss://[::1]:443/x"):
        out = roda("Monitor", {"ws": {"url": url}})
        ok(out and out["permissionDecision"] == "deny", f"deveria barrar ws {url}")
    ok(roda("Monitor", {"ws": {"url": "wss://example.com/stream"}}) is None, "ws remoto é livre")
    ok(roda("Monitor", {"ws": {"url": "ws://localhost:5173"}}, agent_type="forge:tester") is None,
       "tester pode")
    ok(roda("Monitor", {"command": "tail -f build.log"}) is None, "Monitor de log é do dev")


# Controles legítimos: precisam continuar livres em todos os casos da rodada R5.
CONTROLES_R5 = [
    "pnpm build", "pnpm test", "X=build; pnpm run $X", "curl https://api.github.com",
    "curl http://127.0.0.1.example.com", "docker compose build", "kubectl get pods",
    "ssh host uptime", "curl --max-time 0.5 https://example.com", "curl --retry 3 https://x.test",
    "nc -w 5 example.com 80", "ssh host ls -L", "ssh -o LogLevel=quiet host uptime",
    "lerna run build", "nx run app:build", "turbo run build", "docker compose -p proj run web ls",
    "docker compose run --rm web pnpm test", "sam local invoke", "cdk deploy --help",
    "echo /dev/tcp/localhost/80", "echo '/dev/tcp/localhost/80' > notas.txt",
    "kubectl -n x get pods", "supabase status", "localstack --version",
]


@caso("F-DEV-1: variável definida no próprio comando é expandida antes da análise")
def _():
    for c in ("X=dev; pnpm run $X", "S=dev; npm run ${S}", "c=pnpm; $c dev",
              "U=http://localhost:3000; curl $U", "H=localhost; exec 3<>/dev/tcp/$H/80",
              'X=dev; bash -c "pnpm run $X"'):
        ok(guarda.analisa_comando(c), f"deveria negar: {c!r}")
    ok(roda(comando="X=dev; pnpm run $X"), "o hook deveria negar a variável")
    for c in ("X=build; pnpm run $X", "U=https://api.github.com; curl $U"):
        ok(guarda.analisa_comando(c) is None, f"deveria liberar: {c!r}")


@caso("F-DEV-2: host local em qualquer escrita (hex, decimal, octal, 127.1, 0, ponto, IPv6, *.localhost)")
def _():
    hosts = ("0x7f000001", "2130706433", "0177.0.0.1", "127.1", "127.0.1", "0", "0.0.0.0",
             "localhost.", "[::ffff:127.0.0.1]", "[::ffff:7f00:1]", "[::1]", "[::]",
             "app.localhost", "x.localhost.", "LOCALHOST", "0x7f.1", "0.1", "127.255.255.254")
    for h in hosts:
        for comando in (f"curl http://{h}:3000", f"wget http://{h}/x"):
            ok(guarda.analisa_comando(comando), f"deveria negar: {comando!r}")
        ok(roda("WebFetch", {"url": f"http://{h}:3000/x"}), f"WebFetch {h} deveria negar")
    ok(guarda.analisa_comando("nc 127.1 80") and guarda.analisa_comando("socat - TCP:0x7f000001:80"),
       "clientes TCP com host em outra escrita")
    for livre in ("curl http://127.0.0.1.example.com", "curl http://localhost.example.com",
                  "curl https://api.github.com", "curl http://128.0.0.1:3000",
                  "curl http://[2001:db8::1]:80", "curl http://1.1.1.1", "curl --max-time 0.5 x.test",
                  "curl -m 0 https://x.test", "curl http://08.0.0.1", "curl http://256.1.1.1"):
        ok(guarda.analisa_comando(livre) is None, f"deveria liberar: {livre!r}")
    for url in ("https://example.com", "http://127.0.0.1.example.com", "http://1.2.3.4:80"):
        ok(roda("WebFetch", {"url": url}) is None, f"WebFetch {url} deveria passar")


@caso("F-DEV-3: lançadores, túneis, emuladores e clientes que faltavam")
def _():
    novos = (
        "lerna run dev", "lerna run start --scope web", "lerna run --scope web dev",
        "nx run app:serve", "nx run app:serve:production", "nx serve app", "nx run-many -t serve",
        "nx run-many --target=dev", "turbo run dev", "turbo run build dev", "turbo run start",
        "docker compose run --service-ports web", "docker compose run -p 3000:3000 web",
        "docker-compose run --rm --service-ports web", "kubectl port-forward svc/x 3000:3000",
        "kubectl -n ns port-forward pod/x 80", "ngrok http 3000", "ssh -L 3000:localhost:3000 host",
        "ssh -N -L3000:localhost:3000 u@host", "ssh host -L 3000:localhost:3000",
        "ssh -o LocalForward=3000:localhost:3000 host", "sam local start-api",
        "sam local start-lambda", "cdk watch", "serverless offline", "sls offline",
        "firebase emulators:start", "supabase start", "localstack start",
        "exec 3<>/dev/tcp/127.0.0.1/3000", "bash -c 'echo > /dev/tcp/localhost/3000'",
        "echo hi > /dev/tcp/0x7f000001/80", "cat < /dev/tcp/127.1/80", "telnet localhost 3000",
        "grpcurl -plaintext localhost:50051 list", "websocat ws://localhost:3000",
        "curl --resolve x.test:80:127.0.0.1 http://x.test/", "curl --connect-to ::localhost:3000 x",
        "curl --unix-socket /tmp/app.sock http://x/",
    )
    furos = [c for c in novos if not guarda.analisa_comando(c)]
    ok(not furos, f"deveria negar: {furos}")


@caso("FP-DEV-1: compose up só de serviços de apoio passa; sem serviço ou com app continua negado")
def _():
    for c in ("docker compose up -d postgres", "docker compose up -d db redis",
              "docker-compose up -d mysql", "docker compose -f x.yml up -d --build db",
              "docker compose up --scale redis=2 -d redis", "docker compose up -d Postgres"):
        ok(guarda.analisa_comando(c) is None, f"deveria liberar: {c!r}")
    for c in ("docker compose up", "docker compose up -d", "docker compose up -d web",
              "docker compose up -d db web", "docker compose up app", "docker-compose up -d api",
              "docker compose up -d postgres && pnpm dev", "ssh host 'pnpm dev'",
              "ssh host 'docker compose up'"):
        ok(guarda.analisa_comando(c), f"deveria negar: {c!r}")


@caso("controles legítimos da rodada R5 seguem livres (build, test, nome de domínio, kubectl get...)")
def _():
    falsos = [(c, guarda.analisa_comando(c)) for c in CONTROLES_R5 if guarda.analisa_comando(c)]
    ok(not falsos, f"não deveria barrar: {falsos}")


SOBEM_R6D = [
    "pm2 start app.js", "pm2 restart all", "pm2 reload api", "pm2 start ecosystem.config.js",
    "foreman start", "overmind start", "honcho start", "foreman start -f Procfile.dev",
    "node --run dev", "node --run=start", "node --run api:dev",
    "run-p dev", "run-p lint dev", "run-s build start", "npm-run-all --parallel lint dev",
    "npm-run-all -p dev:*", "npx run-p dev", "pnpm exec npm-run-all -p dev lint",
    "concurrently 'pnpm dev' 'tsc -w'", "concurrently -n web,api 'npm run dev' 'npm run lint'",
    'concurrently "vite" "tsc -w"', "concurrently npm:dev npm:lint", "npx concurrently 'pnpm start'",
    "nc localhost 3000", "nc 127.0.0.1 8080", "ncat localhost 5173", "netcat 0.0.0.0 3000",
    "docker compose up -d web", "docker compose up -d postgres web", "docker compose up -d db api",
    "docker compose up -d web-test", "docker compose up -d feedback-ui",
    "docker run -p 3000:3000 minha-app", "docker run -d -p 8080:80 nginx",
    "docker run -p 3000:3000 myorg/api-redis", "podman run -p 3000:3000 web:latest",
    "docker run -h host -p 3000:3000 minha-app", "podman run -h host -p 3000:3000 minha-app",
    "docker run --hostname host -p 3000:3000 minha-app",
    "npx tsx src/server/index.ts", "node dist/api/main.js", "npx tsx src/api/app.ts",
    "node src/server", "node dist/server.js", "bash src/api/start.sh",
]
LIVRES_R6D = [
    "pm2 list", "pm2 logs", "pm2 status", "pm2 stop all", "foreman run ls", "run-s lint test",
    "npm-run-all lint test", "run-p lint typecheck", "npm-run-all --parallel lint test",
    "node --run build", "node --run test", "concurrently 'tsc -w' 'vitest'",
    "concurrently npm:lint npm:test", "run-p --help",
    "nc -z localhost 5432", "nc -zv localhost 5432", "nc -z -w1 127.0.0.1 6379",
    "until nc -z localhost 5432; do sleep 1; done", "nc -z 127.0.0.1 6379 && echo up",
    "nc -z localhost 3000", "ncat -z localhost 80", "nc localhost 5432", "nc 127.0.0.1 6379",
    "netcat localhost 4566", "nc -w 2 localhost 27017",
    "docker compose up -d postgres-test", "docker compose up -d db-test",
    "docker compose up -d test-db", "docker compose up -d dynamodb-local",
    "docker compose up -d redis-test", "docker compose up -d postgres redis localstack",
    "docker compose up -d mailhog wiremock", "docker compose up -d kafka zookeeper",
    "docker run -d -p 5432:5432 postgres:16", "docker run -d -p 6379:6379 redis",
    "docker run --rm -p 27017:27017 mongo:7", "docker run -d -p 4566:4566 localstack/localstack",
    "docker run -d -e POSTGRES_PASSWORD=x -p 5432:5432 docker.io/library/postgres:16-alpine",
    "podman run -d -p 6379:6379 redis:7", "docker run -dp 5432:5432 postgres",
    "docker run -p 9000:9000 minio/minio server /data",
    "npx tsx src/server/db/seed.ts", "npx tsx src/api/migrate.ts",
    "npx ts-node src/server/scripts/backfill.ts", "node dist/api/scripts/seed.js",
    "npx tsx src/server/fixtures/users.ts", "node --test src/server/routes.test.js",
    "npx tsx src/api/types.ts", "npx tsx src/server/routes/users.ts",
]


@caso("R6d: pm2/foreman/concurrently/run-p/node --run, nc em app, compose/run de app e entrada de servidor seguem negados")
def _():
    falhas = [c for c in SOBEM_R6D if not guarda.analisa_comando(c)]
    ok(not falhas, f"deveria negar: {falhas}")


@caso("R6d: pm2 list, run-s lint test, nc -z, compose/run de serviço de apoio e seed/migrate em server/ passam")
def _():
    falsos = [(c, guarda.analisa_comando(c)) for c in LIVRES_R6D if guarda.analisa_comando(c)]
    ok(not falsos, f"não deveria negar: {falsos}")


@caso("R6d: o nome de serviço de apoio casa por padrão e a app nunca é apoio")
def _():
    apoio = ["postgres-test", "db-test", "test-db", "dynamodb-local", "redis-test", "pgadmin",
             "localstack", "database", "clickhouse", "keycloak", "my-queue", "s3mock"]
    app = ["web", "app", "api", "frontend", "backend", "server", "ui", "site", "worker",
           "feedback-ui", "web-test", "api-db", "minha-app"]
    ok(all(guarda._eh_servico_de_apoio(n) for n in apoio), "apoio não reconhecido")
    ok(not any(guarda._eh_servico_de_apoio(n) for n in app), "app tratada como apoio")
    ok(guarda.analisa_comando("docker compose up"), "compose up sem serviço segue negado")


# Heredoc que só grava ou edita texto: o corpo é dado, mesmo citando servidor.
HEREDOC_DADO = [
    "cat > a.md <<'EOF'\npnpm dev\nEOF",
    "cat > a.md <<EOF\nnpx vite\nEOF",
    "cat <<'EOF' > a.md\npnpm dev\nnpx playwright test\nEOF",
    "cat > a.md <<-EOF\n\tpnpm dev\n\tEOF",
    "cat >> a.md << \"FIM\"\nvite\nFIM",
    "tee a.md <<'EOF'\npnpm dev\nEOF",
    "cd x && tee -a a.md >/dev/null <<'EOF'\nvite\nEOF",
    "cat > a.md <<'EOF'\nit's\npnpm dev\nEOF",
    "cat > a.md <<'EOF'\n$(pnpm dev) e `npx vite`\nEOF",
    "cat > a <<'A'; cat > b <<'B'\npnpm dev\nA\nvite\nB",
    "git commit -m \"$(cat <<'EOF'\ndocs: pnpm dev\nEOF\n)\"",
    "python3 - <<'EOF'\np = 'README.md'\ns = open(p).read().replace('npm start', 'pnpm dev')\n"
    "open(p, 'w').write(s)\nEOF",
    "python3 - <<'EOF'\ns = '''\npnpm dev\nvite\nplaywright\n'''\nopen('a', 'w').write(s)\nEOF",
    "node <<'EOF'\nconst s = `\npnpm dev\n`;\nrequire('fs').writeFileSync('a', s)\nEOF",
]
# Heredoc cujo corpo um shell executa, substituição em corpo sem aspas e comando fora do corpo.
HEREDOC_EXECUTA = [
    "bash <<EOF\npnpm dev\nEOF",
    "bash <<'EOF'\npnpm dev\nEOF",
    "sh -s <<'EOF'\npnpm dev\nEOF",
    "cat <<EOF | bash\npnpm dev\nEOF",
    "cat <<'EOF' | sh\nnpx vite\nEOF",
    "cat > a <<EOF\n$(pnpm dev)\nEOF",
    "cat > a <<EOF\nx `npx vite` y\nEOF",
    "cat > a <<'EOF'\nx\nEOF\npnpm dev",
]


@caso("heredoc que só grava/edita texto é dado: citar servidor no corpo não nega")
def _():
    falsos = [(c, guarda.analisa_comando(c)) for c in HEREDOC_DADO if guarda.analisa_comando(c)]
    ok(not falsos, f"não deveria barrar: {falsos}")
    ok(all(roda(comando=c) is None for c in HEREDOC_DADO), "o hook deveria liberar o texto")


@caso("heredoc entregue a shell, substituição sem aspas e comando após o corpo seguem negados")
def _():
    furos = [c for c in HEREDOC_EXECUTA if not guarda.analisa_comando(c)]
    ok(not furos, f"deveria barrar: {furos}")


# LIMITE (comportamento atual, lacunas conhecidas): o corpo executa, mas a guarda libera.
HEREDOC_LIMITE = [
    "ssh host <<EOF\npnpm dev\nEOF",
    "cat > x.sh <<EOF\npnpm dev\nEOF\nbash x.sh",
    "python3 - <<'EOF'\nimport subprocess\nsubprocess.run(['pnpm', 'dev'])\nEOF",
    "python3 <<'EOF'\nimport os\nos.system('pnpm dev')\nEOF",
    "node <<'EOF'\nrequire('child_process').execSync('pnpm dev')\nEOF",
]


@caso("LIMITE: ssh/python/node por heredoc e gravar-e-rodar script são liberados hoje")
def _():
    mudou = [c for c in HEREDOC_LIMITE if guarda.analisa_comando(c)]
    ok(not mudou, f"passou a negar; mova para HEREDOC_EXECUTA: {mudou}")


def main():
    falhas = 0
    for nome, fn in casos:
        try:
            fn()
        except Exception as ex:
            falhas += 1
            print(f"FALHOU  {nome}\n        {type(ex).__name__}: {ex}")
        else:
            print(f"ok      {nome}")
    print(f"\n{len(casos) - falhas}/{len(casos)} casos passaram")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
