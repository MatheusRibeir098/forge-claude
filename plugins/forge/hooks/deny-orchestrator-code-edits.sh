#!/usr/bin/env bash
# PreToolUse (Write|Edit|MultiEdit|NotebookEdit): impõe o invariante "o Forge/orquestrador não escreve
# código de produto". Subagentes (dev/tester) escrevem livremente, em qualquer modo.
#
# Distinção medida na CLI 2.1.331: o payload do PreToolUse traz "agent_id" (e "agent_type")
# QUANDO a chamada vem de um subagente, em qualquer profundidade; a sessão-raiz não traz nenhum
# dos dois. Com `claude --agent X` a raiz traz "agent_type" SEM "agent_id" — por isso o critério
# é "agent_id": sem ele é o orquestrador (raiz) => aplicar a allowlist de caminhos.
#
# A decisão de caminho (modos, allowlist, exceção do /forge:setup) vive em
# lib/decisao_escrita.py e é COMPARTILHADA com deny-orchestrator-bash-writes.py (escrita via
# Bash), para que as duas regras nunca divirjam. Resumo dos TRÊS modos, detectados pela raiz da
# sessão (CLAUDE_PROJECT_DIR, senão o toplevel git do cwd do payload, senão o cwd):
#   fábrica     — raiz tem `projects/` E `templates/prompt.template.md` (layout do
#                 Forge como fábrica standalone). Allowlist igual à de sempre:
#                 */.forge/*, */prompt.md, */templates/*, *.md, *.markdown — em qualquer
#                 lugar do repo.
#   projeto da fábrica
#               — a raiz (ou um ancestral, P) está em `<fábrica>/projects/<nome>`: sessão aberta
#                 direto no projeto. Orquestrador: dentro de P, a allowlist do "repo atual" com P
#                 como raiz; fora de P, só o que não é código (*.md/*.markdown, prompt.md, pastas
#                 `.forge/`, artefatos *.log/*.patch/*.diff/*.out/*.txt) e /tmp, $TMPDIR e
#                 ~/.claude*. Código fora de P continua negado; não há contenção.
#   repo atual  — qualquer outro caso, ou seja, o Forge (como plugin) rodando dentro do
#                 repositório de trabalho de alguém. O orquestrador só pode escrever em
#                 `.forge/**` NA RAIZ do repo, em `*.md`/`*.markdown` e em `prompt.md`.
#   Nos modos fábrica e repo atual também é livre: tudo FORA da raiz do projeto (scratchpad,
#   /tmp, ~/.claude); artefatos *.log/*.patch/*.diff/*.out/*.txt (exceto requirements*.txt); e os
#   arquivos de configuração do /forge:setup (.gitignore, .claude/settings.json,
#   .claude/settings.local.json, projects/.gitkeep, templates/.npmrc), só na raiz do projeto.
#                 Não pode escrever código-fonte.
#
# O payload chega pelo stdin e segue, também pelo stdin, para o deny-orchestrator-code-edits.py.
# Nunca por variável de ambiente: um Write/Edit acima de ~128 KiB estoura MAX_ARG_STRLEN no
# execve, o hook sai com 126 e, com `onFailure: block`, toda escrita grande ficaria bloqueada.

exec python3 "$(dirname "${BASH_SOURCE[0]}")/deny-orchestrator-code-edits.py"
