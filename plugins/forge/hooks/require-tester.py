#!/usr/bin/env python3
"""Obrigação do `tester` depois de cada `dev`: decide se a entrega precisa de validação, em que
modo, e não deixa o orquestrador encerrar o turno com entrega sem `tester`.

TRÊS EVENTOS, UM ESTADO POR SESSÃO (o script despacha por `hook_event_name`)
Na CLI 2.1.331 todo `Agent` lançado pela raiz é ASSÍNCRONO: o `PostToolUse(Agent)` dispara no
lançamento com `tool_response` = {"isAsync": true, "status": "async_launched"} e o retorno chega
depois, como notificação. Por isso a decisão saiu do `PostToolUse` e foi para o `SubagentStop`:
  SubagentStop — dispara em QUALQUER profundidade (Workflow, agente aninhado), com `agent_id`,
      `agent_type`, `last_assistant_message` e `agent_transcript_path`. `dev`: classifica o
      retorno e anota a entrega pendente. `tester`: aplica o veredito. NUNCA imprime nada:
      saída de SubagentStop manteria o SUBAGENTE rodando (doc oficial), não fala com a raiz.
      Repete para o mesmo `agent_id` quando o agente é retomado (ex.: depois de esperar um
      filho, ou o reteste por SendMessage) — daí a deduplicação por `agent_id` + assinatura
      do contrato: retorno repetido não muda nada, retorno NOVO do mesmo agente vale.
  PostToolUse(Agent) na raiz — `async_launched` de `tester` marca "tester em andamento".
  PostToolUse(SendMessage) na raiz — mensagem a um `tester` já conhecido (reteste) também
      marca "tester em andamento"; o veredito dele chega no SubagentStop do mesmo `agent_id`.
      `completed` (CLIs antigas, lançamento síncrono, verificado na 2.1.272 com as fixtures
      `posttooluse-agent-completed*`) segue como antes: classifica, anota pelo MESMO estado e
      injeta o lembrete com `additionalContext`.
  Stop (raiz) — com entrega pendente ainda não cobrada, sem `tester` em andamento e sem
      subagente do Forge em voo, devolve {"decision": "block", "reason": ...}: o orquestrador
      despacha o `tester` ou explica ao usuário por que não. Com `stop_hook_active` libera
      sempre (nunca entra em laço) e cada entrega é cobrada UMA vez (o campo `cobrado`), para
      a guarda não virar ladainha a cada turno depois de o usuário ter decidido. Se o turno
      termina com entrega já cobrada e ainda pendente (inclusive com `stop_hook_active`), o
      usuário é avisado UMA vez por entrega (campo `avisado`) com `systemMessage`, sem
      `decision`; nada é avisado com `tester` ou subagente em voo. PASSOU limpa a entrega e
      reprovação zera `cobrado` e `avisado`.
Falha interna do hook: no SubagentStop só vai para o stderr (exit 0, nunca bloqueia o
subagente); no Stop e no PostToolUse bloqueia.
O retorno do `dev` vem tipicamente dentro de uma cerca ```json com texto solto em volta; o
parser abaixo tolera cerca e prosa. Agente de workflow (`forge:executar-lote`, `forge:investigar`)
roda com `schema` e entrega o retorno pela ferramenta `StructuredOutput`: sem contrato no texto,
o SubagentStop usa o último `StructuredOutput` do `agent_transcript_path` (o texto tem prioridade).
Para o `tester`, a precedência é JSON da mensagem final > `StructuredOutput` da rodada ATUAL >
linha `Veredito: X` em prosa. A prosa só vale no início da linha, fora de cerca de código e de
citação `>`, e nunca vence um JSON com a chave `veredito` que não leu como veredito válido.
Papel (`dev`/`tester`) só do próprio Forge: regra em `lib/papeis.py`.

POR QUE ISSO IMPORTA — o custo do palpite pela entrada
Decidir por uma lista de palavras genéricas (`dashboard`, `layout`, `tela`, `botão`,
`rota`…) dispararia o lembrete mesmo em projetos sem UI nenhuma (um servidor MCP, um
compilador), e um regex de "API" casaria `src/adapters/foo.ts` dentro de `mcp-server/` só
porque a string contém "server". O lembrete viraria ruído e passaria a ser ignorado TAMBÉM
quando fosse legítimo. Um lembrete que mente é pior que nenhum.

Por isso só existe um sinal e ele é factual: a lista `arquivos_alterados` que o próprio `dev`
devolveu, mais os `comandos_para_subir`. Três saídas:
  browser  — há arquivo renderizável (.tsx .jsx .vue .svelte .html .css .scss .astro) E há
             comando para subir. É o ÚNICO caso em que se fala em print.
  contrato — superfície externa verificável sem navegador: caminho que indica servidor /
             handler / tool MCP / rota / API / schema / migration, `.yaml`/`.yml` aplicado,
             ou comandos para subir sem nada renderizável.
  silêncio — refactor puro, teste, documentação, config de build, tipos. E também
             `status: "BLOQUEADO"` (não há entrega para validar).

Casamento por FRONTEIRA de caminho, nunca por substring: o caminho é quebrado em tokens
(`/ - _ .`) e comparado a um conjunto fechado. Assim `mcp-server`, `mcp_server`,
`server.test.ts` e `vite.config.ts` não disparam `browser` — teste e config de build são
descartados antes de qualquer classificação, e "renderizável" é decidido pela EXTENSÃO final,
não por palavra no meio do nome.

Se o `dev` não seguir o contrato JSON, cai para a heurística pelo briefing — mas só por nome
de arquivo com extensão renderizável, sem a lista de palavras genéricas que geraria ruído. O
texto injetado avisa que foi fallback.

ORDEM DOS EVENTOS E OS TRÊS VEREDITOS DO TESTER
Cada entrega pendente é {agent_id, modo, arquivos, resumo, cobrado}, uma por `dev`:
  - retorno do `dev` que exige validação -> anota a entrega (reabre, mesmo após um PASSOU);
  - `tester` PASSOU    -> remove as entregas registradas ANTES da rodada dele que o briefing
                          do `tester` CITA: pelo caminho do arquivo (até os dois últimos
                          segmentos) ou, havendo mais de uma pendente, por uma palavra da
                          tarefa (do `resumo` ou do nome do arquivo) que só aquela entrega tem.
                          Citação limpa a TAREFA inteira do arquivo citado. Tarefa = entregas
                          agrupadas por arquivos SOBREPOSTOS, com fecho transitivo (A-B e B-C
                          = uma só; retry D1->D2 que muda a lista de arquivos). Sem citação:
                          com UMA tarefa pendente cobre-a inteira; com 2 ou mais tarefas
                          disjuntas (nenhum arquivo em comum) o PASSOU é AMBÍGUO, nenhuma entrega sai e o Stop bloqueia
                          ("PASSOU ambíguo"). PASSOU sem nenhum `tool_use` na rodada não vale,
                          já na 1ª rodada (só a rodada DESCONHECIDA, sem transcript, é
                          tolerada). O início da
                          rodada sai de uma lista FECHADA do transcript: a 1ª mensagem (o
                          briefing) e o reteste do coordenador que chega com o agente parado;
                          o resto que o runtime grava como `role=user` no meio da rodada não
                          conta. Sem hora legível da rodada, vale o conjunto todo;
  - `tester` FALHOU    -> mantém e anota o resumo das falhas: devolver ao `dev` e revalidar;
  - `tester` BLOQUEADO -> mantém e anota o motivo: NÃO é aprovação; resolver o ambiente ou
                          perguntar ao usuário, nunca seguir adiante.

ESTADO CORROMPIDO: arquivo `pendente` ilegível, vazio ou fora do formato (objeto com lista
`entregas`) NÃO vira "sem pendência": o Stop bloqueia citando o caminho para apagar à mão, e as
escritas de estado são atômicas (temporário + `os.replace`) para não produzir esse arquivo.

Saída silenciosa (exit 0) em qualquer payload ilegível (salvo o estado corrompido acima): um hook nunca atrapalha o trabalho.
No `PostToolUse` e no `Stop` só a sessão-raiz orquestra, daí a guarda `agent_id`.
"""
import collections
import contextlib
import datetime
import hashlib
import itertools
import json
import math
import os
import pathlib
import re
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:  # Windows: sem trava, o estado só perde a garantia contra corrida
    fcntl = None

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from papeis import eh_tester_do_forge, papel_do_forge  # noqa: E402

# --- classificação de caminho ------------------------------------------------------------

EXT_RENDERIZAVEL = (".tsx", ".jsx", ".vue", ".svelte", ".html", ".css", ".scss", ".astro")
EXT_DOC = (".md", ".mdx", ".rst", ".adoc", ".txt")

# teste: diretório de teste, prefixo test_ (Python) ou sufixo .test./.spec.
RE_TESTE = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec|specs|e2e|cypress|playwright)/"
    r"|(?:^|/)test_[^/]+$"
    r"|[._-](?:test|spec)\.[A-Za-z0-9]+$"
    r"|\.stories\.[A-Za-z0-9]+$",
    re.I,
)

# config de build / tooling / lockfile / CI — nunca é entrega validável
RE_BUILD = re.compile(
    r"(?:^|/)\.github/"
    r"|(?:^|/)(?:"
    r"(?:vite|vitest|webpack|rollup|jest|tailwind|postcss|babel|next|nuxt|svelte|astro"
    r"|esbuild|tsup|karma|cypress|playwright)\.config\.[cm]?[jt]s"
    r"|eslint\.config\.[cm]?[jt]s|\.eslintrc[\w.-]*|\.prettierrc[\w.-]*"
    r"|tsconfig(?:\.[\w-]+)?\.json|jsconfig\.json"
    r"|package(?:-lock)?\.json|pnpm-lock\.yaml|yarn\.lock|poetry\.lock|uv\.lock"
    r"|pyproject\.toml|setup\.(?:py|cfg)|requirements[\w.-]*\.txt"
    r"|Makefile|\.gitignore|\.editorconfig|\.npmrc|\.nvmrc"
    r")$",
    re.I,
)

# manifesto/config que muda como a aplicação sobe: com comando de subida, é entrega
RE_MANIFESTO = re.compile(
    r"(?:^|/)(?:package\.json|pyproject\.toml|setup\.(?:py|cfg)|requirements[\w.-]*\.txt|Makefile"
    r"|(?:vite|webpack|rollup|next|nuxt|svelte|astro|esbuild|tsup)\.config\.[cm]?[jt]s)$",
    re.I,
)

# tipos puros — não têm comportamento para validar
RE_TIPOS = re.compile(r"\.d\.ts$|(?:^|/)types?/|(?:^|/)types?\.[cm]?[jt]s$", re.I)

# tokens de superfície externa; comparados contra o caminho quebrado em fronteiras
TOKENS_CONTRATO = frozenset({
    "server", "servers", "handler", "handlers", "route", "routes", "router", "routers",
    "api", "apis", "endpoint", "endpoints", "controller", "controllers", "middleware",
    "mcp", "tool", "tools", "resolver", "resolvers", "graphql", "rest", "rpc", "grpc",
    "schema", "schemas", "migration", "migrations", "migrate", "seed", "seeds",
    "lambda", "lambdas", "webhook", "webhooks", "cli", "daemon", "worker", "workers",
})

RE_SEPARADOR = re.compile(r"[^A-Za-z0-9]+")


def _tokens(caminho: str) -> set:
    return {t for t in RE_SEPARADOR.split(caminho.lower()) if t}


def _descartavel(caminho: str) -> bool:
    """Teste, documentação, config de build ou tipo puro: não há superfície para validar."""
    c = caminho.strip().replace("\\", "/")
    if not c:
        return True
    if RE_TESTE.search(c) or RE_BUILD.search(c) or RE_TIPOS.search(c):
        return True
    return c.lower().endswith(EXT_DOC)


def _manifesto(caminho: str) -> bool:
    return bool(RE_MANIFESTO.search(caminho.strip().replace("\\", "/")))


def _renderizavel(caminho: str) -> bool:
    """Decidido pela EXTENSÃO final — `mcp-server`/`server.test.ts` nunca entram aqui."""
    return caminho.strip().replace("\\", "/").lower().endswith(EXT_RENDERIZAVEL)


def _superficie_externa(caminho: str) -> bool:
    c = caminho.strip().replace("\\", "/")
    if c.lower().endswith((".yaml", ".yml")):
        return True  # config aplicada (dashboard, pipeline, manifesto)
    return bool(_tokens(c) & TOKENS_CONTRATO)


# --- extração do retorno do dev ----------------------------------------------------------

RE_CERCA = re.compile(r"```[A-Za-z0-9_-]*[ \t]*\r?\n(.*?)```", re.S)


def _objetos_balanceados(texto: str):
    """Todo `{...}` de chaves balanceadas, respeitando string e escape."""
    i, n = 0, len(texto)
    while i < n:
        if texto[i] != "{":
            i += 1
            continue
        prof, em_string, escape, j = 0, False, False, i
        while j < n:
            c = texto[j]
            if em_string:
                if escape:
                    escape = False
                elif c == "\\":
                    escape = True
                elif c == '"':
                    em_string = False
            elif c == '"':
                em_string = True
            elif c == "{":
                prof += 1
            elif c == "}":
                prof -= 1
                if prof == 0:
                    yield texto[i:j + 1]
                    break
            j += 1
        i = j + 1


def _candidatos(texto: str):
    for m in RE_CERCA.finditer(texto):
        yield m.group(1)
    for bruto in _objetos_balanceados(texto):
        yield bruto


def _retorno_do_dev(texto: str):
    """O objeto que se pareça com o contrato do `dev`; None se ele não o seguiu. O retorno
    estruturado fecha a resposta: com vários blocos válidos (um exemplo vazio antes do real),
    vale o ÚLTIMO que traga `status`; sem nenhum, o primeiro que traga `arquivos_alterados`."""
    reserva, primeiro, ultimo_com_status = None, None, None
    for bruto in _candidatos(texto):
        try:
            obj = json.loads(bruto)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if "arquivos_alterados" in obj:
            primeiro = primeiro or obj
            if "status" in obj:
                ultimo_com_status = obj
            continue
        if reserva is None and "status" in obj and "comandos_para_subir" in obj:
            reserva = obj
        elif reserva is None and str(obj.get("status") or "").upper() == "BLOQUEADO":
            reserva = obj
    return ultimo_com_status or primeiro or reserva


def _texto_do_retorno(resp: dict) -> str:
    partes = []
    for bloco in resp.get("content") or []:
        if isinstance(bloco, dict) and isinstance(bloco.get("text"), str):
            partes.append(bloco["text"])
        elif isinstance(bloco, str):
            partes.append(bloco)
    return "\n".join(partes)


def _lista_de_strings(valor) -> list:
    saida = []
    if isinstance(valor, str):
        valor = [valor]  # um caminho só, sem lista: continua sendo a entrega
    for item in valor if isinstance(valor, list) else []:
        if isinstance(item, str):
            texto = item.strip()
        elif isinstance(item, dict):
            texto = str(item.get("path") or item.get("arquivo") or item.get("file") or "").strip()
        else:
            texto = ""
        if texto:
            saida.append(texto)
    return saida


# --- estado: as entregas sem validação, por sessão ----------------------------------------
# Mesmo esquema do `delega-varredura.py` e do `subagent-turn-budget.sh`: `FORGE_STATE_DIR`
# explícito > `XDG_RUNTIME_DIR` > `TMPDIR` > `/tmp`, sob `forge/validacao/<session_id>`.
# Agentes aninhados mantêm o `session_id` da raiz, então o estado é um só em qualquer
# profundidade. Arquivos:
#   pendente            {"entregas": [...], "ultimo_veredito": {...}}; existe só com entrega
#   vistos.json         {"<papel>:<agent_id>": assinatura} — dedup do SubagentStop repetido;
#                       `tester:<id ou nome>` também diz quais destinos de SendMessage são tester
#   tester-em-andamento marcado no lançamento assíncrono do `tester`, com validade
#   .trava              flock: dois `dev` em paralelo terminam juntos

RE_SESSAO_INVALIDA = re.compile(r"[^A-Za-z0-9_-]")
ARQUIVO_PENDENTE = "pendente"
ARQUIVO_VISTOS = "vistos.json"
ARQUIVO_TESTER = "tester-em-andamento"
ARQUIVO_TRAVA = ".trava"
IDADE_MAXIMA_S = 24 * 3600
IDADE_TESTER_S = 2 * 3600  # tester que morreu sem SubagentStop não cala a guarda para sempre
TETO_ENTREGAS = 100
TETO_VISTOS = 200
VEREDITOS = ("PASSOU", "FALHOU", "BLOQUEADO")
SEM_CONTRATO = "sem-contrato"
NOME_SAIDA_ESTRUTURADA = "StructuredOutput"

Decisao = collections.namedtuple("Decisao", "modo texto arquivos resumo")


def _diretorio_de_estado(session_id) -> pathlib.Path:
    explicito = os.environ.get("FORGE_STATE_DIR")
    if explicito:
        return pathlib.Path(explicito)
    base = os.environ.get("XDG_RUNTIME_DIR") or os.environ.get("TMPDIR") or "/tmp"
    sessao = RE_SESSAO_INVALIDA.sub("", session_id)[:120] if isinstance(session_id, str) else ""
    corpo = pathlib.Path(base) / "forge" / "validacao"
    return corpo / sessao if sessao else corpo


def _limpar_antigos(pasta: pathlib.Path) -> None:
    limite = time.time() - IDADE_MAXIMA_S
    for item in pasta.iterdir():
        try:
            if item.name != ARQUIVO_TRAVA and item.is_file() and item.stat().st_mtime < limite:
                item.unlink()
        except OSError:
            continue


def _ler_json(caminho: pathlib.Path) -> dict:
    try:
        valor = json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return valor if isinstance(valor, dict) else {}


def _gravar_atomico(caminho: pathlib.Path, texto: str) -> None:
    """Escreve num temporário da MESMA pasta e troca com `os.replace`: leitor nunca vê arquivo
    pela metade, e uma queda no meio da escrita não trunca o estado."""
    descritor, temporario = tempfile.mkstemp(dir=caminho.parent, prefix=f".{caminho.name}.",
                                             suffix=".tmp")
    try:
        with os.fdopen(descritor, "w", encoding="utf-8") as fh:
            fh.write(texto)
        os.replace(temporario, caminho)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporario)
        raise


def _gravar_json(caminho: pathlib.Path, valor: dict) -> None:
    _gravar_atomico(caminho, json.dumps(valor, ensure_ascii=False))


def _ler_pendente(caminho: pathlib.Path):
    """`(dados, corrompido)`. Sem o arquivo, não há entrega e nada está corrompido. Com ele
    ilegível, vazio, que não seja um objeto ou sem a lista `entregas`, o estado NÃO é confiável:
    tratar como "sem pendência" liberaria o Stop em silêncio."""
    try:
        texto = caminho.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, caminho.is_symlink()  # symlink quebrado: o estado existe e está ilegível
    except (OSError, UnicodeDecodeError):
        return {}, True
    try:
        dados = json.loads(texto)
    except ValueError:
        return {}, True
    entregas = dados.get("entregas") if isinstance(dados, dict) else None
    if not isinstance(entregas, list) or not all(isinstance(e, dict) for e in entregas):
        return {}, True
    return dados, False


class _Estado:
    """Entregas pendentes, último veredito e assinaturas já vistas de uma sessão."""

    def __init__(self, pasta: pathlib.Path):
        self.pasta = pasta
        dados, self.corrompido = _ler_pendente(pasta / ARQUIVO_PENDENTE)
        self.entregas = [e for e in dados.get("entregas") or [] if isinstance(e, dict)]
        veredito = dados.get("ultimo_veredito")
        self.ultimo_veredito = veredito if isinstance(veredito, dict) else None
        self.vistos = _ler_json(pasta / ARQUIVO_VISTOS)

    def trocar_entrega(self, agent_id: str, decisao) -> None:
        """A entrega de um `agent_id` é sempre a do último retorno dele (agente retomado)."""
        if agent_id:
            self.entregas = [e for e in self.entregas if e.get("agent_id") != agent_id]
        if decisao is not None:
            self.entregas.append({"agent_id": agent_id, "modo": decisao.modo,
                                  "arquivos": decisao.arquivos[:20],
                                  "resumo": decisao.resumo, "cobrado": False,
                                  "registrada_em": time.time()})

    def remover(self, removidas: list) -> None:
        self.entregas = [e for e in self.entregas if e not in removidas]

    def gravar(self) -> None:
        try:
            if self.corrompido:
                pass  # não cura em silêncio: o Stop segue bloqueando até o usuário apagar o arquivo
            elif self.entregas:
                _gravar_json(self.pasta / ARQUIVO_PENDENTE, {
                    "entregas": self.entregas[-TETO_ENTREGAS:],
                    "ultimo_veredito": self.ultimo_veredito})
            else:
                (self.pasta / ARQUIVO_PENDENTE).unlink(missing_ok=True)
            _gravar_json(self.pasta / ARQUIVO_VISTOS,
                         dict(list(self.vistos.items())[-TETO_VISTOS:]))
        except OSError:
            return


@contextlib.contextmanager
def _estado_travado(pasta: pathlib.Path):
    """Lê sob trava exclusiva e regrava ao sair. Falha de disco nunca atrapalha: sem estado o
    hook só perde a memória."""
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        _limpar_antigos(pasta)
        trava = open(pasta / ARQUIVO_TRAVA, "a", encoding="utf-8")
    except OSError:
        yield _Estado(pasta)
        return
    with trava:
        if fcntl is not None:
            fcntl.flock(trava.fileno(), fcntl.LOCK_EX)
        estado = _Estado(pasta)
        yield estado
        estado.gravar()


def _marcar_tester_em_andamento(pasta: pathlib.Path) -> None:
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        _gravar_atomico(pasta / ARQUIVO_TESTER, str(time.time()))
    except OSError:
        return


def _limpar_tester_em_andamento(pasta: pathlib.Path) -> None:
    try:
        (pasta / ARQUIVO_TESTER).unlink(missing_ok=True)
    except OSError:
        return


def _tester_marcado(pasta: pathlib.Path) -> bool:
    try:
        return time.time() - (pasta / ARQUIVO_TESTER).stat().st_mtime < IDADE_TESTER_S
    except OSError:
        return False


def _subagente_do_forge_em_voo(background_tasks) -> bool:
    """`dev`/`tester` ainda rodando: a raiz acorda de novo quando ele terminar, e o próximo
    Stop reavalia. Cobrar agora seria cobrar retrato intermediário."""
    for tarefa in background_tasks if isinstance(background_tasks, list) else []:
        if isinstance(tarefa, dict) and _papel_do_agente(tarefa.get("agent_type")) in (
                "dev", "tester"):
            return True
    return False


def _assinatura(retorno) -> str:
    if not isinstance(retorno, dict):
        return SEM_CONTRATO
    canonico = json.dumps(retorno, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(canonico.encode("utf-8")).hexdigest()[:16]


def _registrar_dev(pasta: pathlib.Path, agent_id: str, retorno, decisao) -> None:
    """Anota (ou troca) a entrega do `agent_id`. Repetição da mesma assinatura não muda nada,
    e retorno fora do contrato nunca rebaixa um agente que já devolveu contrato."""
    chave = f"dev:{agent_id}"
    assinatura = _assinatura(retorno)
    with _estado_travado(pasta) as estado:
        anterior = estado.vistos.get(chave) if agent_id else None
        if anterior == assinatura or (assinatura == SEM_CONTRATO and anterior is not None):
            return
        if agent_id:
            estado.vistos[chave] = assinatura
        estado.trocar_entrega(agent_id, decisao)


def _citado(arquivo: str, briefing: str) -> bool:
    """Até os dois últimos segmentos do caminho: o briefing do `tester` raramente repete a
    raiz que o `dev` usou, e só o nome (`index.ts`) casaria demais."""
    sufixo = "/".join(arquivo.replace("\\", "/").split("/")[-2:])
    return bool(sufixo) and sufixo in briefing


def _registrada_em(entrega: dict) -> float:
    """Hora em que a entrega foi anotada. Ilegível (ausente, texto, lista, negativa, NaN) vale
    +inf: entrega sem hora confiável nunca é dada como vista por rodada nenhuma."""
    valor = entrega.get("registrada_em")
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return math.inf
    return float(valor) if 0 <= valor < math.inf else math.inf


def _caminho_normal(caminho: str) -> str:
    normal = caminho.strip().replace("\\", "/")
    return normal[2:] if normal.startswith("./") else normal


def _caminhos(entrega: dict) -> set:
    arquivos = entrega.get("arquivos")
    if not isinstance(arquivos, list):
        return set()
    return {_caminho_normal(a) for a in arquivos if isinstance(a, str) and a.strip()}


def _sobrepoe(uns: set, outros: set) -> bool:
    """Mesmo arquivo, inclusive um caminho absoluto e outro relativo (sufixo em fronteira `/`)."""
    return any(a == b or a.endswith("/" + b) or b.endswith("/" + a)
               for a in uns for b in outros)


def _tarefas(entregas: list) -> list:
    """Agrupa as entregas em tarefas por sobreposição de arquivos, com fecho transitivo: A e B
    dividem um arquivo, B e C também, então A, B e C são uma tarefa só (retry D1->D2 que mexe
    em mais ou menos arquivos). Entrega sem lista de arquivos não tem com o que comparar e
    fica sozinha. Preserva a ordem de registro, dentro de cada grupo e entre eles."""
    grupos = []
    for entrega in entregas:
        arquivos = _caminhos(entrega)
        ligados = [g for g in grupos if arquivos and _sobrepoe(arquivos, g["arquivos"])]
        novo = {"arquivos": set(arquivos), "entregas": [entrega]}
        for grupo in ligados:
            novo["arquivos"] |= grupo["arquivos"]
            novo["entregas"] = grupo["entregas"] + novo["entregas"]
            grupos.remove(grupo)
        grupos.append(novo)
    ordem = {id(e): i for i, e in enumerate(entregas)}
    return [sorted(g["entregas"], key=lambda e: ordem[id(e)]) for g in grupos]


RE_PALAVRA = re.compile(r"[a-z0-9]{4,}")
PALAVRAS_GENERICAS = frozenset({
    "para", "com", "sem", "uma", "como", "that", "this", "with", "from", "into", "nova", "novo",
    "novos", "novas", "feito", "feita", "fazer", "criar", "criei", "corrige", "corrigir",
    "ajuste", "ajustar", "adiciona", "adicionar", "implementa", "implementar", "implementei",
    "index", "main", "util", "utils", "test", "tests", "spec", "src", "lib", "app", "code",
    "tarefa", "tarefas", "task", "tasks", "valide", "validar", "validado", "entrega"})


def _termos(entrega: dict) -> set:
    """Palavras que identificam a tarefa da entrega: as do `resumo` e o nome (sem extensão) de
    cada arquivo, em minúsculas e sem as genéricas demais para apontar uma tarefa."""
    nomes = [a.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
             for a in entrega.get("arquivos") or [] if isinstance(a, str)]
    texto = " ".join([str(entrega.get("resumo") or "")] + nomes).lower()
    return set(RE_PALAVRA.findall(texto)) - PALAVRAS_GENERICAS


def _citada_por_tarefa(entrega: dict, outras: list, briefing: str) -> bool:
    """O briefing usa uma palavra da tarefa (resumo ou nome de arquivo) que só esta entrega
    tem: palavra que duas entregas pendentes compartilham não aponta nenhuma."""
    dos_outros = set().union(*(_termos(o) for o in outras)) if outras else set()
    return bool((_termos(entrega) - dos_outros) & set(RE_PALAVRA.findall(briefing.lower())))


def _citadas(entregas: list, briefing: str) -> list:
    """Citação = o caminho (até os dois últimos segmentos) ou, havendo mais de uma entrega
    pendente, uma palavra exclusiva do `resumo`/nome de arquivo dela."""
    saida = []
    for e in entregas:
        outras = [o for o in entregas if o is not e]
        if (any(_citado(a, briefing) for a in e.get("arquivos") or [])
                or (outras and _citada_por_tarefa(e, outras, briefing))):
            saida.append(e)
    return saida


def _entregas_cobertas(entregas: list, briefing: str, inicio_da_rodada):
    """`(cobertas, ambiguo)`. As citadas no briefing; sem citação, com UMA entrega pendente
    (ou várias que formam UMA tarefa: arquivos sobrepostos com fecho transitivo, o retry com
    `dev` novo, D1 falhou e D2 corrigiu) cobre-as. Citação limpa a tarefa inteira que contém o
    arquivo citado. Sem citação e com mais de uma tarefa pendente o PASSOU é AMBÍGUO: não
    se sabe qual o `tester` validou e `ambiguo` é True. Só contam as registradas antes da
    rodada do `tester`: correção feita DEPOIS de ela começar não foi vista por ele, mesmo no
    arquivo citado. Sem hora legível da rodada, vale o conjunto todo."""
    vistas = entregas if inicio_da_rodada is None else [
        e for e in entregas if _registrada_em(e) <= inicio_da_rodada]
    todas_citadas = _citadas(entregas, briefing)
    tarefas = _tarefas(vistas)
    if todas_citadas:
        citadas = [e for e in todas_citadas if e in vistas]
        return [e for g in tarefas if any(e in citadas for e in g) for e in g], False
    if len(tarefas) <= 1:
        return list(vistas), False
    return [], True


MSG_AMBIGUO = ("PASSOU ambíguo: cite no briefing do tester o caminho ou a tarefa que ele "
               "validou")


def _resumo_veredito(veredito: str, retorno: dict) -> str:
    if veredito == "BLOQUEADO":
        bloqueio = retorno.get("bloqueio") if isinstance(retorno.get("bloqueio"), dict) else {}
        motivo = bloqueio.get("o_que_impediu")
    else:
        motivo = retorno.get("recomendacao_para_dev")
    return _corte(motivo or _resumo_falhas(retorno) or "sem detalhe", 160)


def _aplicar_veredito(estado, retorno: dict, ler_briefing, inicio_da_rodada) -> None:
    veredito = str(retorno.get("veredito")).strip().upper()
    if veredito == "PASSOU":
        cobertas, ambiguo = _entregas_cobertas(estado.entregas, ler_briefing(), inicio_da_rodada)
        estado.remover(cobertas)
        estado.ultimo_veredito = {"veredito": "PASSOU", "resumo": MSG_AMBIGUO,
                                  "ambiguo": True} if ambiguo else None
        for entrega in estado.entregas if ambiguo else []:
            entrega["cobrado"] = entrega["avisado"] = False  # PASSOU que não limpou nada reabre
        return
    estado.ultimo_veredito = {"veredito": veredito,
                              "resumo": _resumo_veredito(veredito, retorno)}
    for entrega in estado.entregas:
        entrega["cobrado"] = entrega["avisado"] = False  # reprovação reabre cobrança e aviso


def _registrar_veredito(pasta: pathlib.Path, agent_id: str, retorno, ler_briefing,
                        rodada=None) -> bool:
    """Aplica cada veredito DISTINTO do `agent_id` em cada rodada uma vez: a dedup é pela
    assinatura do retorno MAIS o ordinal da rodada, porque o mesmo `tester` retomado por
    SendMessage devolve veredito novo (FALHOU e depois PASSOU), ou o mesmo texto depois de uma
    entrega nova, e isso tem de valer. Devolve se havia entrega pendente antes."""
    rodada = rodada or RODADA_DESCONHECIDA
    retorno = _veredito_da_rodada(retorno, rodada)
    chave = f"tester:{agent_id}"
    with _estado_travado(pasta) as estado:
        havia = bool(estado.entregas)
        if agent_id:
            estado.vistos.setdefault(chave, "")  # tester conhecido: alvo válido de reteste
        assinatura = f"{_assinatura(retorno)}@{rodada.ordinal}"
        if retorno is None or (agent_id and estado.vistos.get(chave) == assinatura):
            return havia  # sem veredito (talvez intermediário) ou SubagentStop repetido
        if agent_id:
            estado.vistos[chave] = assinatura
        _aplicar_veredito(estado, retorno, ler_briefing, rodada.inicio)
        return havia


def _veredito_da_rodada(retorno, rodada):
    """PASSOU só vale com trabalho NA rodada (ao menos um `tool_use` que não seja o
    `StructuredOutput`), já na 1ª: tester que devolve PASSOU sem ter exercitado nada não
    validou. Na 2ª rodada em diante isso também fecha o reteste em que o coordenador pergunta
    algo por SendMessage e o `tester` repete o PASSOU anterior sem ferramenta (a assinatura
    `hash@2` é nova). A única tolerância é a rodada DESCONHECIDA (ordinal 0: sem transcript ou
    ilegível), em que o hook não vê o que o `tester` fez. Reprovação (FALHOU/BLOQUEADO) vale
    sempre."""
    if rodada.ordinal == 0 or rodada.trabalhou or not isinstance(retorno, dict):
        return retorno
    return None if str(retorno.get("veredito")).strip().upper() == "PASSOU" else retorno


def _lembrar_tester(pasta: pathlib.Path, *identificadores) -> None:
    """Guarda `agentId`/`name` de um `tester` lançado: o SendMessage para ele é reteste."""
    nomes = [n for n in identificadores if isinstance(n, str) and n]
    if not nomes:
        return
    with _estado_travado(pasta) as estado:
        for nome in nomes:
            estado.vistos.setdefault(f"tester:{nome}", "")


def _tester_conhecido(pasta: pathlib.Path, destino) -> bool:
    if not isinstance(destino, str) or not destino:
        return False
    return f"tester:{destino}" in _ler_json(pasta / ARQUIVO_VISTOS)


# --- texto injetado ----------------------------------------------------------------------

def _resumo_lista(itens: list, teto: int = 5) -> str:
    if not itens:
        return "(nenhum)"
    corpo = ", ".join(itens[:teto])
    return corpo + (f" … (+{len(itens) - teto})" if len(itens) > teto else "")


def _bloco_comandos(comandos: list) -> str:
    if not comandos:
        return ("comandos_para_subir: o `dev` não devolveu nenhum — peça-os a ele ou mande o "
                "`tester` descobrir como subir antes de validar.")
    linhas = "\n".join(f"  $ {c}" for c in comandos)
    return f"comandos_para_subir (literais, como o `dev` devolveu):\n{linhas}"


AVISO = ("Avise o usuário em UMA linha o que você vai validar e por quê — decida, não "
         "pergunte. Se houver outro `dev` liberado, dispare-o na mesma mensagem do `tester` "
         "para rodarem em paralelo.")

BLOQUEIO = ("O `dev` está bloqueado por hook de subir servidor e rodar E2E — sem "
            "o `tester` esta tarefa simplesmente não foi validada por ninguém.")


def _emitir(texto: str) -> int:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse",
        "additionalContext": texto,
    }}))
    return 0


def _texto_browser(arquivos: list, comandos: list, renderizaveis: list) -> str:
    return (
        "[validação pendente — modo browser] O `dev` terminou e alterou arquivo renderizável "
        f"({_resumo_lista(renderizaveis, 3)}) com comando para subir. Invoque o `tester` em "
        "modo browser ANTES de marcar a tarefa como concluída em tasks.md: ele sobe a "
        "aplicação, navega e tira print (teto explícito de 5). " + BLOQUEIO + "\n"
        f"arquivos_alterados: {_resumo_lista(arquivos)}\n"
        f"{_bloco_comandos(comandos)}\n" + AVISO
    )


def _texto_contrato(arquivos: list, comandos: list, motivo: str) -> str:
    return (
        f"[validação pendente — modo contrato] O `dev` terminou e {motivo}, sem nada "
        "renderizável em navegador. Invoque o `tester` em modo contrato ANTES de marcar a "
        "tarefa como concluída em tasks.md: exercitar a superfície por chamada REAL (subir o "
        "processo, `curl`/CLI/cliente MCP, aplicar o schema ou a migration) e conferir contra "
        "o contrato. " + BLOQUEIO + "\n"
        f"arquivos_alterados: {_resumo_lista(arquivos)}\n"
        f"{_bloco_comandos(comandos)}\n" + AVISO
    )


# --- fallback pelo briefing --------------------------------------------------------------

RE_ARQ_RENDERIZAVEL = re.compile(
    r"[\w./@-]+\.(?:tsx|jsx|vue|svelte|html|css|scss|astro)\b", re.I)


def _briefing_da_entrada(inp: dict) -> str:
    return " ".join(str(inp.get(k) or "") for k in ("prompt", "description"))


LINHAS_ATE_O_BRIEFING = 50


def _texto_de_usuario(linha: str) -> str:
    try:
        registro = json.loads(linha)
    except ValueError:
        return ""
    return _texto_do_registro(registro)


def _texto_do_registro(registro) -> str:
    mensagem = registro.get("message") if isinstance(registro, dict) else None
    if not isinstance(mensagem, dict) or mensagem.get("role") != "user":
        return ""
    conteudo = mensagem.get("content")
    if isinstance(conteudo, str):
        return conteudo
    return _texto_do_retorno({"content": conteudo if isinstance(conteudo, list) else []})


def _briefing_do_transcript(caminho) -> str:
    """Primeira mensagem de usuário do JSONL do subagente: é o briefing que ele recebeu."""
    if not isinstance(caminho, str) or not caminho:
        return ""
    try:
        with open(os.path.expanduser(caminho), encoding="utf-8") as fh:
            for linha in itertools.islice(fh, LINHAS_ATE_O_BRIEFING):
                texto = _texto_de_usuario(linha)
                if texto:
                    return texto
    except (OSError, UnicodeDecodeError):
        return ""
    return ""


def _epoch(valor):
    if not isinstance(valor, str) or not valor:
        return None
    try:
        return datetime.datetime.fromisoformat(valor.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# Reteste por SendMessage, como a CLI 2.1.333 grava no transcript do agente retomado:
# {"type": "user", "isMeta": true, "origin": {"kind": "coordinator"},
#  "message": {"role": "user", "content": "The coordinator sent a message while you were working:\n…"}}
# O MESMO formato chega com o agente ainda trabalhando (depois de um `tool_use`); aí não é
# rodada nova, porque ele pode já ter validado antes da mensagem.
ORIGEM_COORDENADOR = "coordinator"
PREFIXO_COORDENADOR = "The coordinator sent a message while you were working"


def _registros(fh):
    for linha in fh:
        try:
            registro = json.loads(linha)
        except ValueError:
            continue
        if isinstance(registro, dict):
            yield registro


def _turno_encerrado(mensagem_do_assistente) -> bool:
    """O agente estava parado: a última mensagem dele não deixou `tool_use` em andamento."""
    if not isinstance(mensagem_do_assistente, dict):
        return False  # nem respondeu ainda: a rodada do briefing segue
    conteudo = mensagem_do_assistente.get("content")
    blocos = conteudo if isinstance(conteudo, list) else []
    return not any(isinstance(b, dict) and b.get("type") == "tool_use" for b in blocos)


def _usou_ferramenta(mensagem: dict) -> bool:
    """`tool_use` de trabalho (Bash, Read, navegador...). O `StructuredOutput` só entrega o
    veredito: repeti-lo não é revalidar."""
    conteudo = mensagem.get("content")
    return any(isinstance(b, dict) and b.get("type") == "tool_use"
               and b.get("name") != NOME_SAIDA_ESTRUTURADA
               for b in (conteudo if isinstance(conteudo, list) else []))


def _reteste_do_coordenador(registro: dict, texto: str, ultimo_assistente) -> bool:
    origem = registro.get("origin")
    do_coordenador = ((isinstance(origem, dict) and origem.get("kind") == ORIGEM_COORDENADOR)
                      or texto.startswith(PREFIXO_COORDENADOR))
    return do_coordenador and _turno_encerrado(ultimo_assistente)


def _entrada_estruturada(registro: dict):
    """`input` do `StructuredOutput` num registro do transcript; None se ele não o traz."""
    mensagem = registro.get("message")
    conteudo = mensagem.get("content") if isinstance(mensagem, dict) else None
    for bloco in reversed(conteudo) if isinstance(conteudo, list) else []:
        if (isinstance(bloco, dict) and bloco.get("type") == "tool_use"
                and bloco.get("name") == NOME_SAIDA_ESTRUTURADA
                and isinstance(bloco.get("input"), dict)):
            return bloco["input"]
    return None


def _como_texto(entrada) -> str:
    """`input` do `StructuredOutput` como JSON, para o parser de texto de sempre reconhecer."""
    return "" if entrada is None else json.dumps(entrada, ensure_ascii=False)


# `inicio`: epoch ou None; `ordinal`: 0 sem transcript, 1 no briefing, +1 a cada reteste;
# `estruturada`: o último `StructuredOutput` DESTA rodada, como JSON ("" se não houve);
# `trabalhou`: houve `tool_use` de trabalho (não o `StructuredOutput`) DESTA rodada.
Rodada = collections.namedtuple("Rodada", "inicio ordinal estruturada trabalhou")
RODADA_DESCONHECIDA = Rodada(None, 0, "", False)


def _rodada_nos_registros(registros) -> Rodada:
    inicio, ordinal, ultimo_assistente, estruturada, trabalhou = None, 0, None, None, False
    for registro in registros:
        entrada = _entrada_estruturada(registro)
        estruturada = entrada if entrada is not None else estruturada
        mensagem = registro.get("message")
        if isinstance(mensagem, dict) and mensagem.get("role") == "assistant":
            ultimo_assistente = mensagem
            trabalhou = trabalhou or _usou_ferramenta(mensagem)
            continue
        texto = _texto_do_registro(registro)
        if texto and (ordinal == 0
                      or _reteste_do_coordenador(registro, texto, ultimo_assistente)):
            hora = _epoch(registro.get("timestamp"))
            inicio = hora if ordinal == 0 else (hora or inicio)
            ordinal += 1
            estruturada, trabalhou = None, False  # o da rodada anterior não é desta
    return Rodada(inicio, ordinal, _como_texto(estruturada), trabalhou)


def _rodada_do_tester(caminho) -> Rodada:
    """A rodada corrente do `tester`: só o que foi entregue antes do início dela pode ter sido
    validado. Decide por lista FECHADA do que inicia rodada — a 1ª mensagem de usuário (o
    briefing) e o reteste do coordenador com o agente parado. Todo o resto que o runtime grava
    como `role=user` com texto no meio da rodada (skill carregada, `<command-message>`,
    `[Image: …]` de cada print, `[SYSTEM NOTIFICATION …]`, mensagem do coordenador com o agente
    trabalhando) NÃO inicia rodada. Sem transcript legível, `RODADA_DESCONHECIDA`."""
    if not isinstance(caminho, str) or not caminho:
        return RODADA_DESCONHECIDA
    try:
        with open(os.path.expanduser(caminho), encoding="utf-8") as fh:
            return _rodada_nos_registros(_registros(fh))
    except (OSError, UnicodeDecodeError):
        return RODADA_DESCONHECIDA


def _saida_estruturada(caminho) -> str:
    """Agente de workflow (roda com `schema`) entrega o contrato chamando `StructuredOutput`,
    não em texto. Devolve o ÚLTIMO `input` dele no transcript inteiro (é o que vale para o
    `dev`; o `tester` usa só o da rodada, em `_rodada_do_tester`); "" sem transcript, ilegível
    ou sem a chamada."""
    if not isinstance(caminho, str) or not caminho:
        return ""
    ultima = None
    try:
        with open(os.path.expanduser(caminho), encoding="utf-8") as fh:
            for registro in _registros(fh):
                entrada = _entrada_estruturada(registro)
                ultima = entrada if entrada is not None else ultima
    except (OSError, UnicodeDecodeError):
        return ""
    return _como_texto(ultima)


def _texto_fallback(briefing: str):
    """O `dev` não seguiu o contrato JSON. Só nome de arquivo renderizável no briefing —
    nada de palavra genérica, que transformaria o lembrete em ruído.
    Devolve (texto, arquivos); (None, []) quando não há o que validar."""
    if not briefing.strip():
        return None, []

    por_nome = {}
    for caminho in RE_ARQ_RENDERIZAVEL.findall(briefing):
        if _descartavel(caminho):
            continue
        nome = caminho.rsplit("/", 1)[-1]
        if nome not in por_nome or len(caminho) < len(por_nome[nome]):
            por_nome[nome] = caminho
    achados = sorted(por_nome.values(), key=lambda c: (c.count("/"), c))
    if not achados:
        return None, []

    return (
        "[validação pendente — modo browser, decisão por FALLBACK] O retorno do `dev` não "
        "veio no contrato JSON esperado, então a decisão saiu do briefing de entrada: ele "
        f"menciona arquivo renderizável ({_resumo_lista(achados)}). Invoque o `tester` em "
        "modo browser ANTES de marcar a tarefa como concluída em tasks.md, e peça ao `dev` os "
        "`comandos_para_subir` (ou descubra-os) — este hook não os recebeu. " + BLOQUEIO +
        "\n" + AVISO
    ), achados


# --- retorno do dev: classificação -------------------------------------------------------

def _motivo_contrato(renderizaveis: list, externos: list) -> str:
    if renderizaveis:
        # Renderizável sem comando para subir: ainda é superfície, mas o print não se sustenta.
        return ("alterou arquivo de interface sem devolver comando para subir "
                f"({_resumo_lista(renderizaveis, 3)})")
    if externos:
        return f"alterou superfície externa verificável ({_resumo_lista(externos, 3)})"
    return "devolveu comando para subir a aplicação"


def _formato_invalido(valor) -> bool:
    """`arquivos_alterados` presente, mas nem lista nem texto: a entrega não pode sumir."""
    return valor is not None and not isinstance(valor, (list, str))


def _classificar_dev(retorno: dict):
    """`Decisao` da validação que o retorno do `dev` exige; None se nenhuma."""
    arquivos = _lista_de_strings(retorno.get("arquivos_alterados"))
    comandos = _lista_de_strings(retorno.get("comandos_para_subir"))
    relevantes = [a for a in arquivos if not _descartavel(a)]
    if _formato_invalido(retorno.get("arquivos_alterados")):
        resumo = "arquivos_alterados em formato inválido"
        texto = _texto_contrato(arquivos, comandos, f"devolveu {resumo}: não dá para saber o que mudou")
        return Decisao("contrato", texto, arquivos, resumo)
    renderizaveis = [a for a in relevantes if _renderizavel(a)]
    externos = [a for a in relevantes if _superficie_externa(a)]
    resumo = _corte(retorno.get("resumo") or "sem resumo", 100)

    if renderizaveis and comandos:
        return Decisao("browser", _texto_browser(arquivos, comandos, renderizaveis),
                       arquivos, resumo)
    sobe_algo = bool(relevantes) or any(_manifesto(a) for a in arquivos)
    if renderizaveis or externos or (comandos and sobe_algo):
        texto = _texto_contrato(arquivos, comandos, _motivo_contrato(renderizaveis, externos))
        return Decisao("contrato", texto, arquivos, resumo)
    return None  # refactor, teste, doc, config de build ou tipo: nada a validar


def _decidir_dev(retorno, ler_briefing):
    """`ler_briefing` só é chamado no fallback: no SubagentStop ele lê o transcript."""
    if not isinstance(retorno, dict):
        texto, achados = _texto_fallback(ler_briefing())
        if texto is None:
            return None
        return Decisao("browser", texto, achados, "retorno fora do contrato (fallback)")
    if str(retorno.get("status") or "").strip().upper() == "BLOQUEADO":
        return None  # não há entrega para validar
    return _classificar_dev(retorno)


def _agent_id_da_resposta(resp: dict) -> str:
    agent_id = resp.get("agentId")
    return agent_id if isinstance(agent_id, str) else ""


def _tratar_dev(inp: dict, resp: dict, pasta: pathlib.Path) -> int:
    retorno = _retorno_do_dev(_texto_do_retorno(resp))
    decisao = _decidir_dev(retorno, lambda: _briefing_da_entrada(inp))
    # entrega nova: um PASSOU anterior não a cobre
    _registrar_dev(pasta, _agent_id_da_resposta(resp), retorno, decisao)
    return _emitir(decisao.texto) if decisao else 0


# --- retorno do tester: veredito ---------------------------------------------------------

# Fallback para o tester que fecha só em prosa ("**Veredito: PASSOU.**", "Veredito:** FALHOU").
# A linha tem de COMEÇAR pelo veredito (só marcação leve antes) e terminar a palavra: frase que
# o cita no meio ("Não posso dar Veredito: PASSOU"), o modelo do briefing
# ("PASSOU|FALHOU|BLOQUEADO") e variante ("PASSOU-parcial") não são o veredito do tester.
VEREDITO_EM_PROSA = re.compile(
    r"^[ \t*_#-]*Veredito:[ \t]*\**[ \t]*(PASSOU|FALHOU|BLOQUEADO)\b(?![-|/])", re.M)
RE_ABRE_OU_FECHA_CERCA = re.compile(r"^[ \t]*(```|~~~)")
RE_CITACAO = re.compile(r"^[ \t]*>")
# Rastro de um JSON de veredito, legível ou não (malformado, "FALHOU.", "REPROVADO").
RE_CHAVE_VEREDITO = re.compile(r'"veredito"\s*:')


def _linhas_do_proprio_tester(texto: str):
    """Linhas fora de cerca de código (log ou modelo colado) e fora de citação `>`."""
    cerca = None
    for linha in texto.splitlines():
        marca = RE_ABRE_OU_FECHA_CERCA.match(linha)
        if marca:
            cerca = None if cerca == marca.group(1) else (cerca or marca.group(1))
        elif cerca is None and not RE_CITACAO.match(linha):
            yield linha


def _veredito_em_prosa(texto: str):
    """Veredito de uma linha `Veredito: X` quando não há JSON legível. Linhas que discordam
    entre si não valem (ambíguo = sem veredito), e um JSON com a chave `veredito` que não leu
    como veredito válido foi uma tentativa de contrato (talvez de reprovar): a prosa não o
    vence. A assinatura leva o hash do texto; a rodada entra no `_registrar_veredito`."""
    texto = texto or ""
    if RE_CHAVE_VEREDITO.search(texto):
        return None
    achados = set(VEREDITO_EM_PROSA.findall("\n".join(_linhas_do_proprio_tester(texto))))
    if len(achados) != 1:
        return None
    return {"veredito": achados.pop(), "origem": "prosa",
            "texto_sha1": hashlib.sha1(texto.encode("utf-8")).hexdigest()[:16]}


def _passou_isolado(obj: dict, bruto: str) -> bool:
    """PASSOU válido e com uma chave `veredito` só (sem outra aninhada no mesmo objeto)."""
    return (str(obj.get("veredito")).strip().upper() == "PASSOU"
            and len(RE_CHAVE_VEREDITO.findall(bruto)) == 1)


def _retorno_do_tester(texto: str, com_prosa: bool = True):
    """Primeiro objeto com `veredito` reconhecível; sem JSON, a linha `Veredito: X` em prosa;
    None se o `tester` não seguiu o contrato. Com mais de um trecho com a chave `veredito`, só
    aprova se todos forem PASSOU válido: um segundo objeto (ou trecho malformado) que reprova
    torna o retorno ambíguo, e ambíguo é sem veredito."""
    texto = texto or ""
    primeiro, sem_os_passou = None, texto
    for bruto in _candidatos(texto):
        try:
            obj = json.loads(bruto)
        except ValueError:
            continue
        if isinstance(obj, dict) and str(obj.get("veredito") or "").strip().upper() in VEREDITOS:
            primeiro = primeiro or obj
            if _passou_isolado(obj, bruto):
                sem_os_passou = sem_os_passou.replace(bruto, "")
    if primeiro is None:
        return _veredito_em_prosa(texto) if com_prosa else None
    varios = len(RE_CHAVE_VEREDITO.findall(texto)) > 1
    return None if varios and RE_CHAVE_VEREDITO.search(sem_os_passou) else primeiro


def _corte(valor, limite: int = 240) -> str:
    texto = " ".join(str(valor or "").split())
    return texto if len(texto) <= limite else texto[:limite - 1] + "…"


def _resumo_falhas(retorno: dict) -> str:
    falhas = retorno.get("falhas")
    itens = []
    for f in falhas[:3] if isinstance(falhas, list) else []:
        if isinstance(f, dict):
            itens.append(f"[{_corte(f.get('tipo'), 20)}] {_corte(f.get('onde'), 60)}: "
                         f"{_corte(f.get('descricao'))}")
    return "\n".join(f"  - {i}" for i in itens)


def _texto_falhou(retorno: dict) -> str:
    return (
        "[validação FALHOU] O `tester` reprovou a entrega: ela NÃO está aprovada e a pendência "
        "continua. Devolva ao `dev` com a `recomendacao_para_dev` e invoque o `tester` de novo "
        "depois da correção — não marque a tarefa como concluída.\n"
        f"{_resumo_falhas(retorno)}\n"
        f"recomendacao_para_dev: {_corte(retorno.get('recomendacao_para_dev'))}"
    )


def _texto_bloqueado(retorno: dict) -> str:
    bloqueio = retorno.get("bloqueio") if isinstance(retorno.get("bloqueio"), dict) else {}
    return (
        "[validação BLOQUEADA] O `tester` NÃO conseguiu validar (ambiente ou teto de turnos, sem defeito "
        "achado) — isso não é aprovação e também não prova defeito. A entrega continua NÃO aprovada: resolva "
        "o ambiente (navegador, credencial, serviço, dependência) e invoque o `tester` de "
        "novo, ou pergunte ao usuário. Nunca siga adiante nem marque a tarefa como concluída "
        "com este veredito.\n"
        f"o que impediu: {_corte(bloqueio.get('o_que_impediu') or _resumo_falhas(retorno))}\n"
        f"o que destravaria: {_corte(bloqueio.get('o_que_destravaria'))}"
    )


TEXTO_SEM_VEREDITO = (
    "[validação pendente] O retorno do `tester` não trouxe um `veredito` legível "
    "(PASSOU | FALHOU | BLOQUEADO). Sem veredito não há aprovação: peça o JSON de retorno "
    "ou invoque o `tester` de novo antes de marcar a tarefa como concluída."
)


def _tratar_tester(inp: dict, resp: dict, pasta: pathlib.Path) -> int:
    _limpar_tester_em_andamento(pasta)
    retorno = _retorno_do_tester(_texto_do_retorno(resp))
    havia_pendencia = _registrar_veredito(pasta, _agent_id_da_resposta(resp), retorno,
                                          lambda: _briefing_da_entrada(inp))
    if retorno is None:
        return _emitir(TEXTO_SEM_VEREDITO) if havia_pendencia else 0
    veredito = str(retorno.get("veredito")).strip().upper()
    if veredito == "PASSOU":
        return 0  # só aprova o que veio ANTES dele: dev novo reabre
    return _emitir(_texto_falhou(retorno) if veredito == "FALHOU" else _texto_bloqueado(retorno))


def _papel_do_agente(subagent_type) -> str:
    """`dev` do Forge (casamento leniente) ou `tester` (ESTRITO: só `tester` e `forge:tester`
    exatos). O `tester` é quem libera (aprova entrega, conta como "em andamento"): variante
    (`Forge:Tester`, `forge-tester`, `plugin:forge:tester`) ou namespace alheio/vazio => '',
    e o agente é ignorado, a entrega segue pendente (regra em `lib/papeis.py`)."""
    papel = papel_do_forge(subagent_type)
    if papel == "tester" and not eh_tester_do_forge(subagent_type):
        return ""
    return papel


# --- SubagentStop: qualquer profundidade, nunca imprime ----------------------------------

def _tratar_subagent_stop(d: dict) -> int:
    papel = _papel_do_agente(d.get("agent_type"))
    if papel not in ("dev", "tester"):
        return 0
    agent_id = d.get("agent_id") if isinstance(d.get("agent_id"), str) else ""
    mensagem = d.get("last_assistant_message")
    mensagem = mensagem if isinstance(mensagem, str) else ""
    pasta = _diretorio_de_estado(d.get("session_id"))

    def ler_briefing() -> str:
        return _briefing_do_transcript(d.get("agent_transcript_path"))

    def saida_estruturada() -> str:
        return _saida_estruturada(d.get("agent_transcript_path"))

    if papel == "dev":
        retorno = _retorno_do_dev(mensagem) or _retorno_do_dev(saida_estruturada())
        _registrar_dev(pasta, agent_id, retorno, _decidir_dev(retorno, ler_briefing))
    else:
        _limpar_tester_em_andamento(pasta)
        rodada = _rodada_do_tester(d.get("agent_transcript_path"))
        # JSON da mensagem final > StructuredOutput DESTA rodada > prosa
        retorno = (_retorno_do_tester(mensagem, com_prosa=False)
                   or _retorno_do_tester(rodada.estruturada, com_prosa=False)
                   or _veredito_em_prosa(mensagem))
        _registrar_veredito(pasta, agent_id, retorno, ler_briefing, rodada)
    return 0  # qualquer saída aqui manteria o SUBAGENTE rodando, não falaria com a raiz


# --- Stop: a raiz não encerra o turno com entrega sem tester -----------------------------

def _razao_do_bloqueio(entregas: list, ultimo_veredito) -> str:
    linhas = [f"  - modo {e.get('modo')}: {_resumo_lista(e.get('arquivos') or [], 3)} "
              f"({e.get('resumo')})" for e in entregas[:5]]
    veredito = ""
    if isinstance(ultimo_veredito, dict) and ultimo_veredito.get("ambiguo"):
        veredito = f"\n{MSG_AMBIGUO}. Nenhuma entrega foi dada como validada."
    elif ultimo_veredito:
        veredito = (f"\nÚltimo tester: {ultimo_veredito.get('veredito')} — "
                    f"{ultimo_veredito.get('resumo')}")
    return (
        "[Forge] Entrega de `dev` sem validação do `tester`:\n" + "\n".join(linhas) + veredito
        + "\nDespache o `forge:tester` no modo indicado (com os arquivos e os "
        "comandos_para_subir do `dev`) ou explique ao usuário por que esta entrega não "
        "precisa de validação. Não a dê como concluída antes."
    )


def _aviso_ao_usuario(entregas: list) -> str:
    itens = [f"{e.get('resumo')} ({_resumo_lista(e.get('arquivos') or [], 3)})"
             for e in entregas[:5]]
    resto = f"; … (+{len(entregas) - 5})" if len(entregas) > 5 else ""
    return "Entrega sem validação do tester: " + "; ".join(itens) + resto


def _bloquear_estado_corrompido(pasta: pathlib.Path) -> int:
    arquivo = pasta / ARQUIVO_PENDENTE
    comando_rm = "rm -r" if arquivo.is_dir() and not arquivo.is_symlink() else "rm"
    razao = ("[Forge] estado de validação corrompido: o arquivo de pendências está ilegível, "
             "então não dá para saber se há entrega sem `tester`. Não libero em silêncio. Para "
             f"destravar, apague-o à mão: {comando_rm} '{arquivo}' (as entregas pendentes dessa "
             "sessão saem do controle: revalide-as com o `tester`).")
    print(json.dumps({"decision": "block", "reason": razao}, ensure_ascii=False))
    return 0


def _tratar_stop(d: dict) -> int:
    if d.get("agent_id"):
        return 0
    # `stop_hook_active`: já continuamos uma vez por causa de Stop; nunca bloqueia, só avisa
    ja_continuou = bool(d.get("stop_hook_active"))
    pasta = _diretorio_de_estado(d.get("session_id"))
    pendente = pasta / ARQUIVO_PENDENTE
    if not (pendente.exists() or pendente.is_symlink()):
        return 0
    if _tester_marcado(pasta) or _subagente_do_forge_em_voo(d.get("background_tasks")):
        return 0
    with _estado_travado(pasta) as estado:
        if estado.corrompido:
            return 0 if ja_continuou else _bloquear_estado_corrompido(pasta)
        novas = [] if ja_continuou else [e for e in estado.entregas if not e.get("cobrado")]
        for entrega in novas:
            entrega["cobrado"] = True
        ignoradas = [] if novas else [e for e in estado.entregas
                                      if e.get("cobrado") and not e.get("avisado")]
        for entrega in ignoradas:
            entrega["avisado"] = True
        ultimo_veredito = estado.ultimo_veredito
    if novas:
        saida = {"decision": "block", "reason": _razao_do_bloqueio(novas, ultimo_veredito)}
    elif ignoradas:
        saida = {"systemMessage": _aviso_ao_usuario(ignoradas)}
    else:
        return 0
    print(json.dumps(saida, ensure_ascii=False))
    return 0


# --- PostToolUse(Agent|SendMessage): lançamento, reteste e término síncrono --------------

def _tratar_send_message(inp: dict, resp, pasta: pathlib.Path) -> int:
    """Reteste por SendMessage a um `tester` conhecido: ele volta a estar em voo e o veredito
    chega no SubagentStop do mesmo `agent_id`. Se a resposta já trouxe o veredito (entrega
    síncrona), não marca nada: o SubagentStop já o aplicou."""
    if not _tester_conhecido(pasta, inp.get("to")):
        return 0
    texto = resp if isinstance(resp, str) else ""
    if isinstance(resp, dict):
        texto = _texto_do_retorno(resp)
    if _retorno_do_tester(texto) is None:
        _marcar_tester_em_andamento(pasta)
    return 0


def _tratar_post_tool_use(d: dict) -> int:
    # Só a sessão-raiz orquestra; um subagente que despache outro não é o nosso caso.
    if d.get("agent_id"):
        return 0
    inp = d.get("tool_input")
    if not isinstance(inp, dict):
        return 0
    if d.get("tool_name") == "SendMessage":
        return _tratar_send_message(inp, d.get("tool_response"),
                                    _diretorio_de_estado(d.get("session_id")))
    tipo = _papel_do_agente(inp.get("subagent_type"))
    resp = d.get("tool_response")
    if tipo not in ("dev", "tester") or not isinstance(resp, dict):
        return 0
    pasta = _diretorio_de_estado(d.get("session_id"))
    status = resp.get("status") or ""
    if status == "async_launched":
        if tipo == "tester":
            _marcar_tester_em_andamento(pasta)
            _lembrar_tester(pasta, inp.get("name"), resp.get("agentId"))
        return 0  # o retorno chega no SubagentStop
    if status != "completed":
        return 0  # erro ou cancelado: não há entrega nem veredito para classificar
    if tipo == "tester":
        return _tratar_tester(inp, resp, pasta)
    return _tratar_dev(inp, resp, pasta)


# --- entrada -----------------------------------------------------------------------------

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from saida_hook import bloqueia, motivo_de_falha  # noqa: E402

TRATADORES = {"SubagentStop": _tratar_subagent_stop, "Stop": _tratar_stop}


def main() -> int:
    try:
        d = json.load(sys.stdin)
    except ValueError:
        return 0  # payload ilegível: não é chamada a julgar
    if not isinstance(d, dict):
        return 0
    evento = d.get("hook_event_name")
    tratador = TRATADORES.get(evento if isinstance(evento, str) else "", _tratar_post_tool_use)
    try:
        return tratador(d)
    except Exception as erro:  # noqa: BLE001 — falha fechada: o erro chega ao modelo, não some
        if evento == "SubagentStop":  # bloquear aqui prenderia o SUBAGENTE rodando
            print(motivo_de_falha(erro), file=sys.stderr)
            return 0
        if d.get("stop_hook_active"):  # já bloqueou uma vez: nunca em laço
            print(motivo_de_falha(erro), file=sys.stderr)
            return 1
        bloqueia(motivo_de_falha(erro))
        return 0


if __name__ == "__main__":
    sys.exit(main())
