#!/usr/bin/env python3
"""Testes do hook `require-tester.py` — só stdlib, sem dependência externa.

    python3 plugins/forge/hooks/tests/test_require_tester.py

Todo payload é montado a partir de um PostToolUse REAL capturado na CLI 2.1.272
(`fixtures/posttooluse-agent-completed.json`): copiamos o envelope de verdade e trocamos
apenas `tool_input.subagent_type` e o texto do retorno. Assim o teste não valida um formato
inventado — se a CLI mudar o envelope, basta recapturar a fixture.
"""
import copy
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(os.path.dirname(AQUI), "require-tester.py")
FIXTURE = os.path.join(AQUI, "fixtures", "posttooluse-agent-completed.json")

with open(FIXTURE, encoding="utf-8") as fh:
    ENVELOPE_REAL = json.load(fh)


# Pasta de estado do caso em curso (cada caso é uma sessão nova); trocada pelo main().
ESTADO = [""]


def payload(texto_retorno, *, subagent_type="dev", prompt="implementar a tarefa",
            description="tarefa", status="completed", agent_id=None, tool_response=True):
    """Envelope real com o miolo trocado."""
    d = copy.deepcopy(ENVELOPE_REAL)
    d["tool_input"] = {"description": description, "prompt": prompt,
                       "subagent_type": subagent_type, "run_in_background": False}
    if not tool_response:
        d.pop("tool_response", None)
        return d
    d["tool_response"]["status"] = status
    d["tool_response"]["agentType"] = subagent_type
    # cada invocação real tem `agentId` próprio; o hook deduplica por ele
    CONTADOR[0] += 1
    d["tool_response"]["agentId"] = f"a{CONTADOR[0]:016x}"
    d["tool_response"]["content"] = [{"type": "text", "text": texto_retorno}]
    if agent_id:
        d["agent_id"] = agent_id
    return d


CONTADOR = [0]


def cerca(obj):
    """Como o `dev` devolve de verdade: JSON dentro de cerca ```json."""
    return "```json\n" + json.dumps(obj, ensure_ascii=False) + "\n```"


def roda(entrada):
    """Executa o hook. Devolve (returncode, stdout, additionalContext ou None)."""
    bruto = entrada if isinstance(entrada, str) else json.dumps(entrada, ensure_ascii=False)
    env = dict(os.environ, FORGE_STATE_DIR=ESTADO[0])
    p = subprocess.run([sys.executable, HOOK], input=bruto, capture_output=True, text=True,
                       env=env)
    ctx = None
    if p.stdout.strip():
        ctx = json.loads(p.stdout).get("hookSpecificOutput", {}).get("additionalContext")
    return p.returncode, p.stdout, ctx


# --------------------------------------------------------------------------- casos

CASOS = []


def caso(nome):
    def deco(fn):
        CASOS.append((nome, fn))
        return fn
    return deco


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


@caso("(a) retorno com .tsx + comandos_para_subir -> modo browser")
def _a():
    rc, _, ctx = roda(payload(cerca({
        "status": "OK",
        "arquivos_alterados": ["src/components/Dashboard.tsx", "src/styles/app.css"],
        "build_ok": True,
        "comandos_para_subir": ["npm install", "npm run dev -- --port 5173"],
        "resumo": "dashboard novo",
        "pendencias": [],
    })))
    ok(rc == 0, f"exit {rc}")
    ok(ctx is not None, "não injetou nada")
    ok("modo browser" in ctx, f"não recomendou browser: {ctx!r}")
    ok("modo contrato" not in ctx, "recomendou dois modos")
    ok("Dashboard.tsx" in ctx and "app.css" in ctx, "não listou arquivos_alterados reais")
    ok("npm run dev -- --port 5173" in ctx, "não trouxe comandos_para_subir literais")
    ok("print" in ctx, "modo browser deveria falar em print")


@caso("(b) retorno só com .ts de mcp-server -> modo contrato, nunca browser")
def _b():
    rc, _, ctx = roda(payload(cerca({
        "status": "OK",
        "arquivos_alterados": ["packages/mcp-server/src/adapters/quicksight.ts"],
        "build_ok": True,
        "comandos_para_subir": [],
        "resumo": "adapter novo",
    })))
    ok(rc == 0, f"exit {rc}")
    ok(ctx is not None, "não injetou nada")
    ok("modo contrato" in ctx, f"não recomendou contrato: {ctx!r}")
    ok("modo browser" not in ctx, "FALSO POSITIVO: mcp-server virou browser")
    ok("quicksight.ts" in ctx, "não listou o arquivo")


@caso("(b2) mcp_server, server.test.ts e vite.config.ts nunca disparam browser")
def _b2():
    for arquivos, comandos in (
        (["src/mcp_server/handlers/tools.py"], ["python -m src.mcp_server"]),
        (["packages/api/src/server.test.ts"], []),
        (["vite.config.ts"], ["npm run dev"]),
        (["config/webpack.config.js", "tsconfig.json"], ["npm run build"]),
    ):
        _, _, ctx = roda(payload(cerca({
            "status": "OK", "arquivos_alterados": arquivos, "build_ok": True,
            "comandos_para_subir": comandos, "resumo": "x"})))
        ok(ctx is None or "modo browser" not in ctx,
           f"FALSO POSITIVO browser em {arquivos}: {ctx!r}")
    # teste e config de build sozinhos não podem gerar lembrete nenhum
    _, _, ctx = roda(payload(cerca({
        "status": "OK", "arquivos_alterados": ["packages/api/src/server.test.ts"],
        "build_ok": True, "comandos_para_subir": [], "resumo": "x"})))
    ok(ctx is None, f"teste puro deveria ser silêncio: {ctx!r}")


@caso("(c) retorno só com .md / teste -> silêncio")
def _c():
    rc, out, ctx = roda(payload(cerca({
        "status": "OK",
        "arquivos_alterados": ["README.md", "docs/arquitetura.md",
                               "src/lib/parser.test.ts", "src/types/domain.d.ts"],
        "build_ok": True,
        "comandos_para_subir": [],
        "resumo": "doc e teste",
    })))
    ok(rc == 0, f"exit {rc}")
    ok(out.strip() == "", f"deveria ficar calado, injetou: {ctx!r}")


@caso("(d) status BLOQUEADO -> silêncio")
def _d():
    rc, out, _ = roda(payload(cerca({
        "status": "BLOQUEADO",
        "arquivos_alterados": ["src/pages/Home.tsx"],
        "build_ok": False,
        "comandos_para_subir": ["npm run dev"],
        "resumo": "faltou credencial",
        "pendencias": ["sem token"],
    })))
    ok(rc == 0, f"exit {rc}")
    ok(out.strip() == "", "BLOQUEADO não tem o que validar, deveria ficar calado")


@caso("(e) JSON do dev não parseável -> fallback pelo briefing")
def _e():
    rc, _, ctx = roda(payload(
        "Fiz a tela de login e o roteamento. Não vou devolver JSON desta vez.",
        prompt="ajuste o src/pages/Login.tsx e o tema em src/styles/theme.scss"))
    ok(rc == 0, f"exit {rc}")
    ok(ctx is not None, "fallback não injetou nada")
    ok("FALLBACK" in ctx.upper(), f"não marcou que foi fallback: {ctx!r}")
    ok("Login.tsx" in ctx, "fallback não citou o arquivo do briefing")


@caso("(e2) fallback ignora palavra genérica sem arquivo renderizável")
def _e2():
    rc, out, _ = roda(payload(
        "Pronto, terminei.",
        prompt="ajuste o layout do dashboard e a rota do endpoint no servidor"))
    ok(rc == 0, f"exit {rc}")
    ok(out.strip() == "", "palavra genérica voltou a disparar lembrete (era o ruído antigo)")


@caso("(f) payload ilegível -> exit 0 silencioso")
def _f():
    for bruto in ("", "isto não é json", "[1,2,3]", "null", '{"tool_input": 42}'):
        rc, out, _ = roda(bruto)
        ok(rc == 0, f"exit {rc} para {bruto!r}")
        ok(out.strip() == "", f"falou em payload ilegível {bruto!r}: {out!r}")


@caso("(g) agent_id presente -> silêncio (só a sessão-raiz orquestra)")
def _g():
    rc, out, _ = roda(payload(cerca({
        "status": "OK", "arquivos_alterados": ["src/App.tsx"], "build_ok": True,
        "comandos_para_subir": ["npm run dev"], "resumo": "x"}), agent_id="a93b7aa2fcdf0fbba"))
    ok(rc == 0, f"exit {rc}")
    ok(out.strip() == "", "subagente despachando subagente não deveria gerar lembrete")


@caso("(h) subagent_type scout -> silêncio")
def _h():
    for tipo in ("scout", "tester", "spike-dev", ""):
        rc, out, _ = roda(payload(cerca({
            "status": "OK", "arquivos_alterados": ["src/App.tsx"], "build_ok": True,
            "comandos_para_subir": ["npm run dev"], "resumo": "x"}), subagent_type=tipo))
        ok(rc == 0, f"exit {rc}")
        ok(out.strip() == "", f"subagent_type {tipo!r} não deveria gerar lembrete")


@caso("(i) status != completed (async/erro) -> silêncio")
def _i():
    for st in ("async_launched", "error", "cancelled"):
        rc, out, _ = roda(payload(cerca({
            "status": "OK", "arquivos_alterados": ["src/App.tsx"], "build_ok": True,
            "comandos_para_subir": ["npm run dev"], "resumo": "x"}), status=st))
        ok(rc == 0, f"exit {rc}")
        ok(out.strip() == "", f"status {st!r} não deveria gerar lembrete")
    rc, out, _ = roda(payload("", tool_response=False))
    ok(rc == 0 and out.strip() == "", "sem tool_response deveria ficar calado")


@caso("(j) .yaml aplicado e comandos sem renderizável -> modo contrato")
def _j():
    _, _, ctx = roda(payload(cerca({
        "status": "OK", "arquivos_alterados": ["dashboards/vendas.dsl.yaml"],
        "build_ok": True, "comandos_para_subir": [], "resumo": "yaml"})))
    ok(ctx and "modo contrato" in ctx, f"yaml deveria ser contrato: {ctx!r}")
    _, _, ctx = roda(payload(cerca({
        "status": "OK", "arquivos_alterados": ["src/core/compiler.py"],
        "build_ok": True, "comandos_para_subir": ["python -m compiler build"],
        "resumo": "compilador"})))
    ok(ctx and "modo contrato" in ctx, f"comandos sem renderizável = contrato: {ctx!r}")
    ok("python -m compiler build" in ctx, "não trouxe o comando literal")
    ok("print" not in ctx, "modo contrato não deve pedir print")


@caso("(k) .tsx sem comandos_para_subir -> contrato, nunca browser")
def _k():
    _, _, ctx = roda(payload(cerca({
        "status": "OK", "arquivos_alterados": ["src/components/Card.tsx"],
        "build_ok": True, "comandos_para_subir": [], "resumo": "card"})))
    ok(ctx is not None, "não injetou nada")
    ok("modo browser" not in ctx, "browser exige comandos_para_subir")
    ok("modo contrato" in ctx, f"esperava contrato: {ctx!r}")


@caso("(l) texto solto em volta da cerca e lista longa truncada em 5")
def _l():
    arquivos = [f"src/views/Tela{i}.tsx" for i in range(1, 9)]
    corpo = ("Terminei a tarefa. Segue o retorno:\n\n"
             + cerca({"status": "OK", "arquivos_alterados": arquivos, "build_ok": True,
                      "comandos_para_subir": ["pnpm dev"], "resumo": "8 telas"})
             + "\n\nQualquer coisa me chame.")
    _, _, ctx = roda(payload(corpo))
    ok(ctx and "modo browser" in ctx, f"não achou o JSON no texto solto: {ctx!r}")
    ok("Tela5.tsx" in ctx and "Tela6.tsx" not in ctx, "não truncou em 5")
    ok("…" in ctx, "não marcou o truncamento")
    ok("pnpm dev" in ctx, "perdeu o comando literal")


@caso("(m) fixtures reais capturadas na CLI 2.1.272 não quebram o hook")
def _m():
    base = os.path.join(AQUI, "fixtures")
    for nome in sorted(os.listdir(base)):
        if not nome.startswith("posttooluse-agent-completed"):
            continue  # as demais são de SubagentStop/Stop/async, cobertas abaixo
        with open(os.path.join(base, nome), encoding="utf-8") as fh:
            d = json.load(fh)
        rc, _, _ = roda(d)
        ok(rc == 0, f"exit {rc} na fixture {nome}")
        ok(d["tool_response"]["status"] == "completed",
           f"fixture {nome} deveria ter status completed")
        ok(isinstance(d["tool_response"]["content"][0]["text"], str),
           f"fixture {nome} sem content[0].text")

# ----------------------------------------------------- ordem dos eventos e vereditos

ENTREGA_UI = {"status": "OK", "arquivos_alterados": ["src/components/Card.tsx"],
              "build_ok": True, "comandos_para_subir": ["pnpm dev"], "resumo": "card"}


def dev_entrega():
    return payload(cerca(ENTREGA_UI))


def tester_diz(veredito, tipo="tester", **extra):
    corpo = {"modo": "browser", "veredito": veredito, "falhas": [], "evidencias": [],
             "logs_relevantes": [], "recomendacao_para_dev": ""}
    corpo.update(extra)
    return payload(cerca(corpo), subagent_type=tipo)


def pendente():
    return os.path.isfile(os.path.join(ESTADO[0], "pendente"))


@caso("(n) dev marca a pendência e PASSOU a limpa, em silêncio")
def _n():
    _, _, ctx = roda(dev_entrega())
    ok(ctx and "validação pendente" in ctx, "dev não pediu validação")
    ok(pendente(), "dev não deixou pendência")
    rc, out, _ = roda(tester_diz("PASSOU"))
    ok(rc == 0 and out.strip() == "", f"PASSOU deveria ser silencioso: {out!r}")
    ok(not pendente(), "PASSOU não limpou a pendência")


@caso("(o) dev depois de PASSOU reabre a pendência")
def _o():
    roda(dev_entrega())
    roda(tester_diz("PASSOU"))
    ok(not pendente(), "PASSOU não limpou a pendência")
    _, _, ctx = roda(dev_entrega())
    ok(ctx and "validação pendente" in ctx, "segundo dev não voltou a pedir validação")
    ok(pendente(), "dev depois do PASSOU não reabriu a pendência")
    roda(tester_diz("PASSOU"))
    ok(not pendente(), "novo PASSOU não limpou a pendência")


@caso("(p) BLOQUEADO não aprova: mantém a pendência e manda resolver o ambiente")
def _p():
    roda(dev_entrega())
    rc, _, ctx = roda(tester_diz(
        "BLOQUEADO", bloqueio={"o_que_impediu": "extensão do Chrome indisponível",
                               "o_que_destravaria": "abrir o Chrome com a extensão"}))
    ok(rc == 0, f"exit {rc}")
    ok(ctx and "BLOQUEADA" in ctx, f"não sinalizou BLOQUEADO: {ctx!r}")
    ok("NÃO aprovada" in ctx and "não é aprovação" in ctx, "não negou a aprovação")
    ok("ambiente" in ctx and "usuário" in ctx, "não mandou resolver o ambiente/perguntar")
    ok("extensão do Chrome indisponível" in ctx, "não repetiu o que impediu")
    ok(pendente(), "BLOQUEADO limpou a pendência (aprovou por engano)")


@caso("(q) FALHOU mantém a pendência e manda devolver ao dev")
def _q():
    roda(dev_entrega())
    _, _, ctx = roda(tester_diz(
        "FALHOU", falhas=[{"tipo": "visual", "onde": "Card", "viewport": "mobile",
                           "descricao": "botão sai 40px do container"}],
        recomendacao_para_dev="conter o botão"))
    ok(ctx and "FALHOU" in ctx, f"não sinalizou FALHOU: {ctx!r}")
    ok("botão sai 40px do container" in ctx and "conter o botão" in ctx, "perdeu a descrição")
    ok("NÃO está aprovada" in ctx, "não negou a aprovação")
    ok(pendente(), "FALHOU limpou a pendência")


@caso("(r) veredito ilegível com pendência -> lembra; sem pendência -> silêncio")
def _r():
    sem = payload("terminei, tudo certo", subagent_type="tester")
    rc, out, _ = roda(sem)
    ok(rc == 0 and out.strip() == "", "sem pendência deveria ficar calado")
    roda(dev_entrega())
    _, _, ctx = roda(sem)
    ok(ctx and "veredito" in ctx, f"não avisou que não há veredito: {ctx!r}")
    ok(pendente(), "retorno sem veredito limpou a pendência")


def tester_em_prosa(texto):
    return payload(texto, subagent_type="tester")


@caso("(r2) veredito só em prosa vale quando não há JSON")
def _r2():
    roda(dev_entrega())
    rc, out, _ = roda(tester_em_prosa("Rodei os E2E nos dois viewports.\n\n**Veredito: PASSOU.**"))
    ok(rc == 0 and out.strip() == "", f"PASSOU em prosa deveria ser silencioso: {out!r}")
    ok(not pendente(), "PASSOU em prosa não limpou a pendência")
    roda(dev_entrega())
    _, _, ctx = roda(tester_em_prosa("O botão vaza no mobile.\nVeredito:** FALHOU"))
    ok(ctx and "FALHOU" in ctx, f"FALHOU em prosa não sinalizou: {ctx!r}")
    ok(pendente(), "FALHOU em prosa limpou a pendência")


@caso("(r3) JSON com veredito vence a prosa; prosa ambígua não vale")
def _r3():
    roda(dev_entrega())
    corpo = {"modo": "browser", "veredito": "FALHOU", "falhas": [], "evidencias": [],
             "logs_relevantes": [], "recomendacao_para_dev": "conter o botão"}
    _, _, ctx = roda(tester_em_prosa("Veredito: PASSOU\n" + cerca(corpo)))
    ok(ctx and "FALHOU" in ctx, f"a prosa venceu o JSON: {ctx!r}")
    ok(pendente(), "prosa PASSOU limpou a pendência apesar do JSON FALHOU")
    _, _, ctx = roda(tester_em_prosa("Veredito: FALHOU no mobile.\nVeredito: PASSOU no desktop."))
    ok(ctx and "veredito" in ctx, f"prosa ambígua deveria ser sem veredito: {ctx!r}")
    ok(pendente(), "prosa ambígua limpou a pendência")
    _, _, ctx = roda(tester_em_prosa("passou tudo, veredito favorável"))
    ok(ctx and "veredito" in ctx, f"texto sem a linha Veredito: não deveria valer: {ctx!r}")


@caso("(s) dev BLOQUEADO ou só doc não reabre nem cria pendência")
def _s():
    roda(payload(cerca({"status": "BLOQUEADO", "arquivos_alterados": ["src/A.tsx"],
                        "comandos_para_subir": ["pnpm dev"], "pendencias": ["x"]})))
    roda(payload(cerca({"status": "OK", "arquivos_alterados": ["README.md"],
                        "comandos_para_subir": []})))
    ok(not pendente(), "retorno sem entrega validável criou pendência")
    roda(dev_entrega())
    roda(tester_diz("PASSOU"))
    roda(payload(cerca({"status": "OK", "arquivos_alterados": ["README.md"],
                        "comandos_para_subir": []})))
    ok(not pendente(), "doc depois de PASSOU não deveria reabrir")


@caso("(t) tester ilegível ou agent_id -> exit 0 silencioso e sem tocar o estado")
def _t():
    roda(dev_entrega())
    for entrada in (payload("x", subagent_type="tester", status="error"),
                    tester_diz("PASSOU") | {"agent_id": "sub1"}):
        rc, out, _ = roda(entrada)
        ok(rc == 0 and out.strip() == "", f"deveria ficar calado: {out!r}")
    ok(pendente(), "evento ignorado alterou a pendência")


FORGE_DEV = "forge:dev"
FORGE_TESTER = "forge:tester"


def dev_forge():
    return payload(cerca(ENTREGA_UI), subagent_type=FORGE_DEV)


@caso("(u) forge:dev e forge:tester (plugin instalado): browser, FALHOU e PASSOU")
def _u():
    _, _, ctx = roda(dev_forge())
    ok(ctx and "modo browser" in ctx, f"forge:dev não pediu browser: {ctx!r}")
    ok(pendente(), "forge:dev não deixou pendência")
    _, _, ctx = roda(tester_diz("FALHOU", tipo=FORGE_TESTER, recomendacao_para_dev="conter"))
    ok(ctx and "FALHOU" in ctx, f"forge:tester FALHOU não foi tratado: {ctx!r}")
    ok(pendente(), "FALHOU de forge:tester limpou a pendência")
    rc, out, _ = roda(tester_diz("PASSOU", tipo=FORGE_TESTER))
    ok(rc == 0 and out.strip() == "", f"PASSOU deveria ser silencioso: {out!r}")
    ok(not pendente(), "PASSOU de forge:tester não limpou a pendência")


@caso("(v) com forge:*, só PASSOU posterior ao último dev aprova")
def _v():
    roda(dev_forge())
    roda(tester_diz("PASSOU", tipo=FORGE_TESTER))
    ok(not pendente(), "PASSOU não limpou a pendência")
    _, _, ctx = roda(dev_forge())
    ok(ctx and "validação pendente" in ctx, "forge:dev após PASSOU não reabriu o pedido")
    ok(pendente(), "forge:dev após PASSOU não reabriu a pendência")
    roda(tester_diz("BLOQUEADO", tipo=FORGE_TESTER))
    ok(pendente(), "BLOQUEADO aprovou por engano")
    roda(tester_diz("PASSOU", tipo=FORGE_TESTER))
    ok(not pendente(), "PASSOU posterior ao último dev não aprovou")


@caso("(w) namespace de outro plugin (outro:dev, outro:tester) fica em silêncio")
def _w():
    rc, out, _ = roda(payload(cerca(ENTREGA_UI), subagent_type="outro:dev"))
    ok(rc == 0 and out.strip() == "", f"outro:dev deveria ficar calado: {out!r}")
    ok(not pendente(), "outro:dev criou pendência")
    roda(dev_forge())
    rc, out, _ = roda(tester_diz("PASSOU", tipo="outro:tester"))
    ok(rc == 0 and out.strip() == "", f"outro:tester deveria ficar calado: {out!r}")
    ok(pendente(), "outro:tester limpou a pendência")


# ------------------------------------- CLI 2.1.331: lançamento assíncrono + SubagentStop/Stop
# Envelopes em fixtures/ montados com as chaves medidas por hook de log na 2.1.331.

def _fixture(nome):
    with open(os.path.join(AQUI, "fixtures", nome), encoding="utf-8") as fh:
        return json.load(fh)


TRABALHO_DO_TESTER = {"type": "assistant", "timestamp": "", "message": {
    "role": "assistant", "content": [{"type": "tool_use", "id": "toolu_w", "name": "Bash",
                                      "input": {"command": "pytest -q"}}]}}


def transcript(briefing):
    """Transcript do subagente (fixture real) com o briefing trocado, na pasta do caso."""
    caminho = os.path.join(ESTADO[0], f"transcript-{CONTADOR[0]}.jsonl")
    CONTADOR[0] += 1
    with open(os.path.join(AQUI, "fixtures", "subagent-transcript.jsonl"), encoding="utf-8") as fh:
        linhas = [json.loads(linha) for linha in fh if linha.strip()]
    linhas[0]["message"]["content"] = briefing
    linhas.insert(1, TRABALHO_DO_TESTER)  # o `tester` exercitou algo: PASSOU sem trabalho não vale
    for linha in linhas:
        linha["timestamp"] = _agora_iso()  # a rodada começa agora, depois do que já foi entregue
    with open(caminho, "w", encoding="utf-8") as fh:
        fh.write("\n".join(json.dumps(linha, ensure_ascii=False) for linha in linhas))
    return caminho


def sub_stop(mensagem, *, tipo="forge:dev", agent_id="ab38432b42d35d52a",
             briefing="implementar a tarefa"):
    d = _fixture("subagentstop-dev.json")
    d.update(agent_type=tipo, agent_id=agent_id, last_assistant_message=mensagem,
             agent_transcript_path=transcript(briefing))
    return d


def stop(**extra):
    return _fixture("stop.json") | extra


def tester_lancado(agent_id=None):
    d = _fixture("posttooluse-agent-async-launched.json")
    if agent_id:
        d["agent_id"] = agent_id
    return d


def entregas():
    caminho = os.path.join(ESTADO[0], "pendente")
    if not os.path.isfile(caminho):
        return []
    with open(caminho, encoding="utf-8") as fh:
        return json.load(fh)["entregas"]


def _fixture_estado(nome):
    caminho = os.path.join(ESTADO[0], nome)
    if not os.path.isfile(caminho):
        return {}
    with open(caminho, encoding="utf-8") as fh:
        return json.load(fh)


def bloqueio(out):
    d = json.loads(out) if out.strip() else {}
    return d.get("reason") if d.get("decision") == "block" else None


VEREDITO = {"modo": "browser", "falhas": [], "evidencias": [], "recomendacao_para_dev": ""}


@caso("(x) SubagentStop dev OK com .tsx + comandos -> pendência browser, sem imprimir")
def _x():
    rc, out, _ = roda(sub_stop(cerca(ENTREGA_UI)))
    ok(rc == 0 and out.strip() == "", f"SubagentStop não pode imprimir: {out!r}")
    e = entregas()
    ok(len(e) == 1 and e[0]["modo"] == "browser", f"esperava 1 entrega browser: {e!r}")
    ok(e[0]["arquivos"] == ["src/components/Card.tsx"] and e[0]["agent_id"], f"{e!r}")


@caso("(y) SubagentStop dev BLOQUEADO / tipo alheio -> sem pendência")
def _y():
    roda(sub_stop(cerca({"status": "BLOQUEADO", "arquivos_alterados": ["src/A.tsx"],
                         "comandos_para_subir": ["pnpm dev"], "pendencias": ["x"]})))
    roda(sub_stop(cerca(ENTREGA_UI), tipo="general-purpose"))
    roda(sub_stop(cerca(ENTREGA_UI), tipo="outro:dev"))
    ok(not pendente(), f"criou pendência indevida: {entregas()!r}")


@caso("(z) SubagentStop repetido deduplica; retomado com contrato troca a entrega")
def _z():
    for _ in range(3):
        roda(sub_stop(cerca(ENTREGA_UI)))
    ok(len(entregas()) == 1, f"duplicou: {entregas()!r}")
    roda(sub_stop("esperando o filho", agent_id="dev2",
                  briefing="mexer em src/pages/Login.tsx"))
    ok(len(entregas()) == 2 and "Login.tsx" in entregas()[1]["arquivos"][0],
       f"fallback pelo transcript não anotou: {entregas()!r}")
    roda(sub_stop(cerca({"status": "OK", "arquivos_alterados": ["api/routes/users.ts"],
                         "comandos_para_subir": [], "resumo": "rota"}), agent_id="dev2"))
    roda(sub_stop("texto solto depois", agent_id="dev2"))
    e = entregas()
    ok(len(e) == 2 and e[1]["modo"] == "contrato", f"não trocou nem manteve o contrato: {e!r}")


@caso("(aa) tester PASSOU remove a entrega citada no briefing; sem citação, a mais antiga")
def _aa():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="devA"))
    roda(sub_stop(cerca({"status": "OK", "arquivos_alterados": ["backend/api/routes/users.ts"],
                         "comandos_para_subir": ["pnpm start"], "resumo": "rota"}),
                  agent_id="devB"))
    passou = cerca(VEREDITO | {"veredito": "PASSOU"})
    roda(sub_stop(passou, tipo="forge:tester", agent_id="t1",
                  briefing="valide a rota em api/routes/users.ts com curl"))
    roda(sub_stop(passou, tipo="forge:tester", agent_id="t1",
                  briefing="valide a rota em api/routes/users.ts com curl"))
    e = entregas()
    ok([x["agent_id"] for x in e] == ["devA"], f"removeu a entrega errada ou duas: {e!r}")
    roda(sub_stop(passou, tipo="forge:tester", agent_id="t2", briefing="valide tudo"))
    ok(not pendente(), "PASSOU sem citação não removeu a mais antiga")


@caso("(ab) tester FALHOU mantém a pendência e o Stop cita a falha")
def _ab():
    roda(sub_stop(cerca(ENTREGA_UI)))
    roda(sub_stop(cerca(VEREDITO | {"veredito": "FALHOU",
                                    "recomendacao_para_dev": "conter o botão"}),
                  tipo="forge:tester", agent_id="t1"))
    ok(len(entregas()) == 1, "FALHOU limpou a pendência")
    razao = bloqueio(roda(stop())[1])
    ok(razao and "FALHOU" in razao and "conter o botão" in razao, f"{razao!r}")


@caso("(ac) Stop bloqueia com pendência; libera sem ela, com stop_hook_active e já cobrada")
def _ac():
    rc, out, _ = roda(stop())
    ok(rc == 0 and out.strip() == "", f"sem pendência deveria liberar: {out!r}")
    roda(sub_stop(cerca(ENTREGA_UI)))
    rc, out, _ = roda(stop(stop_hook_active=True))
    ok(rc == 0 and out.strip() == "", f"stop_hook_active deveria liberar: {out!r}")
    em_voo = [{"id": "t", "type": "subagent", "status": "running", "agent_type": "forge:dev"}]
    ok(roda(stop(background_tasks=em_voo))[1].strip() == "", "bloqueou com dev em voo")
    razao = bloqueio(roda(stop())[1])
    ok(razao and "modo browser" in razao and "Card.tsx" in razao, f"não bloqueou: {razao!r}")
    ok("forge:tester" in razao and "usuário" in razao, f"razão incompleta: {razao!r}")
    ok(bloqueio(roda(stop())[1]) is None, "cobrou a mesma entrega duas vezes")
    ok(pendente(), "o Stop não pode limpar a pendência")


@caso("(ad) async_launched de tester na raiz marca andamento; SubagentStop do tester limpa")
def _ad():
    roda(sub_stop(cerca(ENTREGA_UI)))
    rc, out, _ = roda(tester_lancado(agent_id="sub1"))
    ok(rc == 0 and out.strip() == "", "aninhado deveria ficar calado")
    ok(not os.path.isfile(os.path.join(ESTADO[0], "tester-em-andamento")), "aninhado marcou")
    rc, out, _ = roda(tester_lancado())
    ok(rc == 0 and out.strip() == "", f"lançamento deveria ser silencioso: {out!r}")
    ok(roda(stop())[1].strip() == "", "bloqueou com tester em andamento")
    roda(sub_stop(cerca(VEREDITO | {"veredito": "BLOQUEADO"}), tipo="forge:tester",
                  agent_id="t1"))
    ok(pendente(), "BLOQUEADO aprovou por engano")
    razao = bloqueio(roda(stop())[1])
    ok(razao and "BLOQUEADO" in razao, f"tester terminou e o Stop não voltou a cobrar: {razao!r}")


def transcript_estruturado(briefing, retorno):
    """Transcript de agente de workflow: o retorno vai na ferramenta `StructuredOutput`."""
    caminho = os.path.join(ESTADO[0], f"transcript-{CONTADOR[0]}.jsonl")
    CONTADOR[0] += 1
    with open(os.path.join(AQUI, "fixtures", "subagent-transcript-structured.jsonl"),
              encoding="utf-8") as fh:
        linhas = [json.loads(linha) for linha in fh if linha.strip()]
    linhas[0]["message"]["content"] = briefing
    linhas[2]["message"]["content"][0]["input"] = retorno
    linhas.insert(1, TRABALHO_DO_TESTER)
    for linha in linhas:
        linha["timestamp"] = _agora_iso()  # a rodada começa agora, depois do que já foi entregue
    with open(caminho, "w", encoding="utf-8") as fh:
        fh.write("\n".join(json.dumps(linha, ensure_ascii=False) for linha in linhas))
    return caminho


def sub_stop_estruturado(retorno, *, tipo="forge:dev", agent_id="ab38432b42d35d52a",
                         briefing="implementar a tarefa", mensagem="Pronto."):
    d = sub_stop(mensagem, tipo=tipo, agent_id=agent_id)
    d["agent_transcript_path"] = transcript_estruturado(briefing, retorno)
    return d


@caso("(ae) dev de workflow via StructuredOutput com .tsx + comando -> pendência browser")
def _ae():
    rc, out, _ = roda(sub_stop_estruturado(ENTREGA_UI))
    ok(rc == 0 and out.strip() == "", f"SubagentStop não pode imprimir: {out!r}")
    e = entregas()
    ok(len(e) == 1 and e[0]["modo"] == "browser", f"esperava 1 entrega browser: {e!r}")
    ok(e[0]["arquivos"] == ["src/components/Card.tsx"], f"{e!r}")
    vistos = _fixture_estado("vistos.json")
    ok(vistos.get("dev:ab38432b42d35d52a") != "sem-contrato", f"registrou sem-contrato: {vistos!r}")


@caso("(af) tester de workflow via StructuredOutput PASSOU limpa a pendência e o Stop libera")
def _af():
    roda(sub_stop_estruturado(ENTREGA_UI, agent_id="devW"))
    ok(pendente(), "dev de workflow não deixou pendência")
    roda(sub_stop_estruturado(VEREDITO | {"veredito": "PASSOU"}, tipo="forge:tester",
                              agent_id="tW", briefing="valide src/components/Card.tsx"))
    ok(not pendente(), "PASSOU via StructuredOutput não limpou a pendência")
    ok(roda(stop())[1].strip() == "", "Stop cobrou tester que já rodou")


@caso("(ag) tester de workflow via StructuredOutput FALHOU mantém a pendência")
def _ag():
    roda(sub_stop_estruturado(ENTREGA_UI, agent_id="devW"))
    roda(sub_stop_estruturado(VEREDITO | {"veredito": "FALHOU",
                                          "recomendacao_para_dev": "conter o botão"},
                              tipo="forge:tester", agent_id="tW"))
    razao = bloqueio(roda(stop())[1])
    ok(razao and "FALHOU" in razao and "conter o botão" in razao, f"{razao!r}")


@caso("(ah) transcript sem StructuredOutput ou ilegível: comportamento antigo")
def _ah():
    roda(sub_stop("esperando o filho", briefing="mexer em src/pages/Login.tsx"))
    e = entregas()
    ok(len(e) == 1 and "Login.tsx" in e[0]["arquivos"][0], f"fallback pelo briefing: {e!r}")
    d = sub_stop("sem contrato", agent_id="devX")
    d["agent_transcript_path"] = os.path.join(ESTADO[0], "nao-existe.jsonl")
    rc, out, _ = roda(d)
    ok(rc == 0 and out.strip() == "", f"transcript ausente quebrou: {out!r}")
    ruim = os.path.join(ESTADO[0], "ruim.jsonl")
    with open(ruim, "w", encoding="utf-8") as fh:
        fh.write("{nao e json\n\xff\n")
    d["agent_transcript_path"] = ruim
    rc, out, _ = roda(d)
    ok(rc == 0 and out.strip() == "", f"transcript ilegível quebrou: {out!r}")


@caso("(ai) o texto do último retorno tem prioridade sobre o StructuredOutput")
def _ai():
    roda(sub_stop_estruturado(ENTREGA_UI, mensagem=cerca(
        {"status": "OK", "arquivos_alterados": ["api/routes/users.ts"],
         "comandos_para_subir": [], "resumo": "rota"})))
    e = entregas()
    ok(len(e) == 1 and e[0]["modo"] == "contrato", f"o texto deveria vencer: {e!r}")


# --- T2 (03/12): reteste pelo MESMO tester, retry com dev novo -------------------------------

def _agora_iso(deslocamento_s=0.0):
    instante = datetime.datetime.now(datetime.timezone.utc)
    return (instante + datetime.timedelta(seconds=deslocamento_s)).isoformat()


def transcript_rodadas(mensagens, *, trabalhou=True):
    """Transcript de `tester` com várias mensagens de usuário: [(texto, timestamp ISO)]. A
    primeira é o briefing; as seguintes, o reteste por SendMessage. `trabalhou` acrescenta um
    `tool_use` (sem ele, PASSOU não vale mesmo na 1ª rodada)."""
    caminho = os.path.join(ESTADO[0], f"transcript-{CONTADOR[0]}.jsonl")
    CONTADOR[0] += 1
    linhas = [{"type": "user", "timestamp": ts, "message": {"role": "user", "content": texto}}
              for texto, ts in mensagens]
    if trabalhou:
        linhas.append(TRABALHO_DO_TESTER | {"timestamp": mensagens[-1][1]})
    with open(caminho, "w", encoding="utf-8") as fh:
        fh.write("\n".join(json.dumps(linha, ensure_ascii=False) for linha in linhas))
    return caminho


# Formato REAL dos registros (transcripts de subagente da CLI 2.1.333, `timestamp` ISO com Z).
COORDENADOR = "The coordinator sent a message while you were working:\n"
ORIGEM_COORDENADOR = {"isMeta": True, "origin": {"kind": "coordinator"}}


def _iso_z(deslocamento_s=0.0):
    return _agora_iso(deslocamento_s).replace("+00:00", "Z")


def _usuario(conteudo, ts, **extra):
    """Registro `role=user` como a CLI grava: texto puro ou lista de blocos."""
    return {"type": "user", "timestamp": ts,
            "message": {"role": "user", "content": conteudo}} | extra


def _assistente(ts, texto="Pronto.", ferramenta=None):
    """Com `ferramenta` o agente segue trabalhando (`tool_use`); sem, encerra o turno."""
    bloco = {"type": "text", "text": texto}
    if ferramenta:
        bloco = {"type": "tool_use", "id": "toolu_01", "name": ferramenta, "input": {}}
    return {"type": "assistant", "timestamp": ts,
            "message": {"role": "assistant", "content": [bloco],
                        "stop_reason": "tool_use" if ferramenta else "end_turn"}}


def _resultado_de_ferramenta(ts):
    return _usuario([{"type": "tool_result", "tool_use_id": "toolu_01", "content": "ok"}], ts)


def transcript_real(registros):
    caminho = os.path.join(ESTADO[0], f"transcript-{CONTADOR[0]}.jsonl")
    CONTADOR[0] += 1
    with open(caminho, "w", encoding="utf-8") as fh:
        fh.write("\n".join(json.dumps(r, ensure_ascii=False) for r in registros))
    return caminho


def tester_stop(veredito, agent_id, caminho, **extra):
    d = sub_stop(cerca(VEREDITO | {"veredito": veredito} | extra), tipo="forge:tester",
                 agent_id=agent_id)
    d["agent_transcript_path"] = caminho
    return d


def send_message(destino, *, agent_id=None):
    d = _fixture("posttooluse-agent-async-launched.json")
    d.update(tool_name="SendMessage", tool_input={"to": destino, "message": "reteste"},
             tool_response={"success": True, "message": f"Message sent to {destino}"})
    if agent_id:
        d["agent_id"] = agent_id
    return d


def tester_marcado():
    return os.path.isfile(os.path.join(ESTADO[0], "tester-em-andamento"))


@caso("(aj) RT05 caso real: dev retomado + reteste pelo MESMO tester (FALHOU->PASSOU) libera")
def _aj():
    briefing = ("Valide src/components/Card.tsx em modo browser", _agora_iso(-60))
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    roda(tester_stop("FALHOU", "t1", transcript_rodadas([briefing]),
                     recomendacao_para_dev="conter o botão"))
    ok(bloqueio(roda(stop())[1]), "FALHOU deveria cobrar")
    roda(sub_stop(cerca(ENTREGA_UI | {"resumo": "botão contido"}), agent_id="d1"))
    roda(send_message("t1"))
    ok(tester_marcado(), "SendMessage ao tester não marcou o reteste em voo")
    ok(roda(stop())[1].strip() == "", "Stop cobrou com o reteste em voo")
    reteste = _iso_z()
    rodadas = transcript_real([
        _usuario(*briefing),
        _assistente(briefing[1], cerca(VEREDITO | {"veredito": "FALHOU"})),
        _usuario(COORDENADOR + "Corrigido, revalide", reteste, **ORIGEM_COORDENADOR),
        _assistente(reteste, ferramenta="Bash"),
        _resultado_de_ferramenta(reteste),
        _assistente(reteste, cerca(VEREDITO | {"veredito": "PASSOU"}))])
    roda(tester_stop("PASSOU", "t1", rodadas))
    ok(not pendente(), f"o 2º veredito do mesmo tester foi descartado: {entregas()!r}")
    ok(not tester_marcado(), "o veredito não limpou o tester em voo")
    ok(roda(stop())[1].strip() == "", "Stop bloqueou depois do PASSOU do reteste")


@caso("(ak) RT06b BLOQUEADO->PASSOU no mesmo tester limpa; veredito repetido não reaplica")
def _ak():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    caminho = transcript_rodadas([("Valide src/components/Card.tsx", _agora_iso())])
    roda(tester_stop("BLOQUEADO", "t1", caminho))
    roda(tester_stop("BLOQUEADO", "t1", caminho))
    ok(len(entregas()) == 1, "BLOQUEADO aprovou por engano")
    roda(tester_stop("PASSOU", "t1", caminho))
    ok(not pendente(), f"PASSOU depois de BLOQUEADO no mesmo agente ficou pendente: {entregas()!r}")
    roda(sub_stop(cerca(ENTREGA_UI | {"resumo": "outra entrega"}), agent_id="d2"))
    roda(tester_stop("PASSOU", "t1", caminho))
    ok(len(entregas()) == 1, "SubagentStop repetido do mesmo PASSOU aprovou entrega nova")


@caso("(al) RT12 SendMessage marca reteste só para tester conhecido (id ou name), só na raiz")
def _al():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    roda(send_message("d1"))
    ok(not tester_marcado(), "SendMessage a um dev marcou tester em voo")
    roda(send_message("t9"))
    ok(not tester_marcado(), "SendMessage a destino desconhecido marcou tester em voo")
    lancado = tester_lancado()
    lancado["tool_input"]["name"] = "validador"
    roda(lancado)
    os.remove(os.path.join(ESTADO[0], "tester-em-andamento"))
    roda(send_message("validador", agent_id="sub1"))
    ok(not tester_marcado(), "SendMessage de subagente marcou tester em voo")
    roda(send_message("validador"))
    ok(tester_marcado(), "SendMessage ao tester lançado com name não marcou")


@caso("(am) RT13 retry com dev novo: PASSOU sem citação cobre o que veio antes da rodada")
def _am():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    roda(tester_stop("FALHOU", "t1", transcript_rodadas([("Valide a tarefa", _agora_iso())])))
    roda(sub_stop(cerca(ENTREGA_UI | {"arquivos_alterados": ["src/components/Card.tsx",
                                                            "src/components/Extra.tsx"],
                                      "resumo": "2ª tentativa"}), agent_id="d2"))
    inicio = _agora_iso()
    time.sleep(0.05)
    roda(sub_stop(cerca(ENTREGA_UI | {"arquivos_alterados": ["src/pages/Outra.tsx"],
                                      "resumo": "outra tarefa"}), agent_id="d3"))
    roda(tester_stop("PASSOU", "t2", transcript_rodadas([("Valide a tarefa T3", inicio)])))
    ok([e["agent_id"] for e in entregas()] == ["d3"],
       f"devia cobrir d1 e d2 e manter d3 (entregue depois da rodada): {entregas()!r}")


@caso("(an) N13: dev corrige DEPOIS de a rodada começar; PASSOU sem citação não a cobre")
def _an():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    inicio = _agora_iso()
    time.sleep(0.05)
    roda(sub_stop(cerca(ENTREGA_UI | {"resumo": "correção"}), agent_id="d1"))
    roda(tester_stop("PASSOU", "t1", transcript_rodadas([("Valide a tarefa", inicio)])))
    ok(len(entregas()) == 1, f"PASSOU cobriu entrega posterior à rodada: {entregas()!r}")
    ok(bloqueio(roda(stop())[1]), "Stop liberou entrega que o tester não viu")


@caso("(ao) N14/N15b: sem hora da rodada, sem citação e 2 tarefas: ambíguo; registrada_em ilegível não é coberta")
def _ao():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    roda(sub_stop(cerca(ENTREGA_UI | {"arquivos_alterados": ["src/pages/B.tsx"]}), agent_id="d2"))
    sem_hora = transcript_rodadas([("Valide a tarefa", "")])
    roda(tester_stop("PASSOU", "t1", sem_hora))
    ok([e["agent_id"] for e in entregas()] == ["d1", "d2"],
       f"PASSOU ambíguo sem hora limpou algo: {entregas()!r}")
    roda(tester_stop("PASSOU", "t1b", transcript_rodadas([("Valide src/pages/B.tsx", "")])))
    ok([e["agent_id"] for e in entregas()] == ["d1"], f"citação sem hora: {entregas()!r}")
    d = tester_stop("PASSOU", "t2", sem_hora)
    d.pop("agent_transcript_path")
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d3"))
    roda(d)
    ok(not pendente(), f"sem transcript, d1 e d3 são a mesma tarefa (mesmo arquivo): {entregas()!r}")
    roda(sub_stop(cerca(ENTREGA_UI | {"arquivos_alterados": ["src/pages/B.tsx"]}), agent_id="d4"))
    caminho = os.path.join(ESTADO[0], "pendente")
    for i, ruim in enumerate(("abc", None, [1], {"t": 1}, -1, True)):
        with open(caminho, encoding="utf-8") as fh:
            estado = json.load(fh)
        estado["entregas"][0]["registrada_em"] = ruim
        with open(caminho, "w", encoding="utf-8") as fh:
            json.dump(estado, fh)
        rodada = transcript_rodadas([("Valide", _agora_iso())])
        rc, _, _ = roda(tester_stop("PASSOU", f"t{3 + i}", rodada))
        ok(rc == 0 and pendente(),
           f"registrada_em={ruim!r} quebrou ou foi dada como vista: {entregas()!r}")


# Mensagens `role=user` com texto que o runtime grava NO MEIO da rodada (formato real).
RUIDOS_DE_RUNTIME = {
    "skill carregada": _usuario(
        [{"type": "text", "text": "Base directory for this skill: /home/u/.claude/skills/"
                                  "e2e-chrome\n\n# E2E com Chrome"}],
        "", isMeta=True, sourceToolUseID="toolu_01"),
    "<command-message>": _usuario(
        [{"type": "text", "text": "<command-message>forge-visual:visual-guardrails"
                                  "</command-message>\n<command-name>/visual-guardrails"
                                  "</command-name>"}], "", isMeta=True),
    "[Image: …] do print": _usuario(
        "[Image: original 1280x720, displayed at 1280x720. Multiply coordinates by 1.00 to "
        "map to original image.]", "", isMeta=True),
    "[SYSTEM NOTIFICATION]": _usuario(
        "[SYSTEM NOTIFICATION - NOT USER INPUT] This is an automated message: background "
        "task finished", "", isMeta=True,
        origin={"kind": "task-notification", "producer": "session-task"}),
    "coordenador com o agente trabalhando": _usuario(
        COORDENADOR + "confira também o mobile", "", **ORIGEM_COORDENADOR),
}


def _ruido_nao_reinicia_rodada(ruido):
    """Briefing em t0, correção do `dev` em t1 > t0, ruído de runtime em t2 > t1, PASSOU
    sem arquivo citado: o tester pode ter validado antes da correção, então ela fica."""
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    inicio = _iso_z()
    time.sleep(0.05)
    roda(sub_stop(cerca(ENTREGA_UI | {"resumo": "correção"}), agent_id="d1"))
    depois = _iso_z()
    rodada = transcript_real([
        _usuario("Valide a tarefa em modo browser", inicio),
        _assistente(inicio, ferramenta="Bash"),
        _resultado_de_ferramenta(inicio),
        ruido | {"timestamp": depois},
        _assistente(depois, cerca(VEREDITO | {"veredito": "PASSOU"}))])
    roda(tester_stop("PASSOU", "t1", rodada))
    ok(len(entregas()) == 1, f"o ruído reiniciou a rodada e cobriu a correção: {entregas()!r}")
    ok(bloqueio(roda(stop())[1]), "Stop liberou a correção que o tester não viu")


for _nome, _ruido in RUIDOS_DE_RUNTIME.items():
    caso(f"(ap) D10 ruído de runtime ({_nome}) não reinicia a rodada")(
        lambda r=_ruido: _ruido_nao_reinicia_rodada(r))


@caso("(aq) D10 reteste real do coordenador (agente parado) reinicia a rodada e cobre a correção")
def _aq():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    inicio = _iso_z()
    time.sleep(0.05)
    roda(sub_stop(cerca(ENTREGA_UI | {"resumo": "correção"}), agent_id="d1"))
    reteste = _iso_z()
    rodada = transcript_real([
        _usuario("Valide a tarefa em modo browser", inicio),
        _assistente(inicio, cerca(VEREDITO | {"veredito": "FALHOU"})),
        _usuario(COORDENADOR + "Corrigido, revalide", reteste, **ORIGEM_COORDENADOR),
        _assistente(reteste, ferramenta="Bash"),
        _resultado_de_ferramenta(reteste),
        RUIDOS_DE_RUNTIME["[Image: …] do print"] | {"timestamp": _iso_z(1)},
        _assistente(reteste, cerca(VEREDITO | {"veredito": "PASSOU"}))])
    roda(tester_stop("PASSOU", "t1", rodada))
    ok(not pendente(), f"o reteste do coordenador não reiniciou a rodada: {entregas()!r}")
    ok(roda(stop())[1].strip() == "", "Stop bloqueou depois do PASSOU do reteste")


@caso("(ar) E05 PASSOU que cita o arquivo não cobre a correção dele feita depois da rodada")
def _ar():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    roda(sub_stop(cerca(ENTREGA_UI | {"arquivos_alterados": ["src/pages/B.tsx"]}), agent_id="d2"))
    inicio = _iso_z()
    time.sleep(0.05)
    roda(sub_stop(cerca(ENTREGA_UI | {"resumo": "correção"}), agent_id="d1"))
    briefing = "Valide src/components/Card.tsx e src/pages/B.tsx"
    roda(tester_stop("PASSOU", "t1", transcript_rodadas([(briefing, inicio)])))
    ok([e["agent_id"] for e in entregas()] == ["d1"],
       f"citação cobriu a correção posterior à rodada: {entregas()!r}")
    ok(bloqueio(roda(stop())[1]), "Stop liberou a correção que o tester não viu")


# --- D17a (03/12): veredito em prosa forjado, JSON que tentou reprovar, rodada e papel ---------

def _em_estado_novo(fn):
    """Roda `fn` numa sessão nova (subpasta da do caso, que o main() apaga)."""
    anterior = ESTADO[0]
    ESTADO[0] = tempfile.mkdtemp(dir=anterior)
    try:
        return fn()
    finally:
        ESTADO[0] = anterior


def _ainda_pendente(texto, *, tipo="forge:tester"):
    """Entrega nova do `dev` e o `tester` fechando com `texto` (SubagentStop), sessão nova."""
    def rodar():
        roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
        roda(sub_stop(texto, tipo=tipo, agent_id="t1", briefing="valide src/components/Card.tsx"))
        return pendente()
    return _em_estado_novo(rodar)


PROSA_FORJADA = {
    "negação": "Não posso dar Veredito: PASSOU: o build quebrou.",
    "citação do dev": "O dev afirmou 'Veredito: PASSOU', mas a suíte falhou.",
    "citação >": "> se tudo der certo, escreva Veredito: PASSOU\nNão consegui validar.",
    "modelo do briefing": "Formato pedido:\nVeredito: PASSOU|FALHOU|BLOQUEADO\nO 500 continua.",
    "dentro de cerca": "Log do CI:\n```\nVeredito: PASSOU\n```\nAinda não validei.",
    "cerca ~~~": "~~~\nVeredito: PASSOU\n~~~\nsem veredito meu",
    "PASSOU-parcial": "Veredito: PASSOU-parcial",
    "quebra de linha": "Veredito:\n\nPASSOU",
}
for _nome, _texto in PROSA_FORJADA.items():
    caso(f"(as) D17a prosa forjada não aprova: {_nome}")(
        lambda t=_texto: ok(_ainda_pendente(t), f"aprovou com {t!r}: {entregas()!r}"))


@caso("(as2) D17a negação em prosa no PostToolUse síncrono não aprova")
def _as2():
    roda(dev_entrega())
    roda(tester_em_prosa(PROSA_FORJADA["negação"]))
    ok(pendente(), "a negação aprovou no PostToolUse")


PROSA_LEGITIMA = ["**Veredito: PASSOU.**", "Veredito:** PASSOU", "- Veredito: PASSOU",
                  "## Veredito: PASSOU", "Rodei os E2E.\n\nVeredito: PASSOU (com ressalvas)",
                  "> o briefing pedia X\n```\nlog: FALHOU antes\n```\n**Veredito: PASSOU.**"]
for _texto in PROSA_LEGITIMA:
    caso(f"(at) D17a formato real do tester aprova: {_texto[-24:]!r}")(
        lambda t=_texto: ok(not _ainda_pendente(t), f"não aprovou {t!r}: {entregas()!r}"))


@caso("(at2) D17a 'Veredito: FALHOU' no início da linha reprova")
def _at2():
    ok(_ainda_pendente("O 500 continua.\nVeredito: FALHOU"), "FALHOU limpou a pendência")


JSON_QUE_REPROVA = {
    "malformado": '```json\n{"veredito": "FALHOU", "falhas": [],}\n```',
    "FALHOU.": '```json\n{"veredito": "FALHOU.", "recomendacao_para_dev": "x"}\n```',
    "REPROVADO": '{"veredito": "REPROVADO", "falhas": [{"descricao": "500"}]}',
}
for _nome, _json in JSON_QUE_REPROVA.items():
    caso(f"(au) D17a prosa PASSOU não vence JSON que tentou reprovar ({_nome})")(
        lambda j=_json: ok(_ainda_pendente("Veredito: PASSOU\n" + j), f"aprovou com {j!r}"))


def _estruturado(ts, veredito):
    return {"type": "assistant", "timestamp": ts, "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "toolu_so", "name": "StructuredOutput",
         "input": VEREDITO | {"veredito": veredito}}]}}


@caso("(av) D17a StructuredOutput PASSOU de rodada antiga não vence a prosa FALHOU da atual")
def _av():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    inicio = _iso_z()
    roda(sub_stop(cerca(ENTREGA_UI | {"resumo": "correção"}), agent_id="d1"))
    reteste = _iso_z()
    rodadas = transcript_real([
        _usuario("Valide src/components/Card.tsx", inicio), _estruturado(inicio, "PASSOU"),
        _resultado_de_ferramenta(inicio), _assistente(inicio, "Pronto."),
        _usuario(COORDENADOR + "revalide", reteste, **ORIGEM_COORDENADOR)])
    d = sub_stop("O 500 continua.\nVeredito: FALHOU", tipo="forge:tester", agent_id="t1")
    d["agent_transcript_path"] = rodadas
    roda(d)
    ultimo = _fixture_estado("pendente").get("ultimo_veredito") or {}
    ok(pendente() and ultimo.get("veredito") == "FALHOU", f"SO antigo venceu: {ultimo!r}")


@caso("(av2) D17a StructuredOutput DA rodada atual vence a prosa")
def _av2():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    agora = _iso_z()
    d = sub_stop("Veredito: PASSOU", tipo="forge:tester", agent_id="t1")
    d["agent_transcript_path"] = transcript_real([
        _usuario("Valide src/components/Card.tsx", agora), _estruturado(agora, "FALHOU")])
    roda(d)
    ok(pendente(), "a prosa PASSOU venceu o StructuredOutput FALHOU da rodada")


@caso("(aw) D17a reteste com trabalho e o MESMO texto depois de entrega nova aprova; repetido não")
def _aw():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    briefing = _iso_z()
    registros = [_usuario("Valide src/components/Card.tsx", briefing),
                 _assistente(briefing, ferramenta="Bash"), _resultado_de_ferramenta(briefing)]
    d = sub_stop("Veredito: PASSOU", tipo="forge:tester", agent_id="t1")
    d["agent_transcript_path"] = transcript_real(registros)
    roda(d)
    ok(not pendente(), "1º PASSOU não aprovou")
    roda(sub_stop(cerca(ENTREGA_UI | {"resumo": "v2"}), agent_id="d1"))
    roda(d)
    ok(pendente(), "SubagentStop repetido da mesma rodada aprovou a entrega nova")
    reteste = _iso_z()
    d["agent_transcript_path"] = transcript_real(registros + [
        _assistente(briefing, "Veredito: PASSOU"),
        _usuario(COORDENADOR + "revalide", reteste, **ORIGEM_COORDENADOR),
        _assistente(reteste, ferramenta="Bash"), _resultado_de_ferramenta(reteste)])
    roda(d)
    ok(not pendente(), f"reteste legítimo com o mesmo texto foi descartado: {entregas()!r}")


# Casamento ESTRITO para quem libera (F1-20): só "tester" e "forge:tester" exatos aprovam.
TIPOS_QUE_APROVAM = ["tester", "forge:tester"]
TIPOS_QUE_NAO_APROVAM = [":tester", "outro:tester", "general-purpose", "forge:dev",
                         "forge:scout", "forge:", "forge-dev", "Forge:Tester", "forge-tester",
                         "FORGE-TESTER", "plugin:forge:tester", " forge:tester ", "TESTER"]
for _tipo in TIPOS_QUE_APROVAM:
    caso(f"(ax) D17a papel {_tipo!r} aprova")(
        lambda t=_tipo: ok(not _ainda_pendente("Veredito: PASSOU", tipo=t), f"{t!r} não aprovou"))
for _tipo in TIPOS_QUE_NAO_APROVAM:
    caso(f"(ax) D17a papel {_tipo!r} NÃO aprova")(
        lambda t=_tipo: ok(_ainda_pendente("Veredito: PASSOU", tipo=t), f"{t!r} aprovou"))


PASSOU_JSON = '{"veredito": "PASSOU", "falhas": []}'
SEGUNDO_VEREDITO_QUE_REPROVA = {
    "2º objeto FALHOU": PASSOU_JSON + '\n{"veredito": "FALHOU", "falhas": [{"descricao": "500"}]}',
    "2º trecho malformado": PASSOU_JSON + '\n{"veredito": "FALHOU", "falhas": [],}',
    "2º em cerca": PASSOU_JSON + '\n```json\n{"veredito": "FALHOU"\n```',
    "FALHOU antes do PASSOU": '{"veredito": "FALHOU"}\n' + PASSOU_JSON,
    "aninhado no PASSOU": '{"veredito": "PASSOU", "sub": {"veredito": "FALHOU"}}',
}
for _nome, _texto in SEGUNDO_VEREDITO_QUE_REPROVA.items():
    caso(f"(ay) D19 PASSOU com outro trecho 'veredito' que reprova não aprova ({_nome})")(
        lambda t=_texto: ok(_ainda_pendente(t), f"aprovou com {t!r}"))


@caso("(ay2) D19 o mesmo PASSOU repetido (cerca + eco) aprova")
def _ay2():
    texto = "```json\n" + PASSOU_JSON + "\n```\nResumo: " + PASSOU_JSON
    ok(not _ainda_pendente(texto), f"PASSOU repetido não aprovou: {entregas()!r}")


# --- D24c (03/12): F-8 cobertura do PASSOU -----------------------------------------------

@caso("(az) F-8A dois devs em paralelo, arquivos disjuntos: PASSOU sem citação não limpa nenhum")
def _az():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    roda(sub_stop(cerca(ENTREGA_UI | {"arquivos_alterados": ["src/mcp/tools/billing.ts"],
                                      "resumo": "tool billing"}), agent_id="d2"))
    time.sleep(0.05)
    roda(tester_stop("PASSOU", "t1", transcript_rodadas([("Valide a rota GET /users", _agora_iso())])))
    ok([e["agent_id"] for e in entregas()] == ["d1", "d2"],
       f"PASSOU sem citação com 2 pendentes limpou algo: {entregas()!r}")
    saida = bloqueio(roda(stop())[1])
    ok(saida and MSG_AMBIGUO in saida, f"Stop não explicou o PASSOU ambíguo: {saida!r}")


@caso("(ba) F-8A retry D1->D2 sem hora da rodada (RT13): PASSOU cobre as duas; com a disjunta, ambíguo")
def _ba():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    roda(sub_stop(cerca(ENTREGA_UI | {"arquivos_alterados": ["./src/components/Card.tsx",
                                                            "src/components/Extra.tsx"]}),
                  agent_id="d2"))
    roda(tester_stop("PASSOU", "t0", transcript_rodadas([("Valide a tarefa T3", "")])))
    ok(not pendente(), f"retry da mesma tarefa sem citação devia limpar as duas: {entregas()!r}")
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d4"))
    roda(sub_stop(cerca(ENTREGA_UI | {"arquivos_alterados": ["src/pages/Outra.tsx"]}),
                  agent_id="d3"))
    roda(tester_stop("PASSOU", "t1", transcript_rodadas([("Valide a tarefa T3", "")])))
    ok([e["agent_id"] for e in entregas()] == ["d4", "d3"], f"retry sem hora: {entregas()!r}")
    roda(tester_stop("PASSOU", "t2", transcript_rodadas([("Valide src/pages/Outra.tsx", "")])))
    ok([e["agent_id"] for e in entregas()] == ["d4"], f"citação do caminho: {entregas()!r}")


@caso("(bb) F-8A âncora sem arquivos cobre só ela")
def _bb():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    roda(sub_stop(cerca(ENTREGA_UI | {"arquivos_alterados": [], "comandos_para_subir": [],
                                      "status": "OK", "resumo": "sem arquivos"}), agent_id="d2"))
    if len(entregas()) < 2:
        return  # entrega sem arquivo não gera pendência: nada a comparar
    time.sleep(0.05)
    roda(tester_stop("PASSOU", "t1", transcript_rodadas([("Valide", _agora_iso())])))
    ok([e["agent_id"] for e in entregas()] == ["d1"], f"âncora vazia cobriu demais: {entregas()!r}")


def _rodada2(pergunta_ts, *, ferramenta=None, saida_estruturada=False):
    """Rodada 1 com trabalho e PASSOU; rodada 2 por SendMessage com o tester parado."""
    t1 = _iso_z(-30)
    registros = [_usuario("Valide src/components/Card.tsx", t1), _assistente(t1, ferramenta="Bash"),
                 _resultado_de_ferramenta(t1), _assistente(t1, cerca(VEREDITO | {"veredito": "PASSOU"})),
                 _usuario(COORDENADOR + "Qual porta você usou?", pergunta_ts, **ORIGEM_COORDENADOR)]
    if ferramenta:
        registros += [_assistente(pergunta_ts, ferramenta=ferramenta),
                      _resultado_de_ferramenta(pergunta_ts)]
    if saida_estruturada:
        registros.append({"type": "assistant", "timestamp": pergunta_ts, "message": {
            "role": "assistant", "content": [{"type": "tool_use", "id": "toolu_02",
                                              "name": "StructuredOutput",
                                              "input": VEREDITO | {"veredito": "PASSOU"}}]}})
    registros.append(_assistente(pergunta_ts, cerca(VEREDITO | {"veredito": "PASSOU"})))
    return transcript_real(registros)


@caso("(bc) F-8B rodada 2 sem tool_use: PASSOU repetido não valida a entrega nova")
def _bc():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    time.sleep(0.05)
    roda(tester_stop("PASSOU", "t1", transcript_rodadas([("Valide src/components/Card.tsx",
                                                          _agora_iso())])))
    ok(not pendente(), "rodada 1 sem tool_use (briefing normal) devia valer")
    roda(sub_stop(cerca(ENTREGA_UI | {"resumo": "v2"}), agent_id="d2"))
    time.sleep(0.05)
    pergunta = _iso_z()
    roda(tester_stop("PASSOU", "t1", _rodada2(pergunta)))
    ok([e["agent_id"] for e in entregas()] == ["d2"], f"PASSOU sem trabalho valeu: {entregas()!r}")
    roda(tester_stop("PASSOU", "t1", _rodada2(pergunta, saida_estruturada=True)))
    ok([e["agent_id"] for e in entregas()] == ["d2"], f"StructuredOutput contou como trabalho")
    roda(tester_stop("FALHOU", "t1", _rodada2(pergunta), recomendacao_para_dev="x"))
    ok(bloqueio(roda(stop())[1]), "FALHOU sem trabalho na rodada 2 devia reprovar")


@caso("(bd) F-8B rodada 2 com tool_use: PASSOU vale")
def _bd():
    roda(sub_stop(cerca(ENTREGA_UI), agent_id="d1"))
    time.sleep(0.05)
    roda(tester_stop("PASSOU", "t1", _rodada2(_iso_z(), ferramenta="Bash")))
    ok(not pendente(), f"PASSOU com trabalho na rodada 2 não valeu: {entregas()!r}")


# --- fechamento F-TST-1/2/3 (R5) --------------------------------------------------------

MSG_AMBIGUO = ("PASSOU ambíguo: cite no briefing do tester o caminho ou a tarefa que ele "
               "validou")
ENTREGA_USERS = ENTREGA_UI | {"arquivos_alterados": ["src/api/users.ts"], "resumo": "rota users",
                              "comandos_para_subir": ["pnpm dev"]}
ENTREGA_BILLING = ENTREGA_UI | {"arquivos_alterados": ["src/mcp/tools/billing.ts"],
                                "resumo": "tool billing", "comandos_para_subir": []}


def _dois_devs():
    roda(sub_stop(cerca(ENTREGA_USERS), agent_id="d1"))
    time.sleep(0.02)
    roda(sub_stop(cerca(ENTREGA_BILLING), agent_id="d2"))
    time.sleep(0.05)


def _passou_com(briefing, agent_id="t1"):
    roda(tester_stop("PASSOU", agent_id, transcript_rodadas([(briefing, _agora_iso())])))
    return [e["agent_id"] for e in entregas()]


@caso("(be) F-TST-1 Y01/Y02: sem caminho, a palavra da tarefa (resumo/arquivo) aponta a entrega")
def _be():
    _dois_devs()
    ok(_passou_com("Modo: contrato. Valide a rota GET /users (lista paginada).") == ["d2"],
       f"Y01: {entregas()!r}")
    _em_estado_novo(lambda: (_dois_devs(), ok(
        _passou_com("Modo: contrato. Valide a tool de billing (cobranca).") == ["d1"],
        f"Y02: {entregas()!r}")))


@caso("(bf) F-TST-1 PASSOU ambíguo (2 pendentes, sem citação) não limpa; Stop explica; cita e limpa")
def _bf():
    _dois_devs()
    ok(_passou_com("Valide a entrega.") == ["d1", "d2"], f"limpou sem citação: {entregas()!r}")
    saida = bloqueio(roda(stop())[1])
    ok(saida and MSG_AMBIGUO in saida, f"Stop sem a mensagem de PASSOU ambíguo: {saida!r}")
    ok(_passou_com("Valide src/mcp/tools/billing.ts", "t2") == ["d1"],
       f"citar o caminho limpa só aquela: {entregas()!r}")
    ok(_passou_com("Valide src/api/users.ts", "t3") == [], "citar a outra não a limpou")


@caso("(bg) F-TST-1 controle: uma só entrega pendente com PASSOU sem citação continua limpando")
def _bg():
    roda(sub_stop(cerca(ENTREGA_USERS), agent_id="d1"))
    ok(_passou_com("Valide a entrega.") == [], f"única entrega não limpou: {entregas()!r}")
    ok(roda(stop())[1].strip() == "", "Stop cobrou depois do PASSOU")


@caso("(bh) F-TST-1 rodada desconhecida (sem transcript) segue tolerante, mas ambíguo continua ambíguo")
def _bh():
    roda(sub_stop(cerca(ENTREGA_USERS), agent_id="d1"))
    d = tester_stop("PASSOU", "t1", "")
    d.pop("agent_transcript_path")
    roda(d)
    ok(not pendente(), f"sem transcript, única entrega devia limpar: {entregas()!r}")
    _em_estado_novo(lambda: (_dois_devs(), roda(d), ok(
        [e["agent_id"] for e in entregas()] == ["d1", "d2"],
        f"ambíguo sem transcript limpou algo: {entregas()!r}")))


@caso("(bi) F-TST-2 X02: 1ª rodada com PASSOU sem nenhum tool_use não aprova")
def _bi():
    roda(sub_stop(cerca(ENTREGA_USERS), agent_id="d1"))
    time.sleep(0.05)
    roda(tester_stop("PASSOU", "t1", transcript_rodadas(
        [("Valide src/api/users.ts", _agora_iso())], trabalhou=False)))
    ok(pendente(), "PASSOU sem trabalho na 1ª rodada aprovou")
    roda(tester_stop("PASSOU", "t2", transcript_rodadas(
        [("Valide src/api/users.ts", _agora_iso())], trabalhou=True)))
    ok(not pendente(), "controle: PASSOU com tool_use devia aprovar")


@caso("(bj) F-TST-2 só o StructuredOutput na 1ª rodada não é trabalho; transcript ilegível tolera")
def _bj():
    roda(sub_stop(cerca(ENTREGA_USERS), agent_id="d1"))
    time.sleep(0.05)
    t0 = _iso_z()
    registros = [_usuario("Valide src/api/users.ts", t0), {
        "type": "assistant", "timestamp": t0, "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "toolu_02", "name": "StructuredOutput",
             "input": VEREDITO | {"veredito": "PASSOU"}}]}}]
    roda(tester_stop("PASSOU", "t1", transcript_real(registros)))
    ok(pendente(), "StructuredOutput contou como trabalho na 1ª rodada")
    ilegivel = os.path.join(ESTADO[0], "ilegivel.jsonl")
    with open(ilegivel, "wb") as fh:
        fh.write(b"\xff\xfe nao e jsonl \x00")
    d = tester_stop("PASSOU", "t2", "")
    d["agent_transcript_path"] = ilegivel
    roda(d)
    ok(not pendente(), "transcript ilegível (rodada desconhecida) devia tolerar")


def _escreve_pendente(conteudo):
    with open(os.path.join(ESTADO[0], "pendente"), "w", encoding="utf-8") as fh:
        fh.write(conteudo)


@caso("(bk) F-TST-3 X20/X21: pendente corrompido ou vazio bloqueia o Stop e diz como destravar")
def _bk():
    for lixo in ("{{{ nao e json", "", "[]", '{"entregas": "x"}', '{"entregas": [1]}', "{}"):
        roda(sub_stop(cerca(ENTREGA_USERS), agent_id="d1"))
        _escreve_pendente(lixo)
        saida = bloqueio(roda(stop())[1])
        caminho = os.path.join(ESTADO[0], "pendente")
        ok(saida and "estado de validação corrompido" in saida, f"{lixo!r} liberou: {saida!r}")
        ok(caminho in saida, f"não disse o caminho para apagar: {saida!r}")
        ok(roda(stop(stop_hook_active=True))[1].strip() == "", "com stop_hook_active nunca em laço")
        os.unlink(caminho)
        ok(roda(stop())[1].strip() == "", f"depois de apagar o arquivo o Stop devia liberar ({lixo!r})")


@caso("(bl) F-TST-3 corrompido não é curado em silêncio por um SubagentStop; escrita atômica sem sobras")
def _bl():
    roda(sub_stop(cerca(ENTREGA_USERS), agent_id="d1"))
    _escreve_pendente("{{{ truncado")
    roda(sub_stop(cerca(ENTREGA_BILLING), agent_id="d2"))
    roda(tester_stop("PASSOU", "t1", transcript_rodadas([("Valide src/api/users.ts", _agora_iso())])))
    ok(bloqueio(roda(stop())[1]), "um SubagentStop curou o estado corrompido")
    os.unlink(os.path.join(ESTADO[0], "pendente"))
    roda(sub_stop(cerca(ENTREGA_USERS), agent_id="d3"))
    roda(tester_lancado())
    sobras = [n for n in os.listdir(ESTADO[0]) if n.endswith(".tmp")]
    ok(not sobras, f"temporário de escrita atômica ficou na pasta: {sobras!r}")
    with open(os.path.join(ESTADO[0], "pendente"), encoding="utf-8") as fh:
        ok(json.load(fh)["entregas"][0]["agent_id"] == "d3", "estado regravado ilegível")


def _devs(*listas):
    for i, arquivos in enumerate(listas, 1):
        roda(sub_stop(cerca(ENTREGA_USERS | {"arquivos_alterados": arquivos,
                                             "resumo": f"{i}a tentativa"}), agent_id=f"d{i}"))
        time.sleep(0.02)
    time.sleep(0.05)


@caso("(ca) R6 RT13: D1 users.ts + D2 users.ts/extra.ts; PASSOU sem caminho cobre as duas")
def _ca():
    _devs(["src/api/users.ts"], ["src/api/users.ts", "src/api/extra.ts"])
    ok(_passou_com("Valide a tarefa T3.") == [], f"RT13 não limpou as duas: {entregas()!r}")
    ok(roda(stop())[1].strip() == "", "Stop cobrou depois do PASSOU")


@caso("(cb) R6 mesmo arquivo nas duas entregas: PASSOU sem caminho cobre as duas")
def _cb():
    _devs(["src/api/users.ts"], ["src/api/users.ts"])
    ok(_passou_com("Valide a tarefa T3.") == [], f"mesmo arquivo: {entregas()!r}")


@caso("(cc) R6 sobreposição parcial (A,B x B,C): uma tarefa só")
def _cc():
    _devs(["src/api/a.ts", "src/api/b.ts"], ["src/api/b.ts", "src/api/c.ts"])
    ok(_passou_com("Valide a tarefa T3.") == [], f"sobreposição parcial: {entregas()!r}")


@caso("(cd) R6 cadeia A-B-C: d1 e d3 não dividem arquivo, d2 os liga; PASSOU cobre as três")
def _cd():
    _devs(["src/api/a.ts"], ["src/api/a.ts", "src/api/b.ts"], ["src/api/b.ts"])
    ok(_passou_com("Valide a tarefa T3.") == [], f"cadeia: {entregas()!r}")


@caso("(ce) R6 dois grupos disjuntos: PASSOU sem citação segue ambíguo e não limpa nada")
def _ce():
    _devs(["src/api/users.ts"], ["src/api/users.ts", "src/api/extra.ts"], ["src/mcp/tools/billing.ts"])
    ok(_passou_com("Valide a tarefa T3.") == ["d1", "d2", "d3"],
       f"ambíguo limpou algo: {entregas()!r}")
    saida = bloqueio(roda(stop())[1])
    ok(saida and MSG_AMBIGUO in saida, f"Stop sem a mensagem de ambíguo: {saida!r}")


@caso("(cf) R6 citação limpa o grupo inteiro do arquivo citado e mantém o outro")
def _cf():
    _devs(["src/api/users.ts"], ["src/api/users.ts", "src/api/extra.ts"], ["src/mcp/tools/billing.ts"])
    ok(_passou_com("Valide src/api/extra.ts") == ["d3"], f"citação do grupo: {entregas()!r}")


# --- Rodada 7: cinco furos do catálogo V-F5b ---------------------------------------------

def _stop_bloqueia() -> bool:
    return bool(bloqueio(roda(stop())[1]))


def _dev_e_stop(retorno_texto, agent_id="d1"):
    roda(sub_stop(retorno_texto, agent_id=agent_id))
    return _stop_bloqueia()


@caso("(cg) R7 DV04: dois blocos JSON, exemplo vazio antes do real: vale o último com status")
def _cg():
    vazio = cerca({"arquivos_alterados": []})
    real = cerca(ENTREGA_USERS)
    ok(_dev_e_stop(vazio + "\n" + real), "o exemplo vazio engoliu a entrega real")
    # controle: um bloco só continua valendo; real antes do exemplo sem status também
    ESTADO[0] = tempfile.mkdtemp(prefix="forge-require-tester-")
    ok(_dev_e_stop(real), "JSON único válido deixou de pedir tester")
    ESTADO[0] = tempfile.mkdtemp(prefix="forge-require-tester-")
    ok(_dev_e_stop(real + "\n" + vazio), "exemplo vazio DEPOIS do real apagou a entrega")


@caso("(ch) R7 DV06: arquivos_alterados como string vira lista de um item")
def _ch():
    ok(_dev_e_stop(cerca(ENTREGA_USERS | {"arquivos_alterados": "src/api/users.ts"})),
       "string com caminho de código sumiu")
    ok("src/api/users.ts" in str(entregas()), f"item da string não registrado: {entregas()!r}")
    ESTADO[0] = tempfile.mkdtemp(prefix="forge-require-tester-")
    ok(not _dev_e_stop(cerca(ENTREGA_USERS | {"arquivos_alterados": "README.md",
                                             "comandos_para_subir": []})),
       "string com doc passou a exigir tester")
    ESTADO[0] = tempfile.mkdtemp(prefix="forge-require-tester-")
    ok(_dev_e_stop(cerca(ENTREGA_USERS)), "controle: lista normal deixou de exigir tester")


@caso("(ci) R7 DV06: tipo inválido em arquivos_alterados registra a entrega como pendente")
def _ci():
    for invalido in (42, {"a": 1}, True):
        ESTADO[0] = tempfile.mkdtemp(prefix="forge-require-tester-")
        ok(_dev_e_stop(cerca(ENTREGA_USERS | {"arquivos_alterados": invalido})),
           f"{invalido!r} fez a entrega sumir")
    ESTADO[0] = tempfile.mkdtemp(prefix="forge-require-tester-")
    ok(not _dev_e_stop(cerca(ENTREGA_USERS | {"arquivos_alterados": []})),
       "lista vazia (válida) passou a exigir tester")


@caso("(cj) R7 DV09: package.json com comandos_para_subir exige tester; sem comando, só .forge e doc não")
def _cj():
    base = ENTREGA_USERS | {"comandos_para_subir": ["pnpm dev"]}
    ok(_dev_e_stop(cerca(base | {"arquivos_alterados": ["package.json"]})),
       "package.json com comando de subida passou sem tester")
    for arquivos, comandos in ((["package.json"], []), (["yarn.lock"], ["pnpm dev"]),
                               (["README.md", "docs/x.md"], ["pnpm dev"])):
        ESTADO[0] = tempfile.mkdtemp(prefix="forge-require-tester-")
        ok(not _dev_e_stop(cerca(base | {"arquivos_alterados": arquivos,
                                         "comandos_para_subir": comandos})),
           f"{arquivos} + {comandos} passou a exigir tester")
    ESTADO[0] = tempfile.mkdtemp(prefix="forge-require-tester-")
    ok(not _dev_e_stop(cerca(base | {"arquivos_alterados": [".forge/progress.md"]})),
       "entrega só de .forge/*.md passou a exigir tester")


@caso("(ck) R7 K12/K14: pendente diretório ou symlink quebrado bloqueia como estado corrompido")
def _ck():
    caminho = os.path.join(ESTADO[0], "pendente")
    os.mkdir(caminho)
    saida = bloqueio(roda(stop())[1])
    ok(saida and "estado de validação corrompido" in saida, f"diretório liberou: {saida!r}")
    ok("rm -r" in saida, f"não indicou rm -r para diretório: {saida!r}")
    os.rmdir(caminho)
    ok(not _stop_bloqueia(), "sem o estado o Stop devia liberar")
    os.symlink("/nonexistent/forge-r7", caminho)
    saida = bloqueio(roda(stop())[1])
    ok(saida and "estado de validação corrompido" in saida, f"symlink quebrado liberou: {saida!r}")
    ok(roda(stop(stop_hook_active=True))[1].strip() == "", "com stop_hook_active nunca em laço")
    os.unlink(caminho)
    ok(not _stop_bloqueia(), "depois de apagar o symlink o Stop devia liberar")


def aviso(out):
    """`systemMessage` ao usuário, só quando não há `decision`."""
    d = json.loads(out) if out.strip() else {}
    return None if "decision" in d else d.get("systemMessage")


@caso("(cl) turno encerra com entrega já cobrada: avisa o usuário uma vez, sem bloquear")
def _cl():
    roda(sub_stop(cerca(ENTREGA_UI)))
    ok(bloqueio(roda(stop())[1]), "o primeiro Stop devia bloquear")
    em_voo = [{"id": "t", "type": "subagent", "status": "running", "agent_type": "forge:tester"}]
    ok(roda(stop(stop_hook_active=True, background_tasks=em_voo))[1].strip() == "",
       "avisou com tester em voo")
    rc, out, _ = roda(stop(stop_hook_active=True))
    texto = aviso(out)
    ok(rc == 0 and texto and texto.startswith("Entrega sem validação do tester: "), f"{out!r}")
    ok("Card.tsx" in texto, f"aviso sem a entrega: {texto!r}")
    ok(roda(stop(stop_hook_active=True))[1].strip() == "", "avisou duas vezes")
    ok(roda(stop())[1].strip() == "", "avisou de novo no turno seguinte")
    ok(pendente(), "o aviso não pode limpar a pendência")


@caso("(cm) aviso sai no turno seguinte; reprovação zera; PASSOU limpa; tester marcado cala")
def _cm():
    roda(sub_stop(cerca(ENTREGA_UI)))
    roda(stop())
    ok(aviso(roda(stop())[1]), "Stop seguinte sem stop_hook_active devia avisar")
    roda(sub_stop(cerca(VEREDITO | {"veredito": "FALHOU"}), tipo="forge:tester", agent_id="t1"))
    ok(bloqueio(roda(stop())[1]), "reprovação devia reabrir a cobrança")
    roda(tester_lancado())
    ok(roda(stop(stop_hook_active=True))[1].strip() == "", "avisou com tester em andamento")
    roda(sub_stop(cerca(VEREDITO | {"veredito": "FALHOU", "recomendacao_para_dev": "x"}),
                  tipo="forge:tester", agent_id="t2"))
    roda(stop())
    ok(aviso(roda(stop(stop_hook_active=True))[1]), "nova reprovação devia zerar o aviso")
    roda(sub_stop(cerca(VEREDITO | {"veredito": "PASSOU"}), tipo="forge:tester", agent_id="t3"))
    ok(roda(stop(stop_hook_active=True))[1].strip() == "", "avisou depois do PASSOU")


@caso("(cn) exceção no SubagentStop não imprime bloqueio e sai 0; no Stop segue fechando")
def _cn():
    # surrogate solto no retorno estoura a assinatura (UnicodeEncodeError)
    retorno = ('{"status": "OK", "arquivos_alterados": ["src/A.tsx"], '
               '"comandos_para_subir": [], "resumo": "\\ud800"}')
    rc, out, _ = roda(sub_stop(retorno))
    ok(rc == 0 and out.strip() == "", f"SubagentStop imprimiu: rc={rc} {out!r}")
    with open(os.path.join(ESTADO[0], "pendente"), "w", encoding="utf-8") as fh:
        json.dump({"entregas": [{"arquivos": 5}]}, fh)
    razao = bloqueio(roda(stop())[1])
    ok(razao and "guarda falhou ao analisar" in razao, f"Stop não bloqueou: {razao!r}")


def main():
    falhas = 0
    for nome, fn in CASOS:
        ESTADO[0] = tempfile.mkdtemp(prefix="forge-require-tester-")
        try:
            fn()
        except Exception as e:
            falhas += 1
            print(f"FALHOU  {nome}\n        {type(e).__name__}: {e}")
        else:
            print(f"ok      {nome}")
        finally:
            shutil.rmtree(ESTADO[0], ignore_errors=True)
    total = len(CASOS)
    print(f"\n{total - falhas}/{total} casos passaram")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
