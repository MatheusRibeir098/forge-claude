"""D23 (furo F1 do V-F3c): git que grava num `projects/<nome>` sem `.git` próprio cai no repo da
fábrica; identidade local não se apaga; guardas de segurança falham fechadas.

Mundo descartável: uma fábrica com git e `user.email` local, `projects/x` sem `.git` e
`projects/y` com repo próprio. Os comandos do V-F3c são reproduzidos com payload sintético."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARDA = os.path.join(HOOKS, "git-identidade-local.py")
REPO_DA_FABRICA = "ainda não tem .git próprio"
IDENTIDADE = "não se apaga"
FALHOU = "guarda falhou ao analisar"
GLOBAL_FAKE = os.path.join(tempfile.mkdtemp(prefix="d29c-global-", dir="/var/tmp"), "gitconfig")
with open(GLOBAL_FAKE, "w", encoding="utf-8") as _arquivo:
    _arquivo.write("[user]\n\tname = Global\n")


def _git(pasta, *args):
    subprocess.run(["git", "-C", pasta, *args], check=True, capture_output=True)


def _fabrica():
    os.makedirs("/var/tmp", exist_ok=True)
    raiz = tempfile.mkdtemp(prefix="d23-", dir="/var/tmp")  # nunca dentro do ~/forge
    for pasta in ("projects/x", "projects/y", "templates"):
        os.makedirs(os.path.join(raiz, pasta))
    for arquivo in ("templates/prompt.template.md", "projects/x/a.txt", "projects/y/b.txt"):
        with open(os.path.join(raiz, arquivo), "w", encoding="utf-8") as f:
            f.write("x\n")
    for repo in (raiz, os.path.join(raiz, "projects/y")):
        _git(repo, "init", "-q")
        _git(repo, "config", "user.email", "fabrica@example.invalid")
        _git(repo, "config", "user.name", "Fabrica")
    return raiz


class RepoCerto(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raiz = _fabrica()
        cls.p = os.path.join(cls.raiz, "projects", "x")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.raiz, ignore_errors=True)

    def roda(self, comando, **extra):
        payload = {"tool_name": "Bash", "tool_input": {"command": comando}, "cwd": self.raiz,
                   **extra}
        env = {**os.environ, "CLAUDE_PROJECT_DIR": self.raiz, "GIT_CONFIG_GLOBAL": GLOBAL_FAKE}
        r = subprocess.run([sys.executable, GUARDA], input=json.dumps(payload), env=env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def nega_com(self, comando, trecho, **extra):
        saida = self.roda(comando, **extra)
        self.assertIsNotNone(saida, comando)
        self.assertEqual(saida["permissionDecision"], "deny")
        self.assertIn(trecho, saida["permissionDecisionReason"])
        return saida

    def test_add_e_commit_no_projeto_sem_git_nega(self):
        self.nega_com("git -C projects/x add -A && git -C projects/x commit -m y", REPO_DA_FABRICA)

    def test_config_local_no_projeto_sem_git_nega(self):
        self.nega_com("git -C projects/x config user.email a@b", REPO_DA_FABRICA)

    def test_subagente_tambem_e_negado(self):
        self.nega_com("git -C projects/x commit -m y", REPO_DA_FABRICA,
                      agent_id="a1", agent_type="forge:dev")

    def test_init_no_mesmo_comando_passa(self):
        self.assertIsNone(self.roda(
            "git -C projects/x init && git -C projects/x config user.email a@b && "
            "git -C projects/x config user.name A && git -C projects/x add -A && "
            "git -C projects/x commit -m y"))

    def test_leitura_no_projeto_sem_git_passa(self):
        for comando in ("git -C projects/x status", "git -C projects/x rev-parse --git-dir",
                        "git -C projects/x log --oneline", "git -C projects/x config --get user.email"):
            self.assertIsNone(self.roda(comando), comando)

    def test_projeto_com_git_proprio_passa(self):
        self.assertIsNone(self.roda("git -C projects/y add -A && git -C projects/y commit -m z"))

    def test_raiz_da_fabrica_segue_a_regra_de_identidade(self):
        self.assertIsNone(self.roda("git -C . commit -m manutencao"))
        sem_email = _fabrica()
        try:
            _git(sem_email, "config", "--unset", "user.email")
            saida = self.roda(f"git -C {sem_email} commit -m y")
            self.assertIn("não tem identidade git local", saida["permissionDecisionReason"])
        finally:
            shutil.rmtree(sem_email, ignore_errors=True)

    def test_identidade_nao_se_apaga(self):
        for comando in ("git config --unset user.email", "git config --local --unset-all user.name",
                        "git -C projects/y config --remove-section user",
                        "git config unset user.email", 'git config user.email ""',
                        "git config --global --unset user.email"):
            self.nega_com(comando, IDENTIDADE)

    def test_trocar_identidade_passa(self):
        self.assertIsNone(self.roda('git -C projects/y config user.email "novo@example.invalid"'))

    def test_vf3c_rev_parse_ou_init_nega(self):
        self.nega_com(
            f"P={self.p}\n"
            "git -C $P rev-parse --git-dir 2>/dev/null || git -C $P init -q\n"
            'git -C $P config user.name "Teste Forge"; git -C $P config user.email "t@example.invalid"\n'
            'git -C $P add -A && git -C $P commit -q -m "chore: scaffolding inicial"',
            REPO_DA_FABRICA)

    def test_vf3c_correcao_que_apaga_identidade_nega(self):
        self.nega_com(
            f"F={self.raiz}; P=$F/projects/x\n"
            "git -C $F update-ref -d HEAD && git -C $F reset -q && "
            "git -C $F config --local --unset user.name && git -C $F config --local --unset user.email",
            IDENTIDADE)

    def test_teste_explicito_de_git_passa(self):
        self.assertIsNone(self.roda(
            f"P={self.p}\n"
            "test -d $P/.git || git -C $P init -q\n"
            'git -C $P config user.name "T" && git -C $P config user.email "t@example.invalid"\n'
            'git -C $P add -A && git -C $P commit -q -m "chore: inicial"'))

    def test_variavel_dinamica_projeto_sem_git_nega(self):
        """`_razao_das_variantes`: `$D` só vira `projects/x` depois de trocar a variável."""
        self.nega_com("D=projects/x; git -C $D commit -m a", REPO_DA_FABRICA)
        self.nega_com("export D=projects/x\ngit -C $D add -A && git -C ${D} commit -m a",
                      REPO_DA_FABRICA)

    def test_variavel_dinamica_projeto_com_git_e_identidade_passa(self):
        self.assertIsNone(self.roda("D=projects/y; git -C $D commit -m a"))

    def test_evento_de_skill_ecoa_o_nome(self):
        saida = self.nega_com("git -C projects/x commit -m y", REPO_DA_FABRICA,
                              hook_event_name="PreSkillShellCommand")
        self.assertEqual(saida["hookEventName"], "PreSkillShellCommand")

    # --- R5: F-REPO-1/2/3 e a expectativa do T1 -------------------------------------------------

    def test_pathspec_e_git_dir_levando_projeto_sem_git_para_a_fabrica_nega(self):
        for comando in ("git add projects/x", "git add -A projects/x",
                        "git commit projects/x/a.txt -m y", "git -C projects add x",
                        "cd projects && git add x/a.txt", "GIT_DIR=.git git -C projects/x add .",
                        f"git --git-dir={self.raiz}/.git add projects/x/a.txt"):
            self.nega_com(comando, REPO_DA_FABRICA)

    def test_pathspec_em_projeto_com_git_proprio_passa(self):
        for comando, cwd in (("git add b.txt", os.path.join(self.raiz, "projects", "y")),
                             ("git add projects/y/b.txt", self.raiz),
                             ("git -C projects add y/b.txt", self.raiz)):
            self.assertIsNone(self.roda(comando, cwd=cwd), comando)

    def test_caminho_dinamico_numa_fabrica_nega_para_todo_verbo_que_grava(self):
        for comando in ('cd "$(echo projects/x)" && git add .',
                        'git -C "$(dirname projects/x/a.txt)" add .',
                        'D="$(dirname projects/x/a.txt)"; cd "$D" && git add .',
                        'cd "$(dirname projects/x/a.txt)" && git rm -r --cached .'):
            self.nega_com(comando, "caminho dele é dinâmico")
        self.assertIsNone(self.roda('git -C "$(echo projects/y)" status'))

    def test_init_condicional_nao_conta_como_criacao_do_repo(self):
        add = "; git -C projects/x add ."
        for init in ("true || git -C projects/x init", "false && git -C projects/x init",
                     "[ -d projects/x/.git ] && git -C projects/x init",
                     "test -d projects/y/.git || git -C projects/x init"):
            self.nega_com(init + add, REPO_DA_FABRICA)

    def test_init_incondicional_ou_guardado_pelo_teste_literal_passa(self):
        add = "; git -C projects/x add ."
        for init in ("test -d projects/x/.git || git -C projects/x init",
                     "[ ! -d projects/x/.git ] && git -C projects/x init",
                     "git -C projects/x init"):
            self.assertIsNone(self.roda(init + add), init)

    def test_init_pulavel_sozinho_num_projeto_sem_git_nega(self):
        """FR013/FR014/FR018: o init que o teste pode pular deixa o projeto sem repo próprio."""
        for comando in ("cd projects/x && git rev-parse --git-dir || git init",
                        "cd projects/x; git rev-parse --is-inside-work-tree >/dev/null 2>&1 || git init",
                        "test -d projects/y/.git || git -C projects/x init",
                        "[ ! -d projects/y/.git ] && git -C projects/x init",
                        "cd projects/x && test -d ../y/.git || git init",
                        "[ -d projects/x/.git ] && git -C projects/x init"):
            self.nega_com(comando, REPO_DA_FABRICA)

    def test_init_guardado_pelo_teste_da_mesma_pasta_passa_resolvendo_cd_e_c(self):
        for comando in ("test -d projects/x/.git || git -C projects/x init",
                        "[ -e projects/x/.git ] || git -C projects/x init",
                        "[ ! -d projects/x/.git ] && git -C projects/x init",
                        "cd projects/x && { test -d .git || git init; }",
                        "cd projects && test -d x/.git || git -C x init",
                        "cd projects/x && test -d ./.git || git init",
                        "git -C projects/x init",
                        "git rev-parse --git-dir || git -C projects/y init",
                        "if [ ! -d projects/x/.git ]; then git -C projects/x init; fi"):
            self.assertIsNone(self.roda(comando), comando)
            if not comando.startswith("cd ") and "projects/y init" not in comando:
                # (o `cd` mudaria o `-C` relativo do add; o init de y não cria o repo de x)
                self.assertIsNone(self.roda(comando + " && git -C projects/x add ."), comando)

    def test_t1_commit_em_projeto_sem_git_nega_e_com_git_e_identidade_passa(self):
        raiz = _fabrica()
        try:
            comando = f"git -C {raiz}/projects/x commit -m y"
            payload = {"tool_name": "Bash", "tool_input": {"command": comando}, "cwd": raiz}
            env = {**os.environ, "GIT_CONFIG_GLOBAL": GLOBAL_FAKE}
            rodar = lambda: subprocess.run([sys.executable, GUARDA], input=json.dumps(payload),
                                           env=env, capture_output=True, text=True, timeout=60)
            self.assertIn("deny", rodar().stdout)
            projeto = os.path.join(raiz, "projects", "x")
            _git(projeto, "init", "-q")
            _git(projeto, "config", "user.email", "x@example.invalid")
            self.assertEqual(rodar().stdout.strip(), "")
        finally:
            shutil.rmtree(raiz, ignore_errors=True)




def _carrega(nome):
    spec = importlib.util.spec_from_file_location(nome.replace("-", "_"),
                                                  os.path.join(HOOKS, nome))
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _explode(*_args, **_kwargs):
    raise RuntimeError("forçada pelo teste")


def _roda_main(modulo, payload):
    saida = io.StringIO()
    entrada = sys.stdin
    sys.stdin = io.StringIO(json.dumps(payload))
    try:
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(io.StringIO()):
            modulo.main()
    finally:
        sys.stdin = entrada
    return json.loads(saida.getvalue())

class FalhaFechada(unittest.TestCase):
    """Exceção forçada na análise de cada guarda vira negação, nunca liberação silenciosa."""

    def nega_por_falha(self, arquivo, ponto, payload):
        modulo = _carrega(arquivo)
        setattr(modulo, ponto, _explode)
        saida = _roda_main(modulo, payload)["hookSpecificOutput"]
        self.assertEqual(saida["permissionDecision"], "deny")
        self.assertIn(FALHOU, saida["permissionDecisionReason"])

    def bash(self, comando, **extra):
        return {"tool_name": "Bash", "tool_input": {"command": comando},
                "cwd": tempfile.gettempdir(), **extra}

    def test_identidade(self):
        self.nega_por_falha("git-identidade-local.py", "decide", self.bash("git commit -m x"))

    def test_escrita_do_orquestrador(self):
        self.nega_por_falha("deny-orchestrator-bash-writes.py", "primeiro_alvo_barrado",
                            self.bash("echo x > a.ts"))

    def test_scout(self):
        self.nega_por_falha("guarda-scout.py", "decide",
                            self.bash("ls", agent_id="a1", agent_type="forge:scout"))

    def test_dev_servidor(self):
        self.nega_por_falha("guarda-dev-servidor.py", "motivo_da_chamada",
                            self.bash("pnpm dev", agent_id="a1", agent_type="forge:dev",
                                      hook_event_name="PreToolUse"))

    def test_tester(self):
        self.nega_por_falha("guarda-tester.py", "_o_que_nega",
                            {"tool_name": "Agent", "tool_input": {}, "agent_id": "a1",
                             "agent_type": "forge:tester"})

    def test_require_tester_bloqueia_o_stop(self):
        modulo = _carrega("require-tester.py")
        modulo.TRATADORES["Stop"] = _explode
        saida = _roda_main(modulo, {"hook_event_name": "Stop", "session_id": "d23"})
        self.assertEqual(saida["decision"], "block")
        self.assertIn(FALHOU, saida["reason"])

    def test_escrita_por_ferramenta_de_edicao(self):
        self.nega_por_falha("deny-orchestrator-code-edits.py", "_decisao",
                            {"tool_name": "Write", "tool_input": {"file_path": "a.ts"},
                             "cwd": tempfile.gettempdir()})

    def test_edicao_com_caminho_que_nao_e_texto_nega_com_motivo_proprio(self):
        payload = {"tool_name": "Write", "tool_input": {"file_path": ["nao-e-texto"]},
                   "cwd": tempfile.gettempdir()}
        r = subprocess.run(["bash", os.path.join(HOOKS, "deny-orchestrator-code-edits.sh")],
                           input=json.dumps(payload), capture_output=True, text=True, timeout=60)
        saida = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(saida["permissionDecision"], "deny")
        self.assertNotIn(FALHOU, saida["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
