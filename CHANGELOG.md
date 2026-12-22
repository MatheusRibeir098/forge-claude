# Changelog

## 0.5.0 — guardas endurecidas

**Requer Claude Code 2.1.354 ou mais novo**, exigido para Opus 5.6 e Sonnet 5.6. Essa versão já
cobre os reforços das guardas: falhar fechado (`onFailure: "block"`) e valer no comando que uma
skill injeta (`PreSkillShellCommand`).

As guardas do Forge passaram por um ataque sistemático, a mesma bateria montada no porte do
Forge para o Codex: para cada guarda, comandos, payloads e sequências de eventos feitos para
escapar dela. O que escapou virou correção e teste de regressão. Nenhum caso que a guarda já
barrava passou a ser liberado.

- **Repositório certo** (`git-identidade-local`): git que grava no repo (commit, add, rm, mv,
  reset, update-ref, config local, tag e branch que criam ou apagam, checkout, merge, rebase,
  stash, restore, notes, fetch, pull, push...) com alvo num `projects/<nome>` ainda sem `.git`
  próprio é negado, para a raiz e para subagentes. Por quê: no teste ponta a ponta real, o
  `git rev-parse || git init` achou o `.git` da fábrica, o init foi pulado e o commit do projeto
  caiu no repo da fábrica, que tinha identidade local e passou pela guarda. Criar o repo no
  mesmo comando (`git -C projects/x init && ...`) continua livre; `$VAR` atribuída antes no
  comando é expandida.
- **Identidade não se apaga** (`git-identidade-local`): `git config --unset`, `--unset-all`,
  `--remove-section` e `--rename-section` de `user.*`, e `user.email ""`, são negados em qualquer
  repo e para qualquer papel. Por quê: a correção do commit errado apagou a identidade local que
  a fábrica já tinha.
- **`/forge:new` e orquestrador**: o repo do projeto nasce com `test -d <projeto>/.git || git -C
  <projeto> init`; decidir pelo `rev-parse` fica proibido.
- **Falha fechada de verdade**: as guardas de segurança (`deny-orchestrator-bash-writes`,
  `deny-orchestrator-code-edits`, `guarda-scout`, `git-identidade-local`, `guarda-dev-servidor`,
  `guarda-tester`) não engolem mais exceção: erro na análise vira negação com o motivo `guarda
  falhou ao analisar: <erro>`, e o `require-tester` bloqueia o evento em vez de sumir. Payload de
  fora da guarda é decidido antes da análise e segue em silêncio. Por quê: `except Exception:
  return` saía com 0, liberava a chamada, e o `onFailure: block` não via a falha.
- **`hookEventName` coerente**: a negação ecoa o `hook_event_name` do payload
  (`PreSkillShellCommand` no comando injetado por skill).
- **Tester**: a cópia para teste de mutação vai para um `mktemp -d` próprio, apagado no fim.
  Por quê: dois testers em paralelo com nome fixo apagariam a cópia um do outro.

- **Escrita do orquestrador** (`deny-orchestrator-bash-writes`, `deny-orchestrator-code-edits`):
  reanalisa shell aninhado (`sh -c`, heredoc, `$(...)`) e reconhece mais verbos de escrita
  (incluindo `curl -o` e `rsync`). Apagar pastas geradas (`rm -rf dist build`) volta a ser livre
  e `Write` com caminho relativo é resolvido contra o cwd. Por quê: código escrito dentro de um
  shell aninhado passava, e a primeira correção barrava limpeza legítima.
- **Scout só lê** (`guarda-scout`, nova): o scout não grava no disco (Bash, Monitor, Write, Edit)
  nem faz escrita remota (`gh` que altera, `aws` que grava, `curl` com método de escrita, push,
  deploy). O `/tmp` e a pasta tmp do job seguem livres. Comando ilegível nega: a guarda falha
  fechada. Por quê: o scout não tinha guarda nenhuma, e "só leitura" dependia do prompt.
- **Tester obrigatório** (`require-tester`): o reteste pelo mesmo tester via SendMessage conta,
  desde que o tester tenha trabalhado na rodada (ao menos um `tool_use` que não seja o
  `StructuredOutput`); o reteste com o mesmo texto depois de entrega nova também conta, com a
  mesma condição. PASSOU sem trabalho não vale em rodada nenhuma, nem na 1ª; a única tolerância
  é a rodada desconhecida (sem transcript, ou ilegível). O início da rodada sai de uma lista
  fechada (o briefing e o reteste do coordenador); um PASSOU não cobre entrega feita depois da
  rodada; e, sem JSON, a linha `Veredito: X` em prosa vale. Com mais de uma entrega pendente, o
  PASSOU precisa citar o caminho ou uma palavra da tarefa (resumo ou nome de arquivo); sem
  citação (e se as entregas não forem a mesma tarefa, os mesmos arquivos) ele é ambíguo, não
  limpa nenhuma, e o Stop bloqueia com "PASSOU ambíguo". Estado `pendente` ilegível ou vazio
  bloqueia o Stop ("estado de validação corrompido", com o caminho para apagar à mão) em vez
  de liberar, e toda escrita de estado é atômica (temporário + `os.replace`). Por quê: correção
  entregue depois da validação era dada como aprovada, o PASSOU sem citação limpava a entrega
  mais recente (nunca testada), e o tester que fechava só em prosa gerava falso bloqueio.
- **Tester não delega** (`guarda-tester`, nova): Workflow, Agent, Task, SendMessage e as skills
  de lote (`executar-lote`, `investigar`) são negados ao tester. Por quê: o tester podia
  repassar a validação para outro agente e voltar com um veredito que não era dele.
- **Identidade git** (`git-identidade-local`): passa a usar o núcleo de shell novo e vale também
  pelo Monitor. Por quê: commit dentro de shell aninhado ou com prefixo escapava da checagem.
- **Escrita do orquestrador, MultiEdit**: o `MultiEdit` entrou no matcher da guarda de escrita
  do orquestrador, ao lado de `Write`, `Edit` e `NotebookEdit`. Por quê: era a única ferramenta
  de edição em lote, e editar por ela passava sem checagem.
- **Teto de turnos** (`subagent-turn-budget`): o teto vale em todas as ferramentas do subagente
  (matcher `.*`: Skill, Workflow, SendMessage, Agent...), conta também a chamada que falha
  (`PostToolUseFailure`) e não tem mais corrida quando vários subagentes rodam ao mesmo tempo.
  Por quê: no teto, o agente escapava pelas ferramentas fora do matcher, falhas não contavam e
  chamadas paralelas se perdiam.
- **rtk só em comando simples** (`rtk-bash-delegate`): a delegação ao rtk vale só para comando
  sem `;`, `&`, `|`, redirecionamento, substituição ou quebra de linha, e não cobre `find` com
  `-exec`/`-delete` nem `git branch` que apaga ou renomeia. Por quê: o rtk reescreve todos os
  segmentos de um comando composto, e `git status && git push` escapava do `ask` do push.
- **Dev sem servidor** (`guarda-dev-servidor`, nova): a regra saiu do teto de turnos, onde só
  olhava o Bash, e virou guarda própria: o dev não sobe a app, não abre navegador/E2E e não bate
  na app por HTTP, pelo Bash, Monitor, WebFetch e MCP. Comando ilegível nega; `taskset` e `chrt`
  não escondem o comando real; um atalho em shell evita que a sessão raiz pague a subida do
  Python a cada chamada. Por quê: prefixos, comandos malformados e ferramentas fora do Bash
  deixavam o dev subir a app.
- **Pasta base** (`volta-pasta-base`, `rtk-root`): reconhece a worktree da sessão (EnterWorktree,
  `.claude/worktrees/<nome>` ou `git worktree add`) e volta para a raiz dela, não para a raiz
  principal; se a worktree some, volta para a raiz. Os dois hooks seguem só no Bash, de
  propósito; o motivo ficou documentado no próprio hook. Por quê: a volta para a raiz mandava o
  git da worktree para o repo principal.
- **Fluxo do orquestrador**: os fluxos viraram passos imperativos, cobertos pelo teste ponta a
  ponta dos workflows; `largura-despacho` e `delega-varredura` reconhecem mais tipos de agente.
  O `/forge:setup` tira `Glob` e `Grep` do `allow`, porque não existem como ferramentas no
  Claude Code.
- **Monitor**: a ferramenta Monitor executa comando de shell, então entrou nos matchers da
  guarda do dev, da escrita do orquestrador, da identidade git e do scout. Por quê: era uma
  porta lateral para tudo o que o Bash já barrava.

Correções da mesma versão, achadas no teste ponta a ponta real e numa segunda rodada de
ataque:

- **guarda do scout**: só a pasta tmp do job atual (`$CLAUDE_JOB_DIR/tmp`) é livre, não a de
  qualquer job; sem a variável, só `/tmp` e `/dev/null`. Mesmo nessas pastas, gravar dentro de
  um projeto (pasta com `.git` ou `.forge`) é negado, e `..` ou symlink não escapam.
- **identidade git**: `git init` ou `git clone` seguido de commit no mesmo comando não sai mais
  com a identidade global; o commit exige `git config user.email` local antes dele na mesma
  sequência (ou `-c user.email`/`GIT_COMMITTER_EMAIL`). O nome do git vindo de substituição
  (`$(which git) commit`, crase, `command -v`) também é conferido. E o commit dado com o shell
  fora de repo (ou em outro repo) não escapa mais pela volta à pasta base: quando o
  `volta-pasta-base` vai reescrever o comando para `cd <pasta base> && ...`, a identidade é
  conferida também lá. Por quê: a guarda olhava só a cwd do payload, achava "não é repo" e
  deixava passar um commit que rodava no repo do projeto com a identidade global.
- **textos**: o tester faz teste de mutação numa cópia e guarda rascunho fora da árvore do
  projeto; o `/forge:setup` avisa que as permissions só valem com a pasta marcada como
  confiável; o Fluxo 3 deixa claro que até pergunta de uma frente só passa pelo
  `forge:investigar`; o `/forge:new` grava a identidade local antes do commit inicial.
- **require-tester**: o veredito em prosa só vale numa linha própria, fora de cerca de código e
  de citação, e sem o modelo `PASSOU|FALHOU|BLOQUEADO` nem `PASSOU-parcial`. JSON que tentou
  reprovar não é vencido pela prosa, e mais de um objeto com a chave `"veredito"` só aprova se
  todos forem PASSOU válido. `StructuredOutput` de rodada antiga não decide a atual. Reteste com
  o mesmo texto depois de entrega nova conta. Só `tester` e `forge:tester` aprovam, com as
  variações de caixa e hífen do próprio Forge; `:tester` e `outro:tester` ficam de fora. Por
  quê: uma linha citada, um modelo copiado ou um segundo JSON forjado bastavam para aprovar.
- **scout e raiz**: as guardas reconhecem `trap`, `function`, `coproc`, `busybox`/`toybox` e
  `rtk lint`/`rtk proxy`. Verbos de leitura que gravam por opção contam como escrita:
  `git diff/show/log --output`, `git archive -o`, `git format-patch`, `sort -o`, `tree -o`,
  `eslint -o`, e `eslint --fix`, `ruff format`, `ruff check --fix`, `prettier --write`,
  `vitest -u` e `jest -u`, também via `pnpm exec`, `uvx` e `npx`.
- **raiz**: a guarda de escrita avalia também a cwd física e o destino do volta-pasta-base, o
  que fecha o escape por symlink.
- **dev**: é barrado no Monitor por WebSocket e em `nc`/`ncat`/`netcat`/`socat` contra a app
  local.
- **perf**: a guarda do scout ganhou um atalho em shell e só sobe o Python para payload de
  scout; a guarda de escrita da raiz só carrega o cálculo da pasta base quando precisa dele.
- **docs**: o scout lê outra branch por `git clone -b` ou `git show <branch>:<arquivo>`.
- **comando injetado por skill**: as guardas de shell (escrita da raiz, scout, identidade git e
  dev sem servidor) valem também no `` !`cmd` `` de um SKILL.md, que dispara
  `PreSkillShellCommand` e não `PreToolUse` (Claude Code 2.1.332+). As guardas de segurança, nos
  dois eventos, passam a falhar fechadas com `onFailure: "block"` (2.1.295+): guarda que quebra
  ou estoura o tempo nega a ação. Os hooks de conforto seguem com falha aberta. Por quê: o
  comando de uma skill rodava sem passar por guarda nenhuma, e uma guarda quebrada deixava tudo
  passar.


Rodada de fechamento, achada pela bateria de ataque seguinte e pelo teste de volume:

- **Payload pelo stdin**: `Write` ou `Edit` acima de 128 KiB não trava mais. O corpo do hook
  passou a `deny-orchestrator-code-edits.py`, que lê o stdin; `rtk-root`, `subagent-turn-budget`
  e `rtk-bash-delegate` passam o payload por here-string. Por quê: o payload ia por variável de
  ambiente, estourava o limite do `execve` (saída 126) e, com `onFailure: block`, bloqueava toda
  escrita grande de qualquer papel. Nos hooks que falhavam abertos, o teto de turnos nem contava
  a escrita.
- **Núcleo de shell** (`lib/shell_tokens`): heredoc lido como o shell lê, em uma passada linear
  (`<<` só abre fora de aspas, comentário, crase, `${}` e aritmética; delimitador é a palavra
  inteira; sem terminador vira ilegível). NUL em `$'..'` corta a palavra, e chaves
  (`{a,b}`, `{1..3}`) viram as alternativas. Por quê: um heredoc mal lido escondia as linhas
  seguintes de todas as guardas, e `tee /tmp/{x,../repo/src/a.ts}` escapava.
- **Núcleo de shell ampliado**: o núcleo passou a cobrir mais formas de comando. Entram `\<NL>`
  e `$"..."`, os envoltórios `ssh HOST`, `nix-shell`, `noglob`, `nocorrect`, `repeat`,
  `cross-env`, `dotenv` e `strace`, os pares `doppler`, `op`, `mise`, `direnv`, `saml2aws`,
  `dotenvx`, `infisical` e `aws-vault`, `rtk run` e `source <(...)`. O `parallel` acrescenta o
  item ao comando e `expande_comandos` anota o que não leu (`ilegiveis`). `variantes_do_comando`
  saiu da guarda de escrita e é API do núcleo; escrita e identidade importam de lá.
- **Falha fechada, saída única** (`lib/saida_hook`): as guardas negam e falham pelo mesmo
  módulo, com o mesmo texto de motivo.
- **Commit no repositório certo**: `git` que grava em `projects/<nome>` sem `.git` próprio
  nega em subagente e na raiz; `/forge:new`, `/forge:forge` e o orquestrador usam `test -d .git`.
- **Variáveis e formatadores na escrita do orquestrador**: as variáveis do comando e do
  ambiente são trocadas pelo valor (`F=x; > $F`, `for f in src/*.ts; sed -i "$f"`). Alvo que
  segue dinâmico nega quando a parte literal cai na raiz. Formatadores sem `--check` (`black`,
  `cargo fmt`, `go fmt`, `biome --write`, `deno fmt`, `pnpm run format`) contam como escrita, `mv`
  conta as fontes (decisão intencional: `mv src/a.ts /tmp/a.ts` na raiz é negado, pois tirar código de
  produto da árvore equivale ao `rm`) e nada grava sob a pasta de estado dos hooks. Por quê: o orquestrador gravava
  código por alvo dinâmico e apagava o estado do `require-tester`, o que calava o Stop.
- **Identidade com caminho dinâmico**: repo vindo de variável, de `$(git rev-parse
  --show-toplevel)` ou de worktree criada no mesmo comando é conferido; caminho que segue
  dinâmico nega pedindo caminho literal; pasta inexistente vale pelo ancestral. `npm`, `pnpm` e
  `yarn version` sem `--no-git-tag-version` contam como `git commit`. A identidade apagada e o
  repo certo também olham o comando com as variáveis já trocadas.
- **`require-tester`, PASSOU sem citação (F-8)**: o PASSOU cujo briefing não cita arquivo cobre
  a entrega-âncora e as que mexeram nos mesmos arquivos, não mais todas, inclusive a de outro dev
  em arquivos disjuntos. Da 2ª rodada em diante o PASSOU só vale com tool_use de trabalho:
  repetir o JSON a uma pergunta do coordenador não valida entrega nova.
- **Dev sem servidor**: nega cliente HTTP em localhost com porta em variável, código inline
  (`python -c`, `node -e`, `bun -e`, `deno eval`) citando host local, `docker compose up`,
  `docker run` com porta publicada, alvos `dev`/`serve`/`start`/`up` de `make`/`just`/`task` e
  scripts `server`/`api`/`backend`/`web`. Com `ssh` e `nix-shell`, o servidor remoto também
  vale. Os papéis passam por `lib/papeis`.
- **`PreSkillShellCommand` com `Bash|PowerShell`**: o matcher casa os dois, como a doc pede. As
  guardas de shell (escrita da raiz, scout, identidade git e dev) saem em silêncio no
  PowerShell.
- **Estado do tester protegido do scout**: sem `XDG_RUNTIME_DIR`, a pasta `forge/` em `/tmp`
  também é negada ao scout. Por quê: o scout podia apagar o estado do `require-tester`.
- **`code-edits` com `tool_input` estranho**: `file_path` numérico ou em lista nega a raiz com
  motivo próprio, em vez de `TypeError`; o subagente segue livre. `tool_input` que não é
  objeto vira `{}`.

Rodada 5, identidade git:

- **Verbo real**: alias (de `-c`, `GIT_CONFIG_*`, do repo ou do global), alias `!` reanalisado e
  binário do git-core viram o verbo que o git roda. Verbo desconhecido (`git lfs`, `git flow`) em
  repo sem identidade local nega, com a mensagem `git config user.email` no repo.
- **Identidade no ambiente**: `GIT_COMMITTER_EMAIL` sozinho nega (o autor continua global);
  `GIT_CONFIG_KEY_n=user.email` conta como identidade.
- **Fábrica**: pathspec ou `GIT_DIR` que levam arquivo de projeto sem `.git` ao repo da fábrica
  negam; caminho dinâmico numa fábrica nega para todo verbo que grava; `init` condicional estrito.
- **Caminhos**: `$PWD`, `$(pwd)` e `$(git rev-parse --show-toplevel)` são resolvidos. O repo que
  `xargs -I{}`, `-i` ou `--replace=R` lê do stdin (`<<<` inclusive) nega, mesmo com cwd fora dele.

Rodada 6:

- **Núcleo de shell**: o `cd` dentro de subshell volta ao fechar; `pushd` e `popd` funcionam como
  pilha; o prefixo `VAR=x` chega ao corpo de `bash -c`; `fd -x` é analisado; `find -fprint`
  expõe o alvo de escrita.
- **Scout**: allowlist do `gh` (`pr checkout` negado, graphql com variável liberado); shell que
  lê arquivo ou saída é analisado; `curl | sh` negado; athena com `EXPLAIN ANALYZE` só seguido
  de `SELECT`.
- **Inline** (`lib/interpretador_inline`): `os.system`, `subprocess` e `child_process` que
  gravam são pegos. Vale também para o orquestrador.
- **Identidade**: `git config user.email` seguido de `git commit` no mesmo comando vale; `init`
  condicional estrito; NUL nega.
- **Dev**: `pm2`, `foreman`, `node --run`, `npm-run-all` e `concurrently` negados; `nc -z`,
  serviço de apoio por padrão, `docker run` de apoio, seed e migração em `server/` ou `api/`
  liberados. No `docker run`/`podman run`, `-h` é hostname, não pedido de ajuda.
- **Tester** (`require-tester`): retentativa com arquivos sobrepostos é a mesma tarefa.

Decisões:

- Comando ilegível (aspas desbalanceadas, NUL) nega.
- O scout pode rodar athena com query de leitura.
- `nc -z` em qualquer porta é livre para o dev, porque é só uma sonda.
- Seed e migração em `server/` ou `api/` são liberados para o dev: gravam dados, não sobem
  servidor.
- `GIT_COMMITTER_EMAIL` sozinho nega.
- PASSOU só com `StructuredOutput` não conta como trabalho.

Limites conhecidos:

- PowerShell fica fora das guardas de shell: não há análise de PowerShell, e a chamada passa em
  silêncio.
- O scout pode rodar `git fetch`.
- Python e node num script salvo são analisados por heurística, e alguns gravadores escapam
  (`subprocess` por lista com variável, `pathlib`, `sqlite3`, `to_csv`).
- `rg --pre`, `curl -K`, `python3 -m http.server` e `ssh host 'touch /tmp/x'` não são analisados
  no scout.
- `curl -Q` com comando FTP (ex.: `DELE`) não é analisado no scout.
- O dev acessa a app local por nome que só resolve por DNS (nip.io) ou por variável indefinida.
- O endereço da app local escrito com codificação por porcentagem (`%2e`) ou com ponto ideográfico
  não é reconhecido no dev.
- Ferramentas de carga (`ab`, `wrk`, `hey`) e clientes de rede em `perl`, `ruby`, `php` e
  `openssl` apontados para a app local passam no dev.
- O script `test:e2e`, que sobe a app para o teste, não é barrado no dev. Validar a app de pé é
  papel do tester.
- `docker run --network host`, `compose watch` e `compose start` passam; `compose up` sem
  serviço nomeado nega.
- `cd` em segmento de pipe ou com `&` e `cd -` não são rastreados.
- `git config` seguido de `git commit` dentro de `bash -c`, de subshell ou de bloco não ganha o
  crédito de identidade.
- `bash -n arquivo` é negado no scout.
- Citação só por pasta no briefing do tester é ambígua quando há duas tarefas.
- Executores genéricos (`npm run x`, `make x`, `go run`, `cargo run`, `node dist/index.js`) não
  são barrados no dev: ele precisa rodar a CLI que constrói. Só os alvos e scripts de servidor
  conhecidos caem.

Falsos positivos conservadores (a guarda nega algo inofensivo):

- **Scout**: `git` com alias que aponta para um verbo de leitura; `git archive` para `/tmp`;
  `aws kms decrypt`; redireção para um descritor já aberto (`>&3`); leitura por `/dev/tcp`.
- Papel de outro plugin com sufixo `:scout` recebe a guarda do scout.
- **Dev**: scripts de nome ambíguo como `start:test` e `dev:types` são negados;
  `docker compose -f compose.test.yml up -d` sem serviço nomeado é negado.

Rodada 7 e ajustes:

- **`require-tester`, cinco furos fechados**: com vários blocos JSON no retorno do `dev`, vale o
  último que traga `status`; `arquivos_alterados` em texto vira lista de um item e tipo inválido
  deixa a entrega pendente; `package.json` e outros manifestos com `comandos_para_subir` exigem
  tester; estado `pendente` que é diretório ou symlink quebrado bloqueia como corrompido.
- **Aviso de entrega sem validação**: se o turno termina com entrega já cobrada e ainda pendente, o
  usuário recebe o aviso uma vez por entrega.
- **Falha do hook no `SubagentStop`**: a exceção vai para o stderr e não prende mais o subagente.
- **`forge:executar-lote`**: status novo `FALTA_TESTE`, com `motivo`, para tarefa `teste: nenhum`
  cujo `dev` entregou superfície testável.
- **`/forge:new` e `/forge:fix`**: leem e seguem o fluxo de `commands/forge.md`.
- **Modelos**: Sonnet 5.6 (`dev`, `tester`), Haiku 5.5 (`scout`) e Opus 5.6 só em arquitetura ou
  Loop Travado. `/forge:setup` e `/forge:doctor` conferem a versão mínima. O `forge-tokens` calcula o
  preço por versão do modelo e marca como estimativa o que não está na tabela.
- **Publicação**: CI no GitHub Actions, `scripts/testar.sh` e roteiro em
  [`docs/release.md`](docs/release.md).
