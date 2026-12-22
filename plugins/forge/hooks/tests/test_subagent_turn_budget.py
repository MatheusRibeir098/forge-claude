#!/usr/bin/env python3
"""Testes do subagent-turn-budget.sh — teto de chamadas por papel de subagente.

    python3 plugins/forge/hooks/tests/test_subagent_turn_budget.py

O runtime manda `agent_type` com o prefixo do plugin (`forge:dev`); o hook normaliza para o
papel. Cada caso usa um FORGE_STATE_DIR temporário e semeia o contador do agente direto no
arquivo (nome = agent_id), em vez de disparar dezenas de chamadas.
"""
import json, os, shutil, subprocess, sys, tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "subagent-turn-budget.sh")
casos = []


def caso(nome):
    def deco(fn):
        casos.append((nome, fn))
        return fn
    return deco


def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def _env(estado):
    env = dict(os.environ)
    for k in list(env):
        if k.startswith("FORGE_"):
            del env[k]
    env["FORGE_STATE_DIR"] = estado
    env["FORGE_RTK_BIN"] = "/nonexistent/rtk"  # sem rtk: o hook nunca reescreve comando
    return env


def roda(estado, evento, agent_type, contador=None, agent_id="agente1", tool="Read",
         command=None):
    """Roda o hook; semeia o contador se pedido. Devolve (returncode, hookSpecificOutput|None)."""
    if contador is not None:
        with open(os.path.join(estado, agent_id), "w") as f:
            f.write(str(contador))
    entrada = {"hook_event_name": evento, "tool_name": tool, "agent_id": agent_id,
               "agent_type": agent_type, "session_id": "s"}
    if command is not None:
        entrada["tool_input"] = {"command": command}
    r = subprocess.run(["bash", HOOK], input=json.dumps(entrada), capture_output=True,
                       text=True, env=_env(estado))
    saida = json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None
    return r.returncode, saida


class Estado:
    def __enter__(self):
        self.dir = tempfile.mkdtemp(prefix="forge-turns-test-")
        return self.dir

    def __exit__(self, *exc):
        shutil.rmtree(self.dir, ignore_errors=True)


def aviso(estado, agent_type, warn):
    """Aviso do teto: contador em warn-1, uma PostToolUse leva a warn."""
    _, out = roda(estado, "PostToolUse", agent_type, contador=warn - 1)
    return out["additionalContext"] if out else None


def ctx_cita(ctx, warn, cap):
    return ctx is not None and f"{warn} chamadas" in ctx and f"é {cap} " in ctx


@caso("forge:dev recebe o teto do dev (aviso 25, teto 35)")
def _():
    with Estado() as e:
        ctx = aviso(e, "forge:dev", 25)
        ok(ctx_cita(ctx, 25, 35), f"aviso inesperado: {ctx!r}")
        ok(aviso(e, "dev", 25) == ctx, "`dev` e `forge:dev` deveriam ser equivalentes")


@caso("forge:tester recebe o teto do tester (aviso 180, teto 250)")
def _():
    with Estado() as e:
        ctx = aviso(e, "forge:tester", 180)
        ok(ctx_cita(ctx, 180, 250), f"aviso inesperado: {ctx!r}")
        ok(aviso(e, "forge:tester", 45) is None, "tester não deveria avisar com 45")
        rc, out = roda(e, "PreToolUse", "forge:tester", contador=65)
        ok(out is None, f"tester com 65 chamadas não deveria ser negado: {out!r}")


@caso("aviso do tester: FALHOU se achou defeito, BLOQUEADO se não, sem PARCIAL")
def _():
    with Estado() as e:
        ctx = aviso(e, "forge:tester", 180)
        for trecho in ("FALHOU", "BLOQUEADO", "teto de turnos esgotado", "`falhas`",
                       "`evidencias`"):
            ok(trecho in ctx, f"aviso do tester sem {trecho!r}: {ctx!r}")
        ok("PARCIAL" not in ctx, f"tester não tem status PARCIAL: {ctx!r}")


@caso("aviso de dev, scout e genérico: PARCIAL; sem veredito do tester")
def _():
    with Estado() as e:
        for tipo, warn in (("forge:dev", 25), ("forge:scout", 28), ("general-purpose", 30)):
            ctx = aviso(e, tipo, warn)
            ok("PARCIAL" in ctx, f"{tipo}: aviso sem PARCIAL: {ctx!r}")
            ok("FALHOU" not in ctx and "BLOQUEADO" not in ctx,
               f"{tipo}: aviso não deveria falar de veredito: {ctx!r}")
        ok("apurou" in aviso(e, "forge:scout", 28), "scout deveria citar o que apurou")
        ok("proximo_briefing" in aviso(e, "forge:dev", 25), "dev deveria citar proximo_briefing")


@caso("forge:scout recebe o teto do scout (aviso 28, teto 40)")
def _():
    with Estado() as e:
        ctx = aviso(e, "forge:scout", 28)
        ok(ctx_cita(ctx, 28, 40), f"aviso inesperado: {ctx!r}")
        ok(aviso(e, "forge:scout", 25) is None, "scout não deveria avisar com 25")


@caso("general-purpose recebe o teto genérico (aviso 30, teto 40)")
def _():
    with Estado() as e:
        ctx = aviso(e, "general-purpose", 30)
        ok(ctx_cita(ctx, 30, 40), f"aviso inesperado: {ctx!r}")
        ok(aviso(e, "general-purpose", 25) is None, "genérico não deveria avisar com 25")


@caso("outro:dev (outro plugin) é genérico: sem aviso do dev com 25 chamadas, aviso em 30")
def _():
    with Estado() as e:
        ok(aviso(e, "outro:dev", 25) is None, "outro:dev não deveria receber o aviso do dev")
        ctx = aviso(e, "outro:dev", 30)
        ok(ctx_cita(ctx, 30, 40), f"aviso inesperado: {ctx!r}")


@caso("forge-visual:visual-dev mantém o teto visual e não vira `dev`")
def _():
    with Estado() as e:
        ctx = aviso(e, "forge-visual:visual-dev", 100)
        ok(ctx_cita(ctx, 100, 130), f"aviso inesperado: {ctx!r}")


def _nega_no_teto(e, tipo, cap):
    rc, out = roda(e, "PreToolUse", tipo, contador=cap - 1)
    ok(out is None, f"{tipo}: abaixo do teto não deveria negar")
    rc, out = roda(e, "PreToolUse", tipo, contador=cap)
    ok(out and out["permissionDecision"] == "deny", f"{tipo}: deveria negar no teto")
    razao = out["permissionDecisionReason"]
    for trecho in ("NÃO tente outras ferramentas", "só em texto", "agente NOVO"):
        ok(trecho in razao, f"{tipo}: mensagem sem {trecho!r}: {razao!r}")
    # retomada por SendMessage: contador continua no teto, mesma negação
    rc, out2 = roda(e, "PreToolUse", tipo)
    ok(out2 and out2["permissionDecisionReason"] == razao,
       f"{tipo}: retomada deveria repetir a mensagem")
    return razao


@caso("teto esgotado do dev: mensagem PARCIAL com feito, falta, arquivos e estado")
def _():
    with Estado() as e:
        razao = _nega_no_teto(e, "forge:dev", 35)
        for trecho in ("PARCIAL", "o que já foi feito", "o que falta", "arquivos", "estado"):
            ok(trecho in razao, f"dev: mensagem sem {trecho!r}: {razao!r}")


@caso("teto esgotado do tester: FALHOU se achou defeito, BLOQUEADO se não, sem PARCIAL")
def _():
    with Estado() as e:
        razao = _nega_no_teto(e, "forge:tester", 250)
        for trecho in ("FALHOU", "BLOQUEADO", "bloqueio.o_que_impediu", "teto de turnos esgotado",
                       "`evidencias`", "`falhas`", "defeito"):
            ok(trecho in razao, f"tester: mensagem sem {trecho!r}: {razao!r}")
        ok("PARCIAL" not in razao, f"tester não tem status PARCIAL: {razao!r}")


@caso("teto esgotado do scout: PARCIAL com o que apurou e o que ficou sem verificar")
def _():
    with Estado() as e:
        razao = _nega_no_teto(e, "forge:scout", 40)
        for trecho in ("o que você já apurou", "sem verificar"):
            ok(trecho in razao, f"scout: mensagem sem {trecho!r}: {razao!r}")
        ok("PARCIAL" in razao, f"scout deveria usar PARCIAL: {razao!r}")


@caso("teto esgotado de outros papéis: texto genérico PARCIAL")
def _():
    with Estado() as e:
        razao = _nega_no_teto(e, "general-purpose", 40)
        ok("PARCIAL" in razao, f"genérico deveria usar PARCIAL: {razao!r}")


@caso("sessão-raiz (sem agent_id) é ignorada")
def _():
    with Estado() as e:
        entrada = {"hook_event_name": "PreToolUse", "tool_name": "Read",
                   "agent_type": "forge:dev"}
        r = subprocess.run(["bash", HOOK], input=json.dumps(entrada), capture_output=True,
                           text=True, env=_env(e))
        ok(r.returncode == 0 and not r.stdout.strip(), f"deveria ficar calado: {r.stdout!r}")


def _roda_raw(estado, entrada, rtk=None):
    env = _env(estado)
    if rtk:
        env["FORGE_RTK_BIN"] = rtk
    return subprocess.run(["bash", HOOK], input=json.dumps(entrada), capture_output=True,
                          text=True, env=env)


@caso("sessão-raiz não delega o Bash ao rtk (quem cuida é o rtk-root.sh)")
def _():
    with Estado() as e:
        fake = os.path.join(e, "fake-rtk")
        with open(fake, "w") as f:
            f.write("#!/usr/bin/env bash\necho RTK-CHAMADO\n")
        os.chmod(fake, 0o755)
        base = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                "tool_input": {"command": "git status"}, "session_id": "s"}
        raiz = _roda_raw(e, base, rtk=fake)
        ok(raiz.returncode == 0 and not raiz.stdout.strip(),
           f"raiz não deveria chamar o rtk: {raiz.stdout!r}")
        sub = _roda_raw(e, dict(base, agent_id="agente1", agent_type="forge:dev"), rtk=fake)
        ok("RTK-CHAMADO" in sub.stdout, f"controle: subagente deveria delegar: {sub.stdout!r}")


@caso("MCP conta para dev, tester e scout (com ou sem forge:) e é ignorado nos demais")
def _():
    with Estado() as e:
        for tipo, warn, cap in (("forge:tester", 180, 250), ("tester", 180, 250),
                                ("forge:dev", 25, 35), ("dev", 25, 35),
                                ("forge:scout", 28, 40), ("scout", 28, 40)):
            _, out = roda(e, "PostToolUse", tipo, contador=warn - 1, tool="mcp__x__y")
            ok(out and ctx_cita(out["additionalContext"], warn, cap),
               f"{tipo}: MCP deveria contar e avisar em {warn}: {out!r}")
        _, out = roda(e, "PreToolUse", "forge:tester", contador=250, tool="mcp__x__y")
        ok(out and out["permissionDecision"] == "deny", "tester no teto: MCP deveria ser negado")
        for tipo in ("general-purpose", "outro:dev", "outro:tester", "forge-visual:visual-dev"):
            _, out = roda(e, "PostToolUse", tipo, contador=29, tool="mcp__x__y")
            ok(out is None, f"{tipo}: MCP deveria ser ignorado: {out!r}")
            with open(os.path.join(e, "agente1")) as f:
                ok(f.read() == "29", f"{tipo}: contador não deveria mudar")
            _, out = roda(e, "PreToolUse", tipo, contador=999, tool="mcp__x__y")
            ok(out is None, f"{tipo}: MCP não deveria ser negado no teto: {out!r}")
        _, out = roda(e, "PostToolUse", "general-purpose", contador=29, tool="Read")
        ok(out and ctx_cita(out["additionalContext"], 30, 40),
           "genérico continua contando ferramentas nativas")


PLUGIN_HOOKS = os.path.join(os.path.dirname(HOOK), "hooks.json")
# Ferramentas que o matcher antigo (Bash|Read|Edit|Write|Glob|Grep|WebSearch|WebFetch|mcp__.*)
# deixava de fora: o agente no teto escapava por elas (TB31-TB40 do ataque T2).
FERRAMENTAS_FORA_DO_MATCHER_ANTIGO = ("Skill", "Workflow", "SendMessage", "NotebookEdit",
                                      "Monitor", "TaskOutput", "TodoWrite", "Agent",
                                      "ToolSearch")


def _hooks():
    with open(PLUGIN_HOOKS) as f:
        return json.load(f)["hooks"]


def _matcher_cobre(evento, ferramenta, script):
    import re
    for grupo in _hooks().get(evento, []):
        if script in json.dumps(grupo["hooks"]) and re.fullmatch(grupo.get("matcher") or ".*",
                                                                 ferramenta):
            return True
    return False


@caso("teto nega TODA ferramenta, inclusive Skill, Workflow, SendMessage, TodoWrite, Agent")
def _():
    with Estado() as e:
        for tipo, cap in (("forge:tester", 250), ("forge:dev", 35), ("forge:scout", 40)):
            for ferramenta in FERRAMENTAS_FORA_DO_MATCHER_ANTIGO:
                _, out = roda(e, "PreToolUse", tipo, contador=cap, tool=ferramenta)
                ok(out and out["permissionDecision"] == "deny",
                   f"{tipo} no teto deveria ter {ferramenta} negada: {out!r}")
                ok(_matcher_cobre("PreToolUse", ferramenta, "subagent-turn-budget.sh"),
                   f"matcher do PreToolUse não cobre {ferramenta}")


@caso("PostToolUse conta toda ferramenta e hooks.json a registra com matcher que as cobre")
def _():
    with Estado() as e:
        for ferramenta in FERRAMENTAS_FORA_DO_MATCHER_ANTIGO:
            _, out = roda(e, "PostToolUse", "forge:dev", contador=24, tool=ferramenta)
            ok(out and ctx_cita(out["additionalContext"], 25, 35),
               f"{ferramenta} deveria contar e avisar em 25: {out!r}")
            ok(_matcher_cobre("PostToolUse", ferramenta, "subagent-turn-budget.sh"),
               f"matcher do PostToolUse não cobre {ferramenta}")


@caso("PostToolUseFailure conta a chamada que falhou e devolve o aviso com o evento certo")
def _():
    with Estado() as e:
        _, out = roda(e, "PostToolUseFailure", "forge:dev", contador=24, tool="Bash")
        ok(out and out["hookEventName"] == "PostToolUseFailure", f"aviso inesperado: {out!r}")
        ok(ctx_cita(out["additionalContext"], 25, 35), f"aviso inesperado: {out!r}")
        with open(os.path.join(e, "agente1")) as f:
            ok(f.read() == "25", "a falha deveria ter somado 1 ao contador")
        ok(_matcher_cobre("PostToolUseFailure", "Bash", "subagent-turn-budget.sh"),
           "hooks.json deveria registrar PostToolUseFailure no turn-budget")


@caso("48 PostToolUse paralelos do mesmo agente contam exatamente 48 (TB44)")
def _():
    from concurrent.futures import ThreadPoolExecutor
    with Estado() as e:
        entrada = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "agent_id": "R1",
                   "agent_type": "forge:tester", "session_id": "s"}
        with ThreadPoolExecutor(32) as pool:
            list(pool.map(lambda _: _roda_raw(e, entrada), range(48)))
        with open(os.path.join(e, "R1")) as f:
            ok(f.read() == "48", "contagem paralela perdeu chamadas")


@caso("sessão-raiz sai sem rodar Python, em qualquer ferramenta")
def _():
    with Estado() as e:
        for ferramenta in ("Skill", "TodoWrite", "Bash", "Agent"):
            r = _roda_raw(e, {"hook_event_name": "PreToolUse", "tool_name": ferramenta,
                              "tool_input": {}, "session_id": "s"})
            ok(r.returncode == 0 and not r.stdout.strip(), f"raiz/{ferramenta}: {r.stdout!r}")
        ok(not os.listdir(e), "a raiz não deveria criar estado")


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
