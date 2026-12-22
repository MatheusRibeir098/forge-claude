#!/usr/bin/env bash
# Só Bash, não Monitor: o Monitor transmite a saída linha a linha como eventos e o rtk a
# compactaria; decisão documentada no volta-pasta-base.py.
# Encadeia o `rtk hook claude` também para a sessão-raiz (o orquestrador conversando direto
# com o usuário) — subagent-turn-budget.sh já faz isso para dev/tester/scout/etc, mas ignora
# de propósito quem não tem agent_id no payload (ver o comentário lá). Este hook cobre só essa
# lacuna; não repita a delegação para subagentes aqui, ou dois hooks disputariam o mesmo
# veredito de permissão no mesmo evento Bash.

payload=$(cat)
# rtk é opcional: $FORGE_RTK_BIN > `rtk` no PATH > vazio (degrada em silêncio — ver
# rtk_delegate_if_allowed em lib/rtk-bash-delegate.sh, que só delega com binário executável).
RTK_BIN="${FORGE_RTK_BIN:-$(command -v rtk 2>/dev/null || true)}"

agent_id=$(python3 -c '
import json, sys
try: d = json.loads(sys.stdin.read())
except Exception: raise SystemExit
print(d.get("agent_id") or "")
' <<<"$payload")

# Tem agent_id => subagente, já tratado em subagent-turn-budget.sh.
[ -n "$agent_id" ] && exit 0

# Composição com volta-pasta-base.py: hooks PreToolUse rodam em paralelo e duas reescritas de
# `updatedInput` se anulariam. Com a cwd fora da raiz, quem escreve é o volta-pasta-base.py
# (que chama este script com FORGE_VOLTA_COMPOSE=1 para obter o comando já com rtk e prefixa
# o `cd`). Aqui, nesse caso, ficamos calados.
if [ -z "${FORGE_VOLTA_COMPOSE:-}" ] && [ -n "${CLAUDE_PROJECT_DIR:-}" ]; then
    cwd_fora_da_raiz=$(FORGE_LIB_DIR="$(dirname "${BASH_SOURCE[0]}")/lib" python3 -c '
import json, os, sys
try: d = json.loads(sys.stdin.read())
except Exception: raise SystemExit
sys.path.insert(0, os.environ["FORGE_LIB_DIR"])
from pasta_base import destino_da_volta
cwd = d.get("cwd")
# mesmo critério do volta-pasta-base.py (inclusive worktrees): se ele vai reescrever, cedemos
if isinstance(cwd, str) and cwd and destino_da_volta(cwd, os.environ["CLAUDE_PROJECT_DIR"]) is not None:
    print("1")
' <<<"$payload")
    [ -n "$cwd_fora_da_raiz" ] && exit 0
fi

source "$(dirname "${BASH_SOURCE[0]}")/lib/rtk-bash-delegate.sh"
rtk_delegate_if_allowed "$payload" "$RTK_BIN"
exit 0
