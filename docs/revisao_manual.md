# Revisão individual persistente de candidatos

O terminal permite importar candidatos, consultar fichas, anexar um link
declarado, aprovar/rejeitar/aguardar e recuperar tudo ao reabrir. No modo padrão,
não consulta serviços, não lê `.env`, não importa publicadores e não acessa o banco
operacional. Decisões continuam declarações humanas, sem autoridade de envio.
O novo fluxo de prévia/exportação e a solicitação operacional explicitamente
habilitada estão descritos em [fluxo_semiautomatico.md](fluxo_semiautomatico.md).
A política separada de [publicação assistida](publicacao_assistida.md) reutiliza
as fichas, com conferência recente e confirmação própria. Fica desabilitada por
padrão e não transforma decisões de revisão em evidências comerciais.

## Abrir e importar no PowerShell

Na raiz do projeto, use um diretório dedicado chamado exatamente `revisao_manual`:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\revisao_manual.py --diretorio-revisao .\revisao_manual
```

São criados `revisao_manual.sqlite3` e o marcador `.revisao-manual-v1`
nesse diretório. O marcador, o identificador SQLite e o esquema conhecido são
conferidos antes das operações. Banco existente sem marcador não é adotado,
migrado ou substituído. Não forneça o diretório `data`. Links simbólicos,
junctions e hardlinks nos caminhos protegidos são recusados. A pasta dedicada
é ignorada pelo Git; não a use para guardar segredos. A interface atual acrescenta
uma tabela de prévias no próprio banco dedicado (versão 2); fichas e decisões
da versão 1 são preservadas. Não há alteração do banco operacional.

Para importar um relatório **público e já obtido**, salve apenas seu JSON em um
arquivo `candidatos*.json` ou `coleta*.json`. Não use `.env`, respostas OAuth,
HAR, logs privados, headers, cookies ou arquivos de configuração. O formato é
o mesmo `{"ofertas": [...]}` de `PerfilColeta.resumo()`, inclusive quando há
outros diagnósticos. Somente os campos públicos permitidos da oferta são guardados.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\revisao_manual.py --diretorio-revisao .\revisao_manual --importar .\revisao_manual\candidatos.json
```

Também pode importar dentro da sessão: `importar C:\caminho\candidatos.json`.
Use aspas duplas em caminhos com espaços. Não é executada uma coleta. São
aceitos UTF-8 com ou sem BOM e até 1 MiB/1.000 ofertas por arquivo. JSON duplicado,
não finito, excessivamente aninhado ou lote com oferta inválida é recusado sem
importação parcial. Esta versão admite até 1.000 candidatos e 1 MiB por registro
completo, incluindo decisões; não apaga histórico para atingir limites.

## Usar a sessão persistente

```text
listar pendentes
listar aprovados
listar rejeitados
listar todos
buscar fone Bluetooth
ver 1
bloqueios 1
link 1
APROVAR MANUALMENTE 1
REJEITAR 1
AGUARDAR 1
sair
```

`ver ID` apresenta nome, preço observado em BRL, vendedor, Product ID, Item ID,
variação e instante UTC. `url_original` guarda o endereço compatível da coleta,
sem tracking ou campos livres; não é cópia integral da navegação. Se ausente,
inseguro ou incompatível, fica `null`. `url` é a referência reconstruída dos IDs,
apresentada separadamente. Nenhuma delas comprova vendedor, estoque ou preço.
As informações ainda não verificadas ficam explícitas na ficha.

`buscar TERMO` prioriza relevância nas fichas já existentes, sem alterar decisões.
`bloqueios ID` explica pendências comerciais sem consultar a operação. Prévias e
exportações usam apresentação para consumidores, com identificação publicitária,
preço destacado em linha própria e aviso de disponibilidade; IDs e horário UTC
continuam apenas na ficha interna. Veja o guia do fluxo para os limites da seleção
e as fontes independentes que ainda faltam antes do envio operacional.

`link ID` solicita o link público meli.la gerado manualmente, a declaração
`GERADO_NA_FERRAMENTA_OFICIAL` e, opcionalmente, a URL posterior pública observada.
Os campos são visíveis. Não cole autenticação ou credenciais. O validador
existente rejeita destinos incompatíveis; dados ausentes mantêm a homologação
pendente. Um link declarado pendente pode ser anexado sem inventar comissão.

Cada decisão mostra a ficha atual e exige ação e número individualmente, por
exemplo `APROVAR MANUALMENTE 1`. Aprovar também exige `SIM` em todas as
conferências. Observações devem ser públicas, sem segredos. São guardadas no
histórico, mas o terminal não reecoará esse texto livre; mostra que há notas
registradas. A API `ficha(id)` mantém as notas disponíveis em `decisoes`.

Digite `sair` e reabra com o primeiro comando, **sem importar novamente**.
Decisões, notas públicas, snapshots revisados e links são recuperados do banco.
`Ctrl+C` antes da confirmação não aprova. Se houver erro ao confirmar, reabra a
ficha antes de repetir; não há retry automático. Preserve juntos o banco e seu
marcador. Inicialização incompleta ou arquivos inesperados bloqueiam a abertura,
sem reparo automático, exclusão ou recriação silenciosa.

## Duplicações e alterações

O mesmo anúncio/vendedor/variação mantém um único ID. Reimportar a mesma captura
não duplica nem apaga decisões. Vendedores ou variações diferentes não se misturam.
Captura antiga não substitui uma recente; preços contraditórios no mesmo
instante são recusados. Com identidades ausentes, só uma cópia integralmente
idêntica é deduplicada, sem adivinhar equivalências.

Mudança de preço, produto, vendedor, variação, nome, URL ou link invalida a
aprovação anterior. Mudança da oferta também descarta o link vinculado.
Atualização somente do instante preserva decisão/link, mas muda a versão da
ficha. Duas telas/execuções não podem consumir a mesma ficha para duas decisões:
cada gravação relê o estado atual em transação. O histórico anterior é preservado.
Toda nova versão da ficha invalida uma prévia anterior, inclusive quando a
mudança somente do instante preserva a decisão humana da ficha.

A fila não cria histórico comercial nem substitui `persistencia_observacoes`.
Preços continuam OBSERVADOS, sem descontos ou menor preço inventados.
`comercial_verificado=false`, `publicacao_autorizada=false` e
`comissao_comprovada=false` permanecem após aprovação manual.

## Exemplo exclusivamente fictício

Salve como `candidatos-ficticios.json` este conteúdo. Os IDs são fictícios e não
representam recomendação de compra:

```json
{
  "ofertas": [{
    "nome": "Fone EXCLUSIVAMENTE FICTÍCIO",
    "preco": 100.0,
    "moeda": "BRL",
    "product_id": "MLB900001",
    "item_id": "MLB900002",
    "vendedor": 100,
    "variacao": {"id": null},
    "observado_em": "2026-11-17T12:00:00+00:00",
    "url": "https://www.mercadolivre.com.br/p/MLB900001?wid=MLB900002"
  }]
}
```

`tests/test_revisao_persistente.py` demonstra importar, anexar link fictício,
aprovar, encerrar um processo e recuperar a ficha em **outro interpretador**,
usando banco temporário e integrações externas bloqueadas.

## API reutilizável

```python
from revisao_manual import FilaRevisaoPersistente

fila = FilaRevisaoPersistente(diretorio_exclusivo_chamado_revisao_manual)
ids = fila.adicionar_coleta(resultado_publico_do_coletor_ja_encerrado)
ficha = fila.ficha(ids[0])
pendentes = fila.listar("CANDIDATO_PENDENTE_REVISAO")
```

A classe reutiliza as regras de `FilaRevisao`, sem uma segunda lógica de
aprovação. Abre/fecha conexão por operação e usa `BEGIN IMMEDIATE` nas gravações.
Persistência durante coleta ativa é recusada; os limites e o isolamento do
coletor permanecem inalterados. Nenhum fornecedor de evidências é instalado.

## Validação da entrega anterior da fila persistente

- 34 testes novos; 131 testes direcionados finais aprovados.
- Suíte completa: 867 testes aprovados (833 anteriores + 34 novos).
- Fluxo confirmado em dois processos independentes, somente com banco temporário.
- `git diff --check` sem erros. Nenhuma chamada externa ou publicação foi executada.

Uma execução intermediária encerrou o Python com falha nativa `0xC0000005` em
testes antigos de afiliados, sem causa determinada. Sem desativar barreiras,
a repetição com diagnóstico nativo e a suíte completa passaram. Essa ocorrência
não é apresentada como defeito corrigido do aplicativo.

## Ensaio anterior em memória, preservado

`FilaRevisao()` continua descartável, sem gravações. Ao sair do ensaio abaixo,
suas fichas e decisões são descartadas; isso não afeta a fila persistente.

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
HTTP simulado. A opção `--diretorio-revisao` do supervisor permite importar o
resultado após encerrar o worker, sem salvar/manipular um JSON intermediário;
ela não foi executada com coleta real nesta entrega.

`atualizar(id, oferta)` invalida a aprovação quando a ficha muda. Cada decisão
exige o contexto da ficha atual, ação e confirmação individual, guardando na
sessão as decisões anteriores. Não existe aprovação coletiva. A exportação
manual de texto não cria autorização para publicadores. Uma nova captura
idêntica não duplica a ficha.

## Link declarado anexado à ficha

`FilaRevisao.anexar_link_declarado(id, link_curto, contexto=..., ...)` reutiliza
`homologar_afiliado.avaliar_link_manual`, incluindo o percurso social/produto
declarado opcional. Não importa `afiliado.py`, não lê configuração, não abre
navegador e não gera links. O link permanece uma declaração, mesmo que os IDs
sejam compatíveis. Não prova atribuição, anúncio específico ou comissão.

Um vínculo novo exige nova revisão; atualizar os dados da oferta descarta o
vínculo anterior. Só o link curto validado e os códigos de diagnóstico entram
na ficha; URLs posteriores completas e JSON bruto não são armazenados.
Esta ligação é uma API local reutilizada pela sessão persistente. O ensaio de terminal
continua com uma única oferta fictícia e não solicita nem gera links reais.
