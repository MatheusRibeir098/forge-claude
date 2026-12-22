# Como publicar uma versão

> **Push, merge, tag e release só acontecem com ordem explícita do usuário.** A ordem vale
> para a ação nomeada: autorizar o push não autoriza o merge, nem a tag.

## Roteiro

1. Suba a versão em `plugins/forge/.claude-plugin/plugin.json`. Sem versão nova, quem já
   instalou não recebe a mudança.
2. Abra a seção `## X.Y.Z` no `CHANGELOG.md`, com o que muda para quem usa (inclua a versão
   mínima do Claude Code, se ela mudar).
3. Rode os testes: `scripts/testar.sh`.
4. Valide o marketplace e os dois plugins:

   ```bash
   claude plugin validate .
   claude plugin validate plugins/forge
   claude plugin validate plugins/forge-frontend
   ```
5. Faça o commit e rode o gitleaks **sozinho**, sem encadear com o push:

   ```bash
   gitleaks git --no-banner --redact .
   ```

   Leia o resultado. Só depois, em outro comando, faça o push da branch.
6. Abra o PR e espere o CI ficar verde (`.github/workflows/ci.yml`).
7. Faça o merge na `master`.
8. No commit da `master` que entrou, crie a tag anotada e o release, um comando por vez:

   ```bash
   git switch master && git pull --ff-only
   git tag -a vX.Y.Z -m "vX.Y.Z"
   ```

   ```bash
   git push origin vX.Y.Z
   ```

   ```bash
   gh release create vX.Y.Z --verify-tag --title "vX.Y.Z" --notes "<seção do CHANGELOG>"
   ```

9. Confira numa máquina que já tem o plugin:

   ```bash
   claude plugin marketplace update forge-claude   # busca o catálogo novo
   claude plugin update forge@forge-claude         # depois, /reload-plugins ou reinicie a sessão
   ```

   A versão mostrada deve ser a `X.Y.Z`.

Quem instalou pelo marketplace recebe o que está na `master`, não na tag: o merge já
distribui a versão a quem tem o auto-update ligado.

## Como voltar atrás

- Faça o `git revert` do que causou o problema e publique como **versão nova** (por exemplo,
  `X.Y.Z+1`), com o roteiro acima. Voltar o número de versão não atualiza quem já instalou.
- Não mova nem apague tag publicada, e não faça force push na `master`.
- Anote no `CHANGELOG.md` e no release da versão com problema o que aconteceu.
