#!/usr/bin/env bash
# Atalho barato da guarda do scout (mesma ideia do guarda-dev-servidor.sh).
#
# POR QUE: o matcher cobre todo Bash, Monitor, Write e Edit de qualquer papel, e o
# guarda-scout.py paga a partida do python3 e a carga dos módulos (~65 ms) antes de ver o
# agent_type. Só sobe o Python quando o payload pode ser de scout: tem a chave "agent_type" e a
# palavra scout, em qualquer caixa. Na dúvida (um escape \u, que poderia esconder a chave ou a
# palavra), o Python decide, e a falha continua fechada para o scout.
payload=$(cat)
shopt -s nocasematch
case "$payload" in
    *'\u'*) ;;
    *'"agent_type"'*scout*|*scout*'"agent_type"'*) ;;
    *) exit 0 ;;
esac
exec python3 "$(dirname "${BASH_SOURCE[0]}")/guarda-scout.py" <<<"$payload"
