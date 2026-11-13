# Homologação limitada da coleta Mercado Livre

Este perfil reutiliza `radar_mercadolivrre.executar_radar` e suas consultas,
seleção de produto, filtro de ofertas e cálculo de score. Não existe uma segunda
implementação de busca. A coleta termina antes de carryover, fila, IA, afiliados
e publicação. O filtro puro compartilhado está em `app/ofertas_catalogo.py`;
`revalidar_oferta.filtrar_ofertas_catalogo` continua disponível por importação.

## Situação e autorização

A implementação foi verificada somente com respostas sintéticas. A tarefa que
a criou **não autoriza chamadas reais**. O comando abaixo é um procedimento para
uma execução futura, após revisão e autorização explícita do responsável.
Permissões do token, disponibilidade dos endpoints e dados comerciais reais
ainda precisam ser homologados. Não executar `radar_mercadolivrre.py` diretamente:
sua entrada padrão continua sendo operacional.

## Execução futura no PC 1

Usar um terminal interativo PowerShell, no diretório do projeto, com a `.venv`
existente. Não abrir `.env`, renovar tokens, iniciar o bot ou outros serviços.
Obter previamente um token Mercado Livre válido por meio autorizado. Informá-lo
somente no prompt mascarado; não colocá-lo no comando, histórico, arquivo ou
variável de ambiente. Não compartilhar o token ou capturar o prompt.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\homologar_coleta.py --homologacao --termo "fone de ouvido" --max-produtos 1 --max-ofertas 3
```

O token fica na memória e é enviado ao worker por pipe anônimo. O único processo
filho permitido pela entrada é seu próprio worker de homologação; ele não pode
iniciar outros processos. O supervisor encerra e recolhe o worker se ultrapassar
60 segundos, incluindo travamentos de DNS/I/O. Não há subprocesso operacional.
`Ctrl+C` também encerra e recolhe esse worker. O tempo para digitar o token não
conta como coleta. Não usar `--worker-isolado` diretamente.

Limites compartilhados pelo radar e auxiliares:

- Um termo exato, sem novas variações, e uma categoria, sem percorrer ancestrais.
- Até três produtos candidatos e até três ofertas examinadas; o comando inicial
  reduz o limite de produtos a um. O limite de ofertas vale para toda a coleta.
- No máximo 12 requisições HTTP, 60 segundos globais, timeout individual de no
  máximo oito segundos ou o tempo restante. Respostas de ofertas
  `/products/{product_id}/items` têm teto de 256 KiB descompactados; as demais
  respostas de sucesso continuam limitadas a 64 KiB.
- Sem repetição automática, renovação de token, proxy de ambiente ou redirects.

Somente GET HTTPS para `api.mercadolibre.com`, nas rotas existentes de descoberta
de categoria, categoria, highlights, produto e itens de catálogo no modo padrão. A consulta de
descoberta só aceita o termo solicitado e `limit=1`; as demais não aceitam query
strings. HTTPX usa um cliente dedicado com TLS verificado. Outros métodos, hosts,
endpoints, corpos, cookies e customizações de autenticação são bloqueados.
DNS/conexões só são liberados durante essas requisições, para endereços públicos
do host permitido na porta 443.

## Evidências opcionais de anúncios e vendedores

O modo padrão mantém as consultas anteriores. Para uma futura homologação
autorizada que também consulte evidências, adicionar `--verificar-evidencias`
ao comando. A opção é propagada ao worker, sem tokens em argumentos ou ambiente.
Não executar essa opção sem autorização específica para as consultas adicionais.

O adaptador `PerfilColeta.coletar_evidencias` usa o mesmo cliente protegido e o
mesmo orçamento total de 12 GETs e 60 segundos, sem reset por etapa. Libera
somente `/items/{item_id}` e `/users/{seller_id}` vinculados às ofertas já
capturadas, sem parâmetros de query. `/users/me`, outros IDs, serviços, métodos,
hosts e redirecionamentos continuam bloqueados. Para um produto e três ofertas,
o caminho completo normal tem cinco GETs de coleta e até seis de evidências:
11 ao todo. O orçamento global continua soberano se a coleta consumir mais.

Há cache somente em memória, por anúncio/vendedor e por execução. Um vendedor
compartilhado é consultado uma vez; uma segunda avaliação não repete GETs nem
atualiza artificialmente o horário da evidência. Duplicatas no lote e ofertas
objetivamente rejeitadas após consultar o anúncio não provocam consultas
desnecessárias do vendedor. Erros HTTP/rede encerram sem retry nem OAuth;
snapshots já obtidos são mantidos apenas no resultado em memória, com a triagem
atualizada em `finally`, inclusive se faltou a próxima resposta.

`evidencias_comerciais` contém envelopes `item` e `vendedor`, com fonte,
horário UTC e apenas dados projetados necessários à triagem. `verificado=True`
indica resposta HTTP 200/objeto recebida pela rota controlada, não completude
dos campos ou aprovação comercial. A triagem ainda verifica os dados. Contato,
endereço, nickname, tokens, descrições e demais campos livres não são retornados.

O envelope de anúncio também contém `estoque_verificado=false`: o perfil não
comprova propriedade do token nem o escopo da quantidade, que pode ser
referencial. Um número positivo continua informado, sem virar prova de estoque
ou snapshot comercial verificado. Essa marca é definida pela aplicação, não
aceita da resposta HTTP ou de uma flag na oferta. Veja a
[junção offline com o histórico e o procedimento futuro](triagem_comercial.md#junção-interna-de-coleta-provas-e-histórico).

Os detalhes preservam IDs, status, preço/moeda e estoque informados. Variações
preservam somente ID, preço/estoque e produto associados, quando fornecidos.
Listas inválidas ou com mais de 100 variações são omitidas e exigem verificação;
não são truncadas para simular ausência ou incompatibilidade da seleção.
Inteiros têm envelope local de 64 bits e IDs MLB têm até 32 caracteres; valores
fora do perfil são desconhecidos, não dados inventados. Status e reputações
usam vocabulários fechados. `real_level` de risco não é ignorado mesmo com
`level_id=5_green`; valor real desconhecido exige verificação.

As novas respostas mantêm teto de 64 KiB descompactados, o leitor gzip limitado
e as demais proteções existentes. O teto de 256 KiB continua exclusivo da lista
de ofertas. Não se muda o preço observado para fazê-lo coincidir com detalhes
mais novos. Preço e estoque da API são informações recebidas, não garantia de
checkout, estoque físico ou preço efetivo de uma variação ainda ambígua.

Fontes oficiais consultadas somente após autorização para documentação:
[consulta de usuários](https://developers.mercadolivre.com.br/en_us/queries-about-the-user),
[reputação](https://developers.mercadolivre.com.br/pt_br/produto-consulta-de-usuarios/reputacao-de-vendedores)
e [variações](https://developers.mercadolivre.com.br/pt_br/descricao-de-produtos/variacoes).
Essas referências confirmam rotas/campos; não comprovam as permissões do token
do usuário, que não foi acessado nesta implementação offline.

Nenhum histórico de preços ou snapshot de deduplicação operacional é consultado.
Anúncio e vendedor válidos continuam `PENDENTE_VERIFICACAO` sem histórico
comparável e deduplicação comprovável. Não há arquivo de snapshots, coleta
recorrente ou persistência. `validacao_comercial=NAO_VERIFICADA`, aprovação
humana e publicação continuam sem autorização. Variações não vazias permanecem
pendentes no perfil restritivo mesmo quando o ID selecionado é encontrado.

## Modo opcional de evidências públicas

`--evidencias-publicas` é uma opção nova, desativada por padrão, para futura
homologação supervisionada. É mutuamente exclusiva com `--verificar-evidencias`,
tanto na CLI quanto na API. O supervisor encaminha a opção ao worker, mantendo
o token somente no prompt mascarado e no pipe já existente. Esta implementação
foi testada exclusivamente offline e não autoriza nova coleta real.

O modo reutiliza a coleta de catálogo e consulta apenas `/users/{seller_id}`
dos vendedores já encontrados. Usa o mesmo cliente protegido, cache, projeção
e triagem do adaptador anterior, sem consultar `/items/{id}`. Para três ofertas
de vendedores distintos, são cinco GETs de coleta e três de vendedores. Um
vendedor compartilhado é consultado uma vez. Orçamento total de 12 GETs,
60 segundos, três ofertas e limites de streaming/gzip permanecem iguais.

A [documentação de usuários](https://developers.mercadolivre.com.br/en_us/queries-about-the-user)
descreve `id`, `status.site_status` e `seller_reputation` nas informações públicas.
O projetor conserva somente os campos reconhecidos necessários à triagem, sem
contato ou conteúdo livre. Reputação ausente/desconhecida não é positiva;
conta inativa ou reputação de risco conhecida provocam rejeição.

A [busca oficial](https://developers.mercadolivre.com.br/pt_br/itens-e-buscas)
documenta pesquisa por vendedor/nickname, mas informa que a quantidade pública
pode ser referencial. Os detalhes de
[estoque](https://developers.mercadolivre.com.br/pt_br/autenticacao-e-autorizacao/publicacao-de-produtos)
também podem exigir token do proprietário. Não foi acrescentada uma segunda
busca por vendedor: IDs/preços já vêm do catálogo e outra listagem não resolve
a falta de comprovação de estoque, seleção de variação ou desconto histórico.
A existência das rotas documentadas não garante acesso para esta aplicação.

Preço e quantidade informados pelo catálogo continuam `NAO_VERIFICADA`; não se
fabrica um envelope de detalhes `items` a partir deles. Mesmo com vendedor ativo
e reputação reconhecida, a oferta permanece `PENDENTE_VERIFICACAO` sem as demais
provas. Snapshots continuam `OBSERVADO`, sem aprovação humana, publicação ou
republicação autorizada. Histórico e deduplicação continuam obrigatórios.

O modo deve ser escolhido antes de iniciar a execução. Não é fallback de uma
consulta negada: qualquer HTTP 403 encerra a rede da execução, sem testar
`/items`, pesquisas, bulk, outro token ou outro modo. Dados anteriores ficam
disponíveis para avaliação local. Nova execução exige nova autorização.

Somente após revisão e autorização específica, o procedimento futuro será:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\homologar_coleta.py --homologacao --termo "fone de ouvido" --max-produtos 1 --max-ofertas 3 --evidencias-publicas
```

Para conferir exclusivamente as regressões offline:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_evidencias_publicas.py -v
```

## HTTP 403 em anúncios de terceiros

Um `http_403` na etapa `consulta_anuncio` encerra todas as consultas desta
execução. Não há retry, consulta alternativa em bulk, troca de token, scraping
ou consulta posterior de vendedor/outra oferta. O mesmo vale para 403 em
`consulta_vendedor`. Uma falha interrompida não pode retomar a rede nem repetir
o adaptador no mesmo perfil, mesmo quando seu chamador captura a exceção.

A resposta final permanece `estado=interrompida`, `sucesso=false`. Ofertas e
snapshots recebidos anteriormente são preservados em memória. A oferta afetada
recebe um envelope `item` ou `vendedor` com `verificado=false`, `dados={}` e
`diagnostico` restrito a motivo, HTTP, etapa, caminho sem query e código do
provedor já sanitizado. Esse envelope não é prova comercial; não entra no cache
de respostas verificadas. A triagem local em `finally` continua funcionando,
sem rede, e mantém pendente uma oferta sem evidência objetiva de rejeição.
Problemas objetivos já conhecidos continuam tendo prioridade de rejeição.
Nenhum resultado recebe aprovação humana ou autorização de publicação.

Os IDs de anúncio/produto/vendedor, nome e preço/moeda observados na listagem
de catálogo são utilizáveis para identificação e triagem preliminar. Status,
quantidade ou ID de variação eventualmente presentes continuam informações
declaradas, com verificação `NAO_VERIFICADA`. Não preenchem campos ausentes dos
detalhes, não comprovam reputação, estoque físico, seleção de variação, preço
de checkout ou desconto histórico. `original_price`, selo de loja e diferenças
entre vendedores não substituem essas provas.

Segundo a documentação oficial:

- [Erro 403](https://developers.mercadolivre.com.br/pt_br/autenticacao-e-autorizacao/erro-403):
  `access_denied` indica restrição ao recurso, mas não distingue sozinho token
  de outro proprietário, permissões, conta/aplicação ou IP restritos.
- [Publicar produtos](https://developers.mercadolivre.com.br/pt_br/autenticacao-e-autorizacao/publicacao-de-produtos):
  `available_quantity` pode ser restrito ao proprietário da publicação.
- [Busca de itens](https://developers.mercadolivre.com.br/pt_br/itens-e-buscas):
  quantidades em recursos públicos podem ser referenciais, não estoque exato;
  `/items/bulk?ids=` também está sujeito a erros 401/403. Sua existência não
  autoriza usá-lo para contornar uma negativa em `/items/{id}`.
- [Consulta de usuários](https://developers.mercadolivre.com.br/en_us/queries-about-the-user):
  `/users/{id}` documenta informações públicas e reputação, que pode faltar.
  Isso não garante acesso no contexto desta aplicação e não autoriza uma nova
  consulta depois de 403.

A ausência de quantidade privada significa desconhecimento, não estoque zero.
O sucesso de `/products/{product_id}/items` demonstra somente que aquela consulta
foi atendida: não comprova acesso aos anúncios ou a campos privados. Para avançar,
o responsável deve confirmar no DevCenter/documentação ou suporte quais recursos
são autorizados para sua aplicação e finalidade. Dados restritos exigem acesso
legítimo concedido pelo proprietário, quando aplicável. Histórico comparável e
deduplicação continuam necessários. Qualquer nova consulta exige nova autorização;
este tratamento foi validado exclusivamente com HTTP simulado.

Regressões específicas, sem credenciais ou rede reais:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_acesso_anuncios.py -v
```

## Leitura limitada de ofertas

O teto de ofertas é quatro vezes o limite geral porque esse endpoint retorna
uma lista de anúncios, enquanto a consulta de produto retorna um único objeto.
É um orçamento conservador de homologação, não uma garantia sobre o tamanho
máximo da API. Os testes incluem uma lista sintética com 120 ofertas acima de
64 KiB e o limite exato de 256 KiB. Somente três ofertas chegam ao filtro de
negócio; receber uma lista maior não aumenta o processamento nem o número de
requisições. Respostas maiores que o teto continuam sendo interrompidas.

O cliente pede `identity`, mas aceita gzip em streaming com limite explícito
de saída em cada chamada ao descompressor. Não usa a descompactação automática
ilimitada do HTTPX. Também limita os bytes recebidos: o teto descompactado mais
4 KiB de margem para gzip (260 KiB na consulta de ofertas). Gzip truncado,
corrompido, concatenado ou com dados adicionais é rejeitado; outras codificações
não são aceitas. `Content-Length`, quando presente, é conferido sobre os bytes
recebidos. JSON inválido continua bloqueado. Prazo, fechamento do stream e
ausência de retry valem também durante a leitura e descompactação.

Após autorização específica, foi consultada somente a documentação pública
oficial, sem chamadas à API. O [Buscador de produtos](https://developers.mercadolivre.com.br/buscador-de-produtos)
documenta `limit` e `offset` para `/products/search`, um recurso diferente de
`/products/{product_id}/items`. Não foi obtida confirmação específica de
paginação ou redução de campos para a lista de ofertas nas fontes consultadas;
as tentativas de abertura direta das páginas consultadas retornaram HTTP 403.
Não presumimos suporte nem adicionamos `limit=3`, `offset`, `attributes` ou outro
parâmetro. Metadados `paging` não disparam novas páginas. A capacidade desse
endpoint permanece não determinada; ausência de confirmação não prova ausência
de suporte. A correção mantém o orçamento de bytes mesmo que a API retorne mais
de três ofertas.

## Resultados e falhas

O terminal recebe um único JSON. Nenhum arquivo de resultados é criado.
Inspecionar `sucesso`, `estado`, `motivo`, contadores e `ofertas`. Cada oferta
informa produto, anúncio, vendedor, nome, preço/moeda, URL de catálogo com anúncio,
fonte e horário UTC. Disponibilidade, variação e validação comercial permanecem
`NAO_VERIFICADA`, inclusive quando a API informa alguns dados. Não há prova de
estoque, reputação, elegibilidade de afiliado ou aprovação para publicação.

- `sucesso=true`, `estado=concluida`: coleta terminada com ofertas observadas.
- `sucesso=true`, `estado=vazia`: respostas compatíveis sem ofertas utilizáveis;
  não constitui aprovação comercial.
- `sucesso=false`, `estado=interrompida`: limite, proteção, rede ou formato falhou.
  Eventuais ofertas parciais não tornam a coleta bem-sucedida.
- Código de saída `0` significa coleta concluída/vazia; `2` significa interrupção.
  Em encerramento forçado, `requisicoes=null` indica contagem não confirmada.

HTTP 401/403, 429, 500/503, redirect, JSON inválido/incompatível, timeout e falha
de conexão encerram a execução, sem repetir ou renovar credenciais. Investigar
o motivo antes de uma nova execução autorizada; para 429, respeitar a limitação
do provedor. Não contornar erros recorrendo à entrada operacional. Não há dados
operacionais a restaurar: este perfil não cria nem utiliza banco temporário.

O diagnóstico inclui `http_status`, `etapa`, `endpoint` e `erro_provedor`.
`endpoint` contém somente o caminho aprovado, sem domínio, query string ou
fragmento. `etapa` é um nome interno, como `descoberta_categoria`,
`consulta_categoria`, `consulta_mais_vendidos`, `consulta_produto` ou
`consulta_ofertas`. O HTTP continua em `motivo`, por exemplo `http_403`.

Para classificar um erro 4xx/5xx, o perfil aceita somente JSON UTF-8 não comprimido
de até 4096 bytes. Duplicatas, constantes especiais, números decimais, objetos com
mais de 16 chaves, profundidade acima de oito e árvores acima de 128 valores são
rejeitados. A leitura e a classificação respeitam o mesmo prazo global; não há
nova requisição. O stream é fechado inclusive ao ultrapassar o tamanho permitido.
Corpo bruto, headers e mensagens livres não entram no resultado.

Somente os campos superiores `error` ou `code`, com formato
`[a-z][a-z0-9_]{0,63}` e valor presente em `PerfilColeta.CODIGOS_PROVEDOR`, podem
originar um código retornado. Essa lista explícita inclui `forbidden`,
`access_denied`, `unauthorized`, `invalid_token` e `insufficient_scope`.
Sem um único código reconhecido e seguro, o resultado é `nao_classificado`.
Um `status` informado pelo JSON deve corresponder ao HTTP. Um código permitido
é apenas o que o provedor informou: `forbidden` não comprova qual permissão falta.
Falhas na leitura do corpo mantêm o HTTP de erro; prazo global ou barreira de
segurança continuam interrompendo a operação. Nenhuma falha vira sucesso.

Os erros locais não usam mais o motivo ambíguo `configuracao_invalida`:

| Motivo | Significado |
| --- | --- |
| `token_vazio` | Valor ausente ou string vazia. |
| `token_formato_rejeitado` | Valor fora do envelope local permitido. |
| `token_exige_terminal_protegido` | Entrada sem terminal interativo. |
| `terminal_protegido_falhou` | Falha no prompt mascarado, sem fallback de entrada. |
| `terminal_entrada_encerrada` | EOF durante a entrada protegida. |
| `perfil_configuracao_invalida` | Termo ou limites inválidos. |
| `perfil_configuracao_falhou` | Falha interna ao validar o perfil. |
| `worker_pacote_invalido` | Pacote ilegível, excessivo ou com estrutura incorreta. |
| `worker_nonce_invalido` | Identificador de comunicação inválido ou divergente. |
| `worker_comunicacao_falhou` | Falha no pipe; a etapa distingue recepção e supervisão. |
| `worker_execucao_falhou` | Exceção não classificada na entrada do worker. |
| `worker_nao_confirmou_resultado` | Saída ausente, inválida ou incoerente com o encerramento. |
| `worker_encerramento_nao_confirmado` | Não foi possível confirmar o encerramento após uma falha. |

`requisicoes=null` permanece quando o supervisor não conhece a contagem: não
significa zero. Duração pode ser `null` antes da coleta; em falhas de comunicação,
a duração conhecida é a da supervisão. Após solicitar o encerramento por prazo,
interrupção ou falha de comunicação, o supervisor aguarda até cinco segundos
para recolher o processo. Se o encerramento não for confirmado, não iniciar
outra execução; verificar o worker antes de prosseguir.

O envelope do token permanece **inalterado**: 8–8192 caracteres ASCII de
`[A-Za-z0-9._-]`, sem espaços, aspas ou prefixo `Bearer `. A sintaxe geral de
Bearer admite também caracteres como `~`, `+`, `/` e preenchimento `=`, que este
perfil rejeita. Isso não comprova que o Mercado Livre emita esses formatos.
Compatibilidade com todos os formatos legítimos do provedor não foi demonstrada
offline. Não remover essas restrições para contornar uma falha; confirmar a
especificação aplicável antes de propor qualquer alteração. Formato aceito não
comprova validade, expiração ou permissões do token.

## Barreiras e verificação offline

Antes dos imports da aplicação, o worker remove credenciais herdadas do ambiente,
define `PYTHON_DOTENV_DISABLED=1`, desabilita bytecode e instala barreiras contra
SQLite (inclusive em memória), `.env`, dados operacionais, arquivos desconhecidos,
gravações, navegador, processos e imports de IA/afiliados/publicadores. Leituras
de código/dependências e certificados públicos necessários ao TLS são permitidas.
Falhas na aplicação das proteções bloqueiam a coleta. O ambiente é restaurado ao
sair da API em processo; para rede real, usar exclusivamente a CLI supervisionada.

Os testes novos usam HTTPX `MockTransport`, token fictício, relógio controlado e
a barreira externa de `suporte_publicacao_isolada`, que bloqueia toda rede real,
bancos fora do temporário, arquivos operacionais e processos. Até o supervisor
é simulado; nenhum processo real de coleta é iniciado nos testes novos.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_homologacao_coleta.py -v
```

Para incluir as regressões isoladas anteriores, sem descobrir testes operacionais:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -c "import sys, unittest; loader=unittest.TestLoader(); suite=unittest.TestSuite(loader.discover('tests', pattern=p) for p in ('test_migracao*.py', 'test_barreira_publicacao.py', 'test_publicacao*.py', 'test_ciclo_completo.py', 'test_homologacao_coleta.py')); result=unittest.TextTestRunner(verbosity=1, buffer=True).run(suite); sys.exit(not result.wasSuccessful())"
```

Essas barreiras protegem o fluxo conhecido e não constituem um sandbox para
código Python hostil ou dependências comprometidas. A CLI deve partir de um
interpretador e dependências confiáveis, sem serviços operacionais carregados.
Os patches são globais ao processo: não chamar a API de homologação dentro de
um bot, servidor ou processo concorrente. A primeira coleta autorizada ainda
deverá confirmar permissões, formatos reais e TLS no ambiente de destino.

Afiliados, IA e Telegram exigem homologações separadas e novas autorizações.
Uma coleta bem-sucedida neste perfil nunca autoriza envio ou gravação operacional.
