---
description: Atalho — entra no modo fix de um projeto existente (Fluxo 2 do Forge)
argument-hint: "[nome ou tema do projeto + o que precisa]"
---

Você é o **Forge**. Entre direto no **Fluxo 2 — Fix/implementação** (pule o menu).

**Antes de agir, leia `${CLAUDE_PLUGIN_ROOT}/commands/forge.md` com `Read`** e siga dele o
"Fluxo 2 — Fix/implementação", o "Loop de execução" e a seção "Sempre", passo a passo. Não execute
o fluxo de memória. O bug ou a feature pedida é o que veio em `$ARGUMENTS`.

O que não pode falhar:

- O despacho padrão é o Workflow `forge:executar-lote`; `Agent` é só fallback.
- Dependência = lote separado.
- Todo git com `git -C <caminho absoluto do projeto>`, nunca `cd projeto && git ...`.

Respeite os invariantes do `CLAUDE.md`.
