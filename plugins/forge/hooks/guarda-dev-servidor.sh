#!/usr/bin/env bash
# Atalho barato da guarda do `dev` (mesma ideia do subagent-turn-budget.sh).
#
# POR QUE: o matcher cobre todo Bash, Monitor, WebFetch e `mcp__*`, inclusive os da sessão-raiz.
# A raiz não tem `agent_id` no payload e o guarda-dev-servidor.py a ignoraria, mas só depois de
# pagar a partida do `python3` (~60–80 ms) em cada chamada. Sem a chave no texto, sai aqui.
# Conferir a substring é seguro: se ela aparecer só dentro de um comando da raiz, o Python
# decide do mesmo jeito.
payload=$(cat)
case "$payload" in
    *'"agent_id"'*) ;;
    *) exit 0 ;;
esac
exec python3 "$(dirname "${BASH_SOURCE[0]}")/guarda-dev-servidor.py" <<<"$payload"
