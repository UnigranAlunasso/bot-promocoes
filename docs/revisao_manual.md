# Revisão manual de candidatos — ensaio local

Esta etapa é uma sessão em memória: não consulta serviços, não lê configuração,
não grava banco e não altera a fila de publicação. Ao encerrar o processo, as
fichas e decisões são descartadas. Persistência e ligação operacional ficam para
uma revisão futura; aprovação manual não permite envio em nenhum canal.

Para experimentar uma única ficha exclusivamente fictícia no PowerShell:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\revisao_manual.py --ensaio
```

O terminal mostra nome, preço observado, identificadores disponíveis, link de
catálogo direcionado pelo Item ID e tudo que não foi comprovado. O link não prova
que a página exibirá o mesmo vendedor, anúncio ou preço. Confira-os separadamente.
Os IDs do ensaio são fictícios; não os trate como recomendação de compra.

Escolha exatamente `APROVAR MANUALMENTE`, `REJEITAR` ou `AGUARDAR`. Para aprovar,
responda `SIM` às conferências de anúncio, preço, vendedor, disponibilidade,
reputação e variação. Registre observações sem segredos. Confirme individualmente
com a ação e o número da ficha, por exemplo `APROVAR MANUALMENTE 1`.

As conferências são `DECLARACAO_HUMANA`. O grau permanece `OBSERVADO`, com
`comercial_verificado=false` e `publicacao_autorizada=false`, inclusive após
aprovação manual. Histórico não é criado e não se calculam desconto, economia ou
menor preço. Conferência humana não é garantia antifraude.

Para aproveitar o coletor existente, `FilaRevisao.adicionar_coleta(resultado)`
recebe a lista `ofertas` já normalizada por `PerfilColeta`. Não executa coleta nem
chama `/items` ou `/items/bulk`. Cada ficha usa uma cópia restrita dos dados; flags
da oferta e declarações livres não se tornam provas da API. A triagem operacional
não é relaxada. Os testes demonstram essa passagem usando o coletor existente com
HTTP simulado; nenhuma coleta real foi ligada automaticamente a esta sessão.

`atualizar(id, oferta)` invalida a aprovação quando a ficha muda. Cada decisão
exige o contexto da ficha atual, ação e confirmação individual, guardando na
sessão as decisões anteriores. Não existe aprovação coletiva nem exportação para
os publicadores. Uma nova captura idêntica não duplica a ficha.

## Link declarado anexado à ficha

`FilaRevisao.anexar_link_declarado(id, link_curto, contexto=..., ...)` reutiliza
`homologar_afiliado.avaliar_link_manual`, incluindo o percurso social/produto
declarado opcional. Não importa `afiliado.py`, não lê configuração, não abre
navegador e não gera links. O link permanece uma declaração, mesmo que os IDs
sejam compatíveis. Não prova atribuição, anúncio específico ou comissão.

Um vínculo novo exige nova revisão; atualizar os dados da oferta descarta o
vínculo anterior. Só o link curto validado e os códigos de diagnóstico entram
na ficha; URLs posteriores completas e JSON bruto não são armazenados.
Esta ligação é uma API local, exercitada pelos testes. O ensaio de terminal
continua com uma única oferta fictícia e não solicita nem gera links reais.
