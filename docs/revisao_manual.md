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

## Entrada estruturada de ofertas externas

Use o adaptador local para avaliar dados públicos estruturados que uma fonte
autorizada forneceu. O exemplo usa somente uma fila em memória.

```python
from entrada_ofertas import adaptar_oferta_externa
from revisao_manual import FilaRevisao

resultado = adaptar_oferta_externa({
    "nome": "Fone fictício",
    "preco": 120.50,
    "moeda": "BRL",
    "url": "https://www.mercadolivre.com.br/p/MLB100?wid=MLB200",
    "observado_em": "2026-11-18T10:00:00-04:00",
    "origem": "manual",
})
if resultado["lote_revisao"] is not None:
    fila = FilaRevisao()
    ids = fila.adicionar_coleta(resultado["lote_revisao"])
```

As origens reconhecidas são `manual`, `telegram` e `feed_parceiro`. São
declarações do chamador. Os campos opcionais são `product_id`, `user_product_id`,
`item_id`, `seller_id` e `variation_id`. A data exige fuso horário.

O resultado separa identidades do caminho, query e fragmento. A projeção exige
um produto `MLB` no caminho `/p/` e o anúncio na query por `wid`, `item_id`
ou `pdp_filters`. Identidades conflitantes bloqueiam a projeção. Um anúncio
indicado somente no fragmento fica pendente, assim como um `MLBU` ou um link
direto de anúncio que a ficha atual não consegue representar. Parâmetros de
rastreio reconhecidos são removidos. Seletores desconhecidos deixam o caso
pendente para conferência.

O vendedor indicado em filtro permanece nos metadados do resultado. Somente
um vendedor declarado no campo estruturado preenche a ficha, e continua sem
verificação. Uma variação ausente continua desconhecida. A fila recebe apenas
o lote de revisão, sem gravar origem ou seletores externos. Links curtos
`meli.la` ficam pendentes com o URL sanitizado para resolução futura.

### Receptor simulado em memória

Use `ReceptorOfertas(fontes_permitidas=[("telegram", -100001)])` com IDs
fictícios. A lista é vazia por padrão e é copiada na construção. Cada fonte
é um par plataforma e ID estável. Telegram usa um ID numérico de canal e um
ID positivo de mensagem. `feed_parceiro` usa identificadores ASCII de um a
64 caracteres. Nomes de exibição e usernames não concedem acesso. A lista
define permissão no simulador. A identidade continua declarada.

O método `receber(evento)` aceita um dicionário com `plataforma`, `fonte_id`,
`mensagem_id`, `instante` (ISO 8601 com fuso) e `oferta` (campos públicos do
adaptador). O receptor usa a plataforma como origem e, se a oferta não
informar a data de observação, usa o instante da mensagem como horário da
declaração. A fila em memória pode ser consultada com `fichas()`.

Uma mensagem admitida é identificada pelo trio plataforma, fonte e mensagem.
Seu conteúdo estruturado e instante UTC geram uma impressão digital em
memória. Uma repetição devolve o resultado armazenado com `repetida=true`.
Uma edição com o mesmo trio é conflito e não substitui a anterior. Os
diagnósticos `PENDENTE`, `REJEITADA`, `FALHA` e `IMPORTADA_PARA_REVISAO` são
distintos. Falhas reservadas não disparam nova importação. `pendencias()`
devolve preço, nome público, data, referência sanitizada e seletores
validados, sem o texto bruto e sem criar ficha para o caso pendente.

Cada evento estruturado é limitado a 8 KiB e a sessão guarda até 1.000
eventos admitidos, com limite configurável para menos. Quando lotada, a
sessão recusa novas mensagens e conserva as chaves já processadas. Reiniciar
perde o estado em memória. Mensagens diferentes também podem produzir
fichas diferentes quando o vendedor é desconhecido e muda o instante da
observação. Essa deduplicação permanece sob o contrato da fila.

### Texto ou legenda fornecidos localmente

`interpretar_oferta(texto)` devolve um estado, um código, metadados
declarados e, apenas em caso inequívoco, os campos públicos de uma oferta.
Para o receptor use `receber_texto(evento)` com `plataforma`, `fonte_id`,
`mensagem_id`, `instante` e `texto` no lugar de `oferta`. O receptor
confere a fonte e deduplica antes de interpretar. Guarda o diagnóstico
e os campos extraídos, sem guardar o texto bruto. A origem vem do evento.

Uma entrada simples pode ter o título numa linha, `De R$ 299 Por R$ 199,90`
noutra, e a URL do produto numa terceira. Parcelas, preço anterior,
compra mínima, desconto em reais e código de cupom ficam na declaração
do interpretador, fora da ficha. Condições explícitas de cupom, troca,
pagamento ou compra mínima deixam a oferta pendente. A declaração
também distingue mensagens só de cupom e marketplaces fora do escopo.
“Ganhe R$ X em compras acima de R$ Y” separa o desconto do mínimo.
“Em até Nx sem juros” informa o máximo de parcelas, com valor de parcela
desconhecido. “Desconto Troca Extra” é condição de troca. Valores
malformados deixam uma mensagem de cupom pendente. `link.amazon` é
reconhecido por domínio exato e permanece fora da fila do Mercado Livre.

Um rodapé marcado como “Para mais promos”, “Para mais promoções” ou
“Para mais ofertas” separa links de divulgação. As mensagens com
vários links de produto, preços conflitantes ou contexto não reconhecido
ficam pendentes. Os links curtos e as identidades incompletas preservam
a referência pública sanitizada. Uma oferta importada continua
`OBSERVADO`, sujeita às regras comerciais e à revisão existentes.
O interpretador valida a URL extraída antes de remover qualquer
seletor. Caminho, query, fragmento e filtros passam pelo mesmo validador
do adaptador. Uma divergência de identidade impede o encaminhamento.

O interpretador aceita até 8 KiB de UTF-8, 40 linhas, oito links e 24
valores monetários nas linhas de oferta. É uma gramática de formatos
conhecidos. Textos corridos, formatos de preço diferentes e links cujo
destino depende de navegação podem exigir conferência manual. Uma legenda
é tratada como texto local, sem baixar a imagem.

### Recepção persistente do Plano B

`ReceptorOfertasPersistente(diretorio, fontes_permitidas, limite_eventos=1000)`
em `app/persistencia_eventos.py` oferece `receber`, `receber_texto`,
`consultar(plataforma, fonte_id, mensagem_id)` e `pendencias()` para uso
local. A lista de fontes é configuração do chamador. Uma futura API precisa
autenticar o transporte antes de repassar a identidade da fonte.

Use um diretório dedicado chamado `plano_b_eventos`, com acesso restrito ao
processo. O arquivo `eventos.sqlite3` tem ID de aplicação e esquema próprios.
O SQLite grava em uma única transação por evento a plataforma, a fonte, o ID,
o instante em UTC, o SHA-256 do evento, o diagnóstico e os metadados públicos
dos validadores. O texto bruto, os parâmetros de rastreamento descartados
pelos validadores e as respostas HTTP ficam fora do banco. A chave única
cobre plataforma, fonte e mensagem. Repetições retornam o diagnóstico já
gravado. Uma edição retorna `mensagem_conflitante` e preserva o primeiro
registro. Entradas barradas antes de obter contexto e hash válidos recebem
diagnóstico na chamada, sem criar registro.

O limite é de até 1.000 eventos e 16 KiB de metadados por evento. Ao atingir
a capacidade, novas chaves são recusadas e o histórico permanece disponível.
Em caso de `persistencia_nao_confirmada`, consulte a chave ou reenvie o mesmo
evento. Se houve commit, o reenvio retorna o registro anterior. Se houve
rollback, ele pode concluir a gravação.

A fila de revisão persistente usa seu próprio banco e sua própria transação.
Uma oferta apta fica com `importacao_persistente_pendente` no banco de eventos
até que exista integração transacional com a fila. Pendências anteriores
conservam seus motivos. As flags comerciais, de comissão e de publicação
permanecem falsas.

### API interna experimental do Plano B

`app/api_plano_b.py` fornece a fábrica ASGI `criar_api`. A configuração
privada do serviço injeta `diretorio` (a pasta dedicada `plano_b_eventos`),
`fontes_permitidas` (pares de plataforma e ID), `limite_eventos` e
`credencial` (exclusiva, de 32 a 128 caracteres alfanuméricos ASCII,
hífen ou sublinhado). A fábrica exige `habilitado=True`. O módulo tem
zero configuração de escuta e deixa Swagger, ReDoc e OpenAPI desativados.
FastAPI e sua dependência Starlette são necessários para instanciar a API.

| Rota | Entrada | Resposta |
| --- | --- | --- |
| `GET /health` | Sem corpo ou credencial | Estado básico do serviço |
| `POST /v1/eventos/texto` | `plataforma`, `fonte_id`, `mensagem_id`, `instante`, `texto` | Diagnóstico da mensagem ou legenda |
| `POST /v1/eventos/oferta` | Mesmo contexto e `oferta` no contrato atual do receptor | Diagnóstico da oferta |
| `POST /v1/eventos/consultar` | `plataforma`, `fonte_id`, `mensagem_id` | Diagnóstico persistido da identidade |
| `GET /v1/pendencias` | `offset` de 0 a 1.000 e `limite` de 1 a 10 (padrão 5) | `pendencias` e `proximo_offset` (nulo no fim) |

As rotas de dados exigem `Authorization: Bearer <credencial interna>`.
A credencial autentica o cliente interno. A origem real da mensagem
depende da autenticação do transporte de entrada. Os IDs e o instante
seguem o contrato do receptor. Envie POST com JSON UTF-8 de até 32 KiB.
As respostas têm limite de 192 KiB.

Na recepção, 201 indica evento gravado com `persistencia=CONFIRMADA` e
200 indica `DUPLICATA`. Confira também `estado` e `codigo`, pois
`importacao_persistente_pendente` indica que a ficha ainda aguarda
integração. 401 indica falha de autenticação, 403 indica fonte recusada,
409 indica alteração conflitante do evento, 507 indica capacidade
esgotada e 503 indica operação indisponível ou persistência sem
confirmação. Consultas devolvem 404 para identidades ausentes ou fora
das fontes permitidas. JSON inválido, campos inesperados e corpo
excessivo são rejeitados.

Em integração futura, mantenha a API em endereço de loopback local e
configure o nó HTTP Request do n8n com a credencial Bearer no cofre de
credenciais da ferramenta. O nó deve enviar a identidade estável da
mensagem e tratar os códigos acima, consultando a identidade após um
503 ambíguo antes de reenviar o mesmo evento. Avance a paginação pelo
`proximo_offset`. Use a origem autorizada para preencher o contexto e
desative a captura de cabeçalhos de autenticação e corpos nos logs do
servidor ou de intermediários. As flags de publicação seguem falsas.

### Resolução supervisionada de links curtos (validação offline)

A validação de `links_afiliado.py` é sintática. O gerador em `afiliado.py`
usa um navegador para produzir o link. Nenhum deles oferece resolução
HTTP isolada para a entrada. O diagnóstico antigo importa `resolver_http`,
mas a função não está definida no repositório. Outro diagnóstico segue
redirects automaticamente com autenticação e fica fora deste fluxo.

O módulo isolado `resolver_links.py` exige injeção explícita de DNS e
transporte. Sem ambos, devolve `transporte_desabilitado`. O receptor
continua mantendo links curtos pendentes. HEAD é o modo usual. GET exige
selecionar explicitamente `get_ip_fixo` como transporte. Ambos enviam
requisições somente a códigos curtos de `meli.la` e usam o mesmo método
durante toda a resolução. O resolvedor valida cada Location absoluto ou relativo
e para no primeiro destino reconhecido. Por isso o resultado descreve a
URL indicada pelo encurtador. A disponibilidade e a identidade da página
que um navegador abriria posteriormente continuam por verificar.

O adaptador confere os seletores antes da sanitização. O resolvedor
só oferece uma URL para avaliação posterior quando o caminho identifica
o produto MLB e a query identifica o anúncio. Um ID no fragmento não
supre essa ausência. MLBU fica separado. Um filtro de vendedor exige
conferência para evitar perder sua restrição ao simplificar a URL.
Uma página social permanece pendente mesmo quando há seletores na URL.
O link recebido continua sendo de terceiro.

Limites por resolução: quatro saltos aceitos, até cinco tentativas HTTP
(a quinta pode detectar excesso), URL de até 4.096 caracteres, até 16
endereços DNS, até 32 cabeçalhos e 16 KiB para o bloco de status e
cabeçalhos. O transporte fecha a conexão ao encontrar o fim dos cabeçalhos.
HEAD rejeita bytes excedentes recebidos no mesmo bloco. GET descarta somente
os bytes de corpo já recebidos na última leitura de até 1 KiB, sem ler o
restante nem interpretar HTML. Falhas de DNS/TLS, 403, 405, 429 e respostas
inesperadas encerram a tentativa sem repetição ou troca de método.
HTTP 405 retorna `metodo_nao_permitido`. O diagnóstico mostra apenas os
métodos reconhecidos do campo Allow em `metodos_permitidos`.

Todos os IPs DNS precisam ser públicos e permitidos. O transporte conecta
ao primeiro IP numérico, verifica o par antes e depois do handshake, e usa
o hostname original em SNI, validação do certificado e Host. A requisição
tem apenas Host e Connection. Cada espera de rede recebe o saldo de um
único orçamento monotônico de dez segundos. O chamador deixa de aguardar
o DNS ao vencer o prazo. Uma consulta já entregue ao resolvedor do SO pode
terminar depois, sem iniciar HTTP, e impede DNS concorrente por este
módulo enquanto estiver em curso. Carregamento local das autoridades
certificadoras, escalonamento do SO e dependências injetadas que não
respeitem o contrato impedem prometer um limite rígido de tempo de parede.

**Futura homologação de um único link.** Confirmar que as regras do serviço
permitem o método, o link e o orçamento de saltos acima. GET pode ser
contabilizado como clique pelo encurtador e interferir nas métricas de
afiliados mesmo se a conexão fechar antes da leitura do corpo. Considerar
esse efeito ao escolher o link de teste e obter autorização separada
para a execução de GET.

Em processo avulso, sem credenciais, usar uma única chamada a
`resolver_link(link, dns=dns_sistema, transporte=get_ip_fixo)` para GET.
O ensaio HEAD usa `head_ip_fixo`. Registrar somente o método escolhido,
código, status, métodos reconhecidos em Allow, contagem de tentativas,
saltos e IDs públicos pertinentes. Encerrar diante de falhas ou pendências.
Manter o ensaio separado do receptor, do n8n e da fila de publicação.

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
