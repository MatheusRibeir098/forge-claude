#!/usr/bin/env bash
# Delegação de comandos Bash de leitura ao `rtk hook claude` — compartilhada entre o hook de
# subagentes (subagent-turn-budget.sh) e o hook da sessão-raiz (rtk-root.sh), para não duplicar
# a allowlist. Ver o comentário no topo de subagent-turn-budget.sh para o porquê da restrição:
# a reescrita troca o comando ANTES da checagem de `permissions`, então delegar tudo faria
# `git push` escapar da regra `ask` e `cat`/`ls`/`find` saírem da allowlist.
#
# SÓ COMANDO SIMPLES: o `rtk hook claude` reescreve TODOS os segmentos de um comando composto, e o
# RTK_OK só olha o início. Sem a trava abaixo, `git status && git push origin main` virava
# `rtk git status && rtk git push origin main` e o push saía da regra `ask Bash(git push:*)`
# (idem `git status; git branch -D x`). Por isso qualquer `; & | < > $ ( ) \`, crase ou quebra de
# linha deixa o comando como está, e `find` com -exec/-delete/-ok/-fprint e `git branch` que apaga/renomeia (-d -D -m -M --delete --move) também.
RTK_OK='^((uv[[:space:]]+run[[:space:]]+|pnpm[[:space:]]+exec[[:space:]]+|npx[[:space:]]+|python3?[[:space:]]+-m[[:space:]]+)?(jest|vitest|pytest|playwright|tsc|ruff|eslint)|git[[:space:]]+(status|diff|show|branch)|find|ls|tree)([[:space:]]|$)'

# Uso: rtk_delegate_if_allowed "$payload" "$RTK_BIN"
# Espera payload de um evento PreToolUse/Bash já confirmado pelo chamador.
rtk_delegate_if_allowed() {
    local payload="$1" rtk_bin="$2"
    [ -x "$rtk_bin" ] || return 0
    local cmd
    cmd=$(python3 -c '
import json, re, sys
try: d = json.loads(sys.stdin.read())
except Exception: raise SystemExit
cmd = ((d.get("tool_input") or {}).get("command") or "").strip()
if re.search(r"[;&|<>$()`\\\n]", cmd) or re.match(r"find\s.*\s-(exec|execdir|ok|okdir|delete|fprint\w*|fls)\b", cmd) \
        or re.match(r"git\s+branch\b.*(\s-[A-Za-z]*[dDmM][A-Za-z]*(\s|$)|\s--(delete|move)\b)", cmd):
    raise SystemExit
print(cmd)
' <<<"$payload")
    if printf '%s' "$cmd" | grep -Eq "$RTK_OK"; then
        printf '%s' "$payload" | "$rtk_bin" hook claude 2>/dev/null || true
    fi
}
