# Triagem comercial offline de ofertas coletadas

`ofertas_catalogo.avaliar_oferta_coletada` recebe o dicionário normalizado da
homologação. Não lê configuração, arquivo, SQLite ou rede. Não importa
`revalidar_oferta`, não altera as entradas, não insere na fila nem publica.
`PerfilColeta.observar` acrescenta seu resultado em `triagem_comercial`, mantendo
`validacao_comercial=NAO_VERIFICADA` e as marcações de disponibilidade/variação
da observação original. Sem evidências adicionais, ofertas válidas ficam
pendentes. Duplicatas do mesmo anúncio no lote são rejeitadas para encaminhamento.
O sucesso e os contadores originais do perfil continuam descrevendo a coleta e
seu filtro mínimo; não significam sucesso comercial. A decisão comercial fica
separada em `triagem_comercial`, inclusive quando a coleta termina com sucesso.

## Reutilização e limites

- `filtrar_ofertas_catalogo` continua sendo o filtro mínimo compartilhado.
- `validar_detalhes_item_catalogo` contém as regras puras extraídas de
  `revalidar_oferta.validar_item_catalogo`. O wrapper HTTP chama essa mesma
  função, preservando sua tolerância de preço e retorno público.
- Os scores do radar e `calcular_ranking_ofertas` não comprovam desconto
  histórico nem reputação: diferença entre vendedores, preço original informado,
  loja oficial e frete grátis não substituem evidências.
- `historico_preco.buscar_historico_item`/`analisar_item` acessam o banco e não
  são chamados pela triagem. Seu formato precisará de um adaptador autorizado:
  não é seguro atribuir automaticamente fuso, vendedor ou variação a registros
  legados que não tenham essas informações.
- Deduplicação definitiva continua com `candidato_ja_existe`, o UNIQUE de
  `fila_publicacao(item_id, data_operacional)` e as reservas/publicações por
  canal e destino. Um snapshot de triagem não é uma trava de concorrência.
- Aprovação continua no fluxo existente de `seguranca_publicacao`: status
  publicável, prova de afiliado, autorização de canal/destino, confirmação
  humana vinculada à mensagem e reserva. Nenhum estado da triagem equivale a
  `mensagem_pronta` nem substitui essas verificações.

## Contrato das evidências em memória

Chamada Python existente, sem nova CLI ou serviço:

```python
resultado = avaliar_oferta_coletada(
    oferta_normalizada,
    evidencias=snapshots_confiaveis,
    agora=instante_com_fuso,
    data_operacional=dia_operacional_da_fila,
)
```

Cada entrada em `evidencias` deve conter `verificado=True` (booleano), `fonte`,
`consultado_em` com fuso horário e `dados` como dicionário. Esse envelope é um
contrato com um chamador confiável: **não autentica JSON externo**. Flags
recebidas dentro da oferta não comprovam evidência nem aprovação. As fontes
reconhecidas e os dados mínimos são:

| Entrada | Fonte | Dados |
| --- | --- | --- |
| `item` | `items` | `id`, `catalog_product_id`, `seller_id`, `price`, `currency_id`, `status`, `available_quantity`, `variations` |
| `vendedor` | `users` | `id`, `status.site_status`, `seller_reputation.level_id` |
| `historico` | `offers` | Lista `observacoes` com `item_id`, `product_id`, `seller_id`, `variation_id` explícito (inclusive `None`), `currency_id`, `price`, `observado_em` com fuso |
| `deduplicacao` | `fila_publicacao` | `item_id`, `data_operacional`, `ja_existe` booleano |

Perfil inicial conservador, implementado para revisão humana, sem alterar
retenção ou dados históricos:

- Observação e snapshots com até 15 minutos, sem horários futuros.
- Preços numéricos finitos e positivos, moeda BRL e IDs consistentes.
- Item ativo, estoque inteiro positivo, mesmo vendedor e preço; tolerância
  preservada de menos de R$ 0,01. Ausência de variações confirmada pelo item.
- Uma variação incompatível é rejeitada. Seleção em item com variações, mesmo
  contendo o ID anunciado, permanece pendente até haver perfil verificável para
  a seleção e seu preço efetivo. Não se supõe correspondência por título.
- Vendedor com conta ativa e reputação `5_green` no snapshot reconhecido.
  Reputações `1_red`/`2_orange` e conta inativa/bloqueada/suspensa são risco;
  `real_level=red/orange` também indica risco, mesmo sob proteção com nível
  aparente verde. Nível real presente e desconhecido não confirma confiança;
  demais níveis desconhecidos ou não cobertos exigem verificação. Esse é um
  critério local restritivo, não garantia de ausência de fraude.
- Pelo menos dois dias distintos de preços do mesmo anúncio, produto, vendedor
  e variação, com intervalo mínimo de 24 horas, nos 30 dias anteriores à
  observação. Usa o menor preço comparável como referência; o preço atual deve
  ser inferior. Não usa preços de outros anúncios nem `original_price`.
  Não é uma certificação contra toda manipulação histórica de preços.
- Ausência comprovada na fila do dia operacional informado pelo chamador;
  deduplicação não consultada não equivale a ausência. Datas não são inferidas
  do UTC para substituir o dia operacional da fila.
- Nome legível e link de catálogo consistente para revisão humana.

## Estados e encaminhamento

`REJEITADA` tem prioridade quando há problema objetivo (preço inválido,
divergência, falta de disponibilidade, risco reconhecido, duplicidade ou ausência
de queda em histórico suficiente). `PENDENTE_VERIFICACAO` indica evidência
ausente, antiga, desconhecida ou insuficiente. Somente sem esses problemas o
resultado é `ELEGIVEL_PARA_APROVACAO`, com `pode_solicitar_aprovacao=True`.

Todos os resultados mantêm `aprovacao_humana=False` e
`publicacao_autorizada=False`. Percentual histórico só é retornado quando o
perfil completo é elegível. Motivos usam códigos e descrições fechados; não
reproduzem campos livres das evidências. Esses estados são consultivos e não
foram adicionados ao esquema da fila.

A integração desta etapa termina na homologação e na avaliação em memória.
Não conecta automaticamente o resultado ao radar operacional, afiliados,
geração de mensagens ou publicadores. Esses consumidores mantêm suas travas;
ligar o bot operacional não é autorizado nem comprovado por esta etapa.

## Adaptador opcional e próximos passos

O perfil de homologação oferece `--verificar-evidencias`, que consulta detalhes
somente dos anúncios/vendedores capturados, usando cache local, projeção de
campos e os mesmos limites do cliente. O modo padrão não adquire evidências
implicitamente. A opção foi testada somente com HTTP simulado e exige revisão
e autorização específicas antes de qualquer execução real. Veja
[o procedimento e seus limites](homologacao_coleta.md).

O histórico existente em `offers` e `historico_preco` não comprova sozinho a
variação histórica nem a qualidade/verificação de cada amostra. Não foi
consultado, migrado ou usado como desconto. Não se infere fuso, variação ou
preço anterior ausentes. Histórico e deduplicação precisam de snapshots
confiáveis obtidos de forma autorizada em etapa futura. Enquanto faltarem essas
evidências, não transformar oferta observada em promoção aprovada. Nenhum
armazenamento operacional ou coletor recorrente foi implementado nesta etapa.

## Observações históricas offline

`ofertas_catalogo.criar_observacao_preco` projeta a oferta normalizada e as
evidências atuais no formato `observacoes` já usado pela triagem. Não importa
o banco nem os serviços operacionais e não grava arquivos. Cada registro contém
`item_id`, `product_id`, `seller_id`, `variation_id`, `price`, `currency_id=BRL`,
`observado_em` em UTC, `fonte`, `grau_verificacao`, `verificado`,
`variacao_verificada` e `observacao_id`.

- `OBSERVADO`, fonte `products/items`: preço capturado sem todas as provas
  comerciais. Não serve para comprovar desconto, mesmo com flags livres de
  aprovação na oferta. Quantidade/reputação ausentes e acesso negado continuam
  sem comprovação.
- `COMERCIAL_VERIFICADO`, fonte `items`: a triagem existente confirma anúncio,
  vendedor, disponibilidade e variação no perfil reconhecido. O preço deve
  coincidir exatamente com os detalhes, sem usar tolerância para fabricar um
  valor histórico; o instante registrado é o da consulta desses detalhes.
  A ausência de variações deve estar comprovada por `variations=[]`.
  O perfil atual não promove variações selecionadas ainda ambíguas.

O ID SHA-256 representa anúncio/produto/vendedor/variação/moeda/instante da
captura. UTC equivalente produz o mesmo ID; mudar o preço da mesma captura
também não produz nova observação. O ID evita repetição, mas não autentica dados
nem prova que uma consulta aconteceu. As funções pressupõem um chamador
confiável fornecendo evidências legítimas; não aceitar JSON externo como prova
apenas porque contém `verificado=true`.

`construir_evidencia_historica` valida os registros e monta o envelope
`fonte=offers` já consumido por `avaliar_oferta_coletada`. O nome preserva o
contrato existente; nenhuma leitura da tabela `offers` é realizada. O adaptador
exige os metadados completos de cada observação e não transforma linhas brutas
legadas em histórico verificado. A API anterior continua aceitando o envelope
legado explicitamente atestado pelo chamador confiável, com suas mesmas
exigências de comparabilidade. Metadados novos parciais ou negativos nunca são
interpretados como esse perfil legado.

A comparação compartilhada aplica os mesmos critérios à integração nova e à
triagem anterior: mesmo anúncio, produto, vendedor, variação e BRL, observações
anteriores ao preço atual, até 30 dias, em pelo menos dois dias UTC distintos
separados por 24 horas. Há teto de 1000 registros. Duplicatas, dados fora da
janela, fonte/grau desconhecidos ou preços não verificados invalidam o conjunto;
não se descartam silenciosamente só os registros inconvenientes. O preço atual
deve ser menor que o mínimo comparável. Sem histórico suficiente a oferta fica
pendente; com histórico válido sem queda, é rejeitada como desconto não
comprovado. Os diagnósticos usam códigos fechados e a projeção omite campos
livres desconhecidos.

## Queda frente a uma publicação anterior

`avaliar_queda_preco_publicado` recebe a oferta atual, observações históricas e
um registro anterior atestado pelo chamador: `confirmada=True`, `enviado_em`
e `observado` contendo o snapshot comercial do preço publicado. Exige identidade
comparável, confirmação e ordem temporal coerentes. Não consulta o histórico de
envio, não infere confirmação de um preço e não autentica esse registro externo.
Um futuro adaptador deverá vincular o preço ao envio efetivamente confirmado,
mensagem e destino; esse vínculo não é implementado nesta etapa.

No exemplo fictício R$ 149,90 → R$ 119,90, reconhece R$ 30,00 / 20,01% de queda
frente à publicação anterior. Isso não basta para afirmar desconto histórico:
se outra observação comparável foi R$ 109,90, a triagem rejeita a alegação de
promoção, apesar da queda frente ao preço publicado. Uma publicação anterior
isolada também não substitui dois dias de histórico.

A avaliação sempre retorna `republicacao_autorizada=False`,
`publicacao_autorizada=False` e `aprovacao_humana=False`. Não abre exceção à
deduplicação existente, não altera `UNIQUE(item_id, data_operacional)`, não muda
estados da fila e não reutiliza aprovação antiga. Revalidação comercial atual,
histórico confiável, verificação de duplicidade/intervalo, afiliado validado e
nova aprovação do preço, mensagem e destino continuam requisitos de uma futura
implementação operacional.

Regressões usam exclusivamente evidências fictícias, relógio explícito, memória
e a barreira externa que bloqueia rede e arquivos operacionais:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_historico_ofertas.py -v
```

Próximo passo: definir uma fonte autorizada das evidências e revisar um destino
isolado, separado do banco operacional, para capturas reais identificadas ao
longo do tempo. Enquanto o acesso detalhado retornar 403 ou faltarem provas,
armazenar futuramente apenas observações com grau `OBSERVADO`, sem promover
ofertas. Coleta real, persistência de dados reais e agendamento exigem nova etapa
e autorização.

## Persistência experimental em SQLite temporário

`persistencia_observacoes.abrir_historico_isolado(diretorio_testes)` acrescenta
somente um adaptador de armazenamento ao modelo acima. O diretório deve existir
e estar dentro de um subdiretório da pasta temporária do sistema. A API recusa
o diretório do projeto antes de conectar e abre somente o nome fixo
`observacoes_precos.sqlite3`. Não lê configuração, não recebe banco operacional
ou conexão do chamador e não é chamada pelo radar nem pela homologação.
O import não abre arquivos de dados ou conexões. Os testes fornecem diretórios
temporários próprios e instalam também a barreira externa existente.

Uma tabela `observacoes_preco` conserva os mesmos campos do snapshot. Não se
altera a tabela operacional `offers`: ela não contém variação comprovada e grau
de verificação suficientes para este contrato. Nenhum dado legado é copiado ou
promovido automaticamente.

- `registrar` recebe a oferta normalizada e evidências separadas, chama
  `criar_observacao_preco` e insere somente sua projeção. Flags livres de
  aprovação/verificação da oferta e campos desconhecidos não são persistidos.
- `observacao_id` é chave primária não nula. Replay idêntico retorna `False`;
  identidade já existente com preço, fonte ou grau divergentes resulta em
  `observacao_conflitante`, sem sobrescrever o registro original. Não há
  `UPDATE`, `REPLACE`, limpeza de registros ou promoção automática de grau.
- Uma coleta nova em outro instante tem outro ID, mesmo com preço igual. Isso
  preserva observações legítimas em dias distintos. Reprocessar uma captura
  exige conservar seu instante original; não redatá-la para fabricar histórico.
- `listar` exige um dos dois graus e filtra por anúncio, produto, vendedor,
  variação e moeda. `OBSERVADO` fica separado por grau e consulta explícita;
  suas linhas nunca são entregues como histórico comercialmente verificado.
- `construir_evidencia` consulta exclusivamente `COMERCIAL_VERIFICADO`, dos
  30 dias anteriores ao instante da oferta atual, e delega a comparação a
  `construir_evidencia_historica`. Não compara ofertas de identidades diferentes.
  Consultas têm teto de 1001 registros; acima dos 1000 suportados, o comparador
  bloqueia o conjunto, sem escolher amostras favoráveis.

Cada registro é confirmado em uma transação da conexão exclusiva do contexto.
Conflitos falham sem alterar capturas anteriores; a conexão é fechada ao sair.
O arquivo permanece disponível para reabertura somente durante a vida do
diretório temporário do teste. Não há política nova de retenção ou exclusão.

O grau persistido não autentica JSON nem elimina a exigência de chamador
confiável. A leitura restaura os booleanos do modelo e preserva os metadados;
os critérios de dois dias/24 horas e as demais travas continuam nas funções
históricas existentes. Histórico insuficiente mantém `PENDENTE_VERIFICACAO`.
Nenhuma gravação concede aprovação, publicação ou republicação.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_persistencia_observacoes.py -v
```

Ativação fora dos testes não foi implementada. Ainda exige revisar o destino e
seu contrato de armazenamento, a aquisição autorizada das evidências e a
integração explícita após as barreiras de coleta. O perfil de homologação
continua proibindo SQLite; não foi enfraquecido. Enquanto o detalhe de terceiros
retornar 403, faltam provas para converter esses preços em evidência comercial.
