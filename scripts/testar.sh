#!/usr/bin/env bash
# Roda todos os testes dos hooks e dos workflows do plugin forge, um processo por arquivo,
# em paralelo. Sai com 1 se algum falhar. Funciona de qualquer pasta.
#
#   scripts/testar.sh
#   FORGE_TESTES_PARALELOS=1 scripts/testar.sh   # em série (o padrão é o número de núcleos)
#
# Os arquivos podem rodar juntos porque cada um cria as próprias pastas temporárias (mkdtemp) e
# isola o estado dos hooks. Teste novo com caminho fixo em /tmp, /var/tmp ou ~/.claude quebra
# essa premissa.
#
# A exceção é a lista EM_SERIE: testes que medem tempo de relógio e falham quando disputam CPU.
# Eles rodam um de cada vez, depois dos outros.
set -uo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLUGIN="$RAIZ/plugins/forge"
export PYTHONDONTWRITEBYTECODE=1

PARALELOS="${FORGE_TESTES_PARALELOS:-$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN)}"
if ! [[ "$PARALELOS" =~ ^[1-9][0-9]*$ ]]; then
    echo "testar.sh: FORGE_TESTES_PARALELOS deve ser um inteiro positivo (veio '$PARALELOS')" >&2
    exit 2
fi

SAIDAS="$(mktemp -d)"
trap 'rm -rf "$SAIDAS"' EXIT

shopt -s nullglob
testes_python=("$PLUGIN"/hooks/tests/test_*.py)
testes_node=("$PLUGIN"/workflows/tests/*.mjs)

# Sem arquivo encontrado, um "tudo ok" seria falso.
if [ "${#testes_python[@]}" -eq 0 ] || [ "${#testes_node[@]}" -eq 0 ]; then
    echo "testar.sh: nenhum teste encontrado em $PLUGIN" >&2
    exit 1
fi
testes=("${testes_python[@]}" "${testes_node[@]}")

EM_SERIE=" test_shell_tokens.py "

# Cada processo grava a própria saída e o código de saída; quem imprime é só este script,
# depois que todos terminam, então nada se intercala.
rodar_um='
    indice="$1" arquivo="$2"
    case "$arquivo" in
        *.py) interpretador=python3 ;;
        *) interpretador=node ;;
    esac
    "$interpretador" "$arquivo" >"$SAIDAS/$indice.log" 2>&1 </dev/null
    echo "$?" >"$SAIDAS/$indice.codigo"
'
export SAIDAS

# Argumentos: quantos processos por vez; os índices vêm pela entrada padrão, um por linha.
rodar_lote() {
    local indice
    while read -r indice; do
        printf '%s\0%s\0' "$indice" "${testes[$indice]}"
    done | xargs -0 -r -n 2 -P "$1" bash -c "$rodar_um" rodar_um
}

juntos=()
separados=()
for indice in "${!testes[@]}"; do
    case "$EM_SERIE" in
        *" ${testes[$indice]##*/} "*) separados+=("$indice") ;;
        *) juntos+=("$indice") ;;
    esac
done
printf '%s\n' "${juntos[@]}" | rodar_lote "$PARALELOS"
if [ "${#separados[@]}" -gt 0 ]; then
    printf '%s\n' "${separados[@]}" | rodar_lote 1
fi

# Contagem que o próprio teste imprime: "N/M casos|cenários passaram" ou o "Ran N tests" do unittest.
contagem() {
    local linha
    linha="$(command grep -E '^[0-9]+/[0-9]+ (casos|cenários) passaram' "$1" | tail -n 1)"
    if [ -z "$linha" ]; then
        linha="$(command grep -E '^Ran [0-9]+ tests?' "$1" | tail -n 1)"
    fi
    printf '%s' "${linha:-sem contagem}"
}

falhas=0
for indice in "${!testes[@]}"; do
    nome="${testes[$indice]#"$RAIZ"/}"
    log="$SAIDAS/$indice.log"
    # Sem arquivo de código o processo nem terminou: conta como falha.
    if [ "$(cat "$SAIDAS/$indice.codigo" 2>/dev/null)" = "0" ]; then
        printf 'ok     %s  (%s)\n' "$nome" "$(contagem "$log")"
        continue
    fi
    falhas=$((falhas + 1))
    printf 'FALHA  %s  (%s)\n' "$nome" "$(contagem "$log")"
    echo "---- saída de $nome"
    cat "$log"
    echo "---- fim de $nome"
done

total="${#testes[@]}"
echo
echo "$((total - falhas))/$total arquivos de teste passaram"
[ "$falhas" -eq 0 ]
