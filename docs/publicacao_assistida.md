# Publicação assistida — política ASSISTIDA_V1

Atualização de identidade: os transportes comerciais estão restritos ao canal
`@achadinhosclubr` (`-1004428293625`) e ao bot `@DrizvBot` (`8986443550`).
Configurações antigas podem ser consultadas/corrigidas explicitamente, mas não
autorizam outro destino. Recibos e tentativas já consumidos não são liberados.
Consulte [Identidade do Telegram](identidade_telegram.md) para a diferença entre
destino, remetente, assinatura e aparência, e para a configuração no aplicativo.

Implementada e testada somente offline nesta entrega. Nenhuma publicação real
foi executada. **O envio fica desabilitado por padrão.** Uma operação real futura
exige autorização específica do usuário e os requisitos abaixo.

## Duas políticas distintas

| | Assistida V1 | Comercial automatizada existente |
| --- | --- | --- |
| Conferência de anúncio, preço, vendedor, reputação, estoque e variação | Humana, individual, recente e registrada | Evidências comerciais independentes |
| Reputação | Operador declara ter conferido `5_green` | Fonte confiável precisa comprovar a política existente |
| Histórico comercial | Não exige para recomendação a preço conferido | Mantém dois dias, 24 h de intervalo, janela de 30 dias e demais regras |
| Desconto/economia/menor preço | Não permitidos neste modo, inclusive no título | Apenas segundo as regras existentes |
| Link de afiliado | Geração oficial e destino conferidos pelo usuário | Prova operacional independente continua exigida |
| Aprovação | Mensagem, oferta, bot e canal exatos | Reserva/autorização comercial existente |

Declarações permanecem `DECLARACAO_HUMANA`, com `comercial_verificado=false` e
`comissao_comprovada=false`. A fila e os preços não são promovidos a evidências
comerciais. Não há garantia automática contra golpes, estoque ou comissão.
`validacao_comercial`, CHECKs, triggers e validadores do modo automatizado não
foram enfraquecidos. O fornecedor operacional de evidências continua inalterado.

## Requisitos do canal

O usuário precisa confirmar individualmente que o canal é **público, próprio e
cadastrado no programa de afiliados**, e conferir as regras aplicáveis antes de
autorizar uma operação. O canal privado usado no teste técnico anterior não
satisfaz a exigência de canal público deste modo.

Antes do envio, a Bot API será consultada para verificar:

- `getMe`: ID numérico e username do bot esperado, `is_bot=true`.
- `getChat`: ID numérico exato, tipo `channel` e username público esperado.
- `getChatMember`: o mesmo bot administrador com `can_post_messages=true`.

Nome/título do canal sozinho não identifica o destino. A Bot API não comprova
que o operador seja dono do canal nem seu cadastro no programa de afiliados;
esses pontos são **declarações humanas registradas**, sem alegar verificação
independente. Os contratos de API foram simulados offline; a execução real ainda
precisa da homologação supervisionada autorizada.

## Preparar localmente, sem habilitar envio

Na raiz do projeto, no PowerShell:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\publicar_assistido.py --diretorio-revisao .\revisao_manual
```

Não lê `.env`, credenciais herdadas ou banco operacional. Não importa o
publicador automatizado. Reutiliza a fila persistente dedicada, os validadores de
URL e a composição factual existente. A abertura cria aditivamente a tabela
`envios_assistidos` e a configuração pública na versão 4 somente no banco de
revisão conhecido; fichas, decisões, estados incertos e prévias anteriores são
preservados. Banco desconhecido não é adotado. A versão 3 recebe apenas a tabela
aditiva `configuracao_assistida`, sem reconstruir dados ou liberar tentativas.

Use **sempre o mesmo diretório**. Ele passa a conter o registro oficial das
publicações assistidas e deve ser preservado com seu marcador. Não crie uma nova
base para repetir um envio, não apague o banco e não altere manualmente os estados.

Comandos:

```text
listar
buscar RTX 5060
ver 1
link 1
conferir 1
previa 1
publicar 1
sair
```

Sem o opt-in operacional, `publicar` responde `modo_assistido_desabilitado`, sem
pedir token ou fazer chamadas. `previa` exibe a mensagem legível e o estado do
registro, inclusive depois de reabrir o programa. O estado da ficha de revisão
e o estado de publicação assistida são distintos; consulte `previa` para o envio.

### Coleta e seleção existentes

Depois de autorização separada para coleta real, `coletar TERMO` pede a confirmação
`COLETAR_MERCADOLIVRE` e delega ao supervisor existente de `homologar_coleta.py`.
O Access Token continua no prompt mascarado do coletor. São mantidos um produto,
três ofertas, 12 GETs e 60 segundos; usa o modo de evidências públicas de
vendedores e a importação direta na fila. Não há um segundo radar, `/items/bulk`,
scraping, OAuth, cookies ou fallback após 403. Cada comando é uma coleta limitada;
não há agendamento, loop recorrente ou retry automático.

### Link e conferência individual

`link ID` recebe o meli.la gerado pelo usuário na ferramenta oficial e a URL
pública observada após navegar pelo link. São campos visíveis; não cole tokens,
cookies, URLs OAuth ou credenciais. O programa não abre navegador nem visita o
link. URLs incompatíveis ou com identidades contraditórias são rejeitadas pelos
validadores existentes.

`conferir ID` mostra a ficha e solicita:

1. Canal público: ID numérico e username; bot esperado: ID e username. Esses quatro
   dados públicos são reutilizados, sempre reapresentados para confirmação.
2. URL pública alcançada pelo link de afiliado, após a seleção desejada.
3. Tipo de seleção: `1 SEM_VARIACOES`, `2 VARIACAO_TRADICIONAL` ou `3 OPCAO_CATALOGO`.
4. Conforme o tipo, ID tradicional inteiro ou cor e Product ID conferidos. Depois,
   Item ID, vendedor, preço e reputação `5_green` atuais devem coincidir com a ficha.
5. No catálogo, confirmação explícita da cor e da identidade após a seleção.
6. Novos `SIM` para anúncio, vendedor, reputação, preço, estoque, variação, destino do
   afiliado, geração oficial, canal público, propriedade e cadastro no programa.

### Correção de campos e configuração pública

Valor inválido repete somente a pergunta atual, sem perder as respostas públicas
anteriores e sem reiniciar os 15 minutos. Campos numéricos, preço, URL e identidade
recebem validação imediata. `129,00`, `129.00` e valores BRL com milhar reconhecido
são aceitos quando correspondem ao preço da ficha. Preço/vendedor/ID realmente
diferentes exigem cancelar e atualizar/reimportar a oferta; não confirmar dados antigos.

A tela inicial oferece `SIM`, `EDITAR` ou `CANCELAR` para a configuração. Em
`EDITAR`, escolha apenas `destino`, `canal_username`, `bot_id` ou `bot_username`;
use `PRONTO` para reapresentar o conjunto e confirmar individualmente. Esses
valores ficam na base dedicada, inclusive entre sessões. Conferências anteriores
reconhecidas podem fornecer **somente essa projeção pública** quando ainda não há
preferências salvas. Não se lê `.env`, token, logs ou configuração operacional.

Nenhuma declaração humana é preenchida com base na configuração ou em respostas
anteriores. Enter vazio é inválido; `NAO` ou `CANCELAR` não aprovam a conferência.
EOF/Ctrl+C encerram a sessão de forma conservadora. Ao completar 15 minutos desde
a abertura do formulário, ele expira, inclusive durante correções ou confirmação
de configuração. É necessário iniciar uma nova conferência explícita.

Preferências não movem uma mensagem já preparada para outro canal. Para mudar
canal/bot de uma oferta, faça nova conferência; a mensagem e o destino efetivos
continuam visíveis antes da frase final. Histórico e incertezas não são apagados.

### Variação tradicional, opção de catálogo e User Products

Um `variation_id=null` não comprova ausência de opções de cor. O novo formulário
não força declarar ausência: escolha `3 OPCAO_CATALOGO` quando houver opções na
página de catálogo. Registra cor, produto, anúncio, vendedor e preço como
**declaração humana**, mantendo `variation_id=null` e sem criar um identificador
de opção, `user_product_id`, `family_id` ou equivalência entre produtos.

Em `2 VARIACAO_TRADICIONAL`, continua obrigatório o inteiro exato coletado. Um
Product ID `MLB...` ou `product_trigger_id` não pode ser usado nesse campo.
`1 SEM_VARIACOES` exige uma escolha humana explícita compatível com a coleta.

Para o caso relatado do P20i, a URL com caminho `/p/MLB24028629` e parâmetros
`product_trigger_id`/`picker` não comprova o anúncio ou o identificador da opção.
O parâmetro permanece opaco: registra-se apenas sua presença, sem guardar tracking
nem interpretar seu valor como ID. Depois de selecionar preto, o usuário precisa
conferir novamente **o mesmo produto, Item ID, vendedor e preço** e confirmar a
cor. IDs de exemplo do relato foram reproduzidos somente em fixtures; nenhum
dado atual dessa oferta foi consultado nesta rodada.

Se esses dados mudarem, ou não puderem ser confirmados, não concluir. Seletores
contraditórios de anúncio/produto continuam rejeitados. Uma cor incompatível com
as cores explícitas do nome coletado também bloqueia; nomes genéricos não são
tratados como prova de cor. A mensagem informa `Cor conferida: ...` e orienta
conferir a opção antes da compra. A cor entra no hash: mudá-la invalida a
confirmação anterior. Isso não autentica estoque, atribuição ou comissão.

A documentação oficial distingue variações tradicionais, produtos de catálogo
(inclusive produtos pai/filho) e User Products/famílias. Esses identificadores não
são intercambiáveis. Não foi comprovado que este anúncio específico use User
Products, nem localizada definição oficial que autorize mapear `product_trigger_id`
para `variation_id`. Não implementamos consultas novas para tentar inferir isso.

Fontes oficiais consultadas: [User Products](https://developers.mercadolivre.com.br/pt_br/produto-consulta-de-usuarios/user-products),
[Preço por variação](https://developers.mercadolivre.com.br/pt_br/guia-para-produtos/preco-variacao)
e [Buscador de produtos](https://developers.mercadolivre.com.br/buscador-de-produtos).
A abertura integral dessas páginas retornou HTTP 403; a consulta utilizou os
trechos indexados da documentação oficial, com autorização do usuário. Não houve
consulta às APIs, anúncios, vendedores ou credenciais reais.

Uma URL só de produto pode ser aceita como declaração se o usuário também
conferir e informar o anúncio, vendedor, preço e variação exatos. Isso **não**
comprova o anúncio pelo programa; continua declaração humana. Página social sem
identidade de produto/anúncio ou destino contraditório não basta. O usuário deve
abrir o link, seguir a recomendação correta e conferir o destino atual; uma página
social pode mudar ou conter vários produtos. Atribuição/comissão não são inferidas.

Se o preço ou a identidade divergirem, não confirme dados antigos: atualize/reimporte
o candidato, anexe o link correto e faça nova conferência. Candidato rejeitado
precisa de uma nova decisão explícita na revisão antes de ser conferido novamente.

A validade é **15 minutos desde o início da conferência no terminal**, não desde
seu término. Mudanças na versão da ficha, preço, nome, vendedor, variação, link,
mensagem, bot ou destino invalidam a confirmação antiga. A prévia é um snapshot;
`publicar` não regenera uma mensagem diferente silenciosamente. O horário da coleta
pode ser mais antigo: o preço atual exige nova conferência humana, sem reescrever
a observação original como se fosse prova da API.

O texto tem publicidade, preço observado, características literais e aviso de
alteração de preço/disponibilidade. Não repete o título completo, não chama IA,
não inventa benefícios e recusa títulos com percentuais, cupom ou alegações de
desconto/economia. Não há cálculo de desconto mesmo quando existir histórico.

## Habilitar futuramente — somente após autorização operacional específica

O comando abaixo **pode publicar uma mensagem real** depois das confirmações.
Não foi executado nesta entrega. Não forneça token na linha de comando, em
arquivos, no chat ou por variável de ambiente.

```powershell
# Apenas flags não secretas nesta sessão; não altera o .env.
$env:MODO_SIMULACAO = 'true'
$env:PUBLICACAO_ATIVA = 'false'
.\.venv\Scripts\python.exe -X utf8 -B app\publicar_assistido.py --diretorio-revisao .\revisao_manual --autorizar-envio-assistido
```

As flags antigas continuam mantendo o modo automatizado desativado; o opt-in
assistido existe somente no novo script e no processo atual. Flags herdadas
contraditórias bloqueiam a habilitação. Não use o publicador antigo para executar
essa política, não altere as flags antigas para true/false de operação automática.

Depois de `conferir ID`, use `publicar ID`. O terminal mostrará mensagem, bot,
ID e username do canal e solicitará a frase individual:

```text
PUBLICAR_ASSISTIDO ID ID_NUMERICO_DO_CANAL HASH_DA_PREVIA
```

Copie a frase exata mostrada; o sufixo de hash identifica o snapshot e a aplicação
compara o hash completo internamente. Cancelar, informar outra frase ou não
confirmar não pede token nem faz chamadas. Depois da confirmação, o token do bot
é digitado exclusivamente no prompt mascarado de um terminal interativo.

O programa fará as três consultas Bot API acima e, se tudo continuar válido,
**um único `sendMessage`**. Sem retries, redirects, proxies de ambiente ou outras
chamadas. Respostas são limitadas a 64 KiB; compressão é rejeitada, corpo bruto,
headers, URL autenticada e exceções remotas não são registrados. O token não é
salvo. Há timeout de 15 segundos por fase de I/O; isso não é prazo físico global
como o supervisor da coleta. Interrupção após iniciar o envio é inconclusiva.

## Persistência, duplicidade e incerteza

`CONFERIDA` não autoriza envio. A confirmação explícita consome o snapshot em uma
transação `BEGIN IMMEDIATE`, persistindo `ENVIANDO` **antes** do POST. A chave
`(item_id, telegram)` impede outra tentativa do mesmo anúncio, inclusive com
outro candidato, preço, link ou destino. Não há republicação nesta versão.

O transporte exige uma permissão em memória, vinculada ao snapshot/processo,
emitida depois de confirmar o commit, rechecando contexto/validade e consumida
uma única vez. Um helper direto não recebe autoridade a partir de um JSON.

Recibo válido exige message ID inteiro positivo, chat do canal oficial e mesmo
texto. `sender_chat` e `from`, quando presentes, precisam corresponder ao canal
e bot oficiais; `author_signature` é validada como metadado, sem guardar seu
texto. Ausência de um campo opcional não comprova aparência. Resultado:

- `CONFIRMADA`: recibo e gravação local confirmados; não permite repetição.
- `BLOQUEADA`: bot/canal/permissão não confirmados antes do envio. Outra tentativa
  é sempre explícita e exige confirmação individual, com conferência ainda válida.
- `INCERTA`: possível envio, timeout, resposta inválida, HTTP de erro após iniciar
  a tentativa ou recibo divergente. Sem retry automático.
- `ENVIANDO` ao reabrir: a tentativa ficou interrompida ou sua gravação final não
  foi confirmada. Também bloqueia qualquer repetição.

Falha no commit que reserva a tentativa impede o POST. Falha na gravação depois
do recibo não é tratada como falha remota: o registro continua bloqueado. Fechar o
programa, trocar token, atualizar a oferta ou reiniciar o PC não libera o anúncio.
Não há comando para apagar/desbloquear tentativas incertas. Preserve o estado,
confira o canal manualmente e solicite reconciliação específica sem repetir.
Reabrir com `previa ID` mostra o estado. `publicacao_autorizada=false` no resultado
significa que ele não é uma autorização reutilizável; `CONFIRMADA` informa envio.

Os snapshots anteriores são preservados em histórico até 100 conferências por
anúncio, limitado a 1 MiB por registro, sem apagar dados para atingir o teto.
Somente informações públicas estruturadas e declarações entram na auditoria;
URLs longas são reduzidas aos IDs reconhecidos, sem parâmetros de tracking.

### Limites importantes

A revisão e o Telegram não formam uma transação distribuída. Depois de persistir
`ENVIANDO`, uma alteração/interrupção pode ocorrer quando o envio já começou;
ela não garante cancelamento remoto. Por isso a tentativa fica consumida e
resultados inconclusivos exigem reconciliação, nunca uma suposição de falha.

Os fluxos que passam pela **mesma base de revisão** bloqueiam reciprocamente
solicitações assistidas e automatizadas pendentes, incertas ou confirmadas do
mesmo anúncio. O banco operacional legado não é consultado ou sincronizado por
este modo. Não execute publicadores legados em paralelo, não use múltiplas bases
para o mesmo canal e confira publicações manuais anteriores. Antes de futuramente
habilitar os dois modos juntos, será necessária uma autoridade de deduplicação
compartilhada também pelos pontos de entrada legados. Nenhuma integração oculta
ou falsa garantia sobre esse histórico externo foi acrescentada.

## Testes offline

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_publicacao_assistida.py -v -b
.\.venv\Scripts\python.exe -X utf8 -X faulthandler -B -m unittest discover -s tests -p 'test_*.py' -v -b
git diff --check
```

Os testes usam exclusivamente barreiras existentes contra credenciais, rede real
e SQLite externo, HTTP MockTransport e dados fictícios. Cobrem política, links,
expiração, invalidação, identidade/permissões do Telegram, fechamento de streams,
respostas hostis, consumo único, concorrência, falhas de gravação e reabertura em
DELETE/WAL. O modo comercial automatizado continua com sua suíte independente.

Validação final desta entrega: **949 testes da suíte completa aprovados** (916
anteriores + 33 novos), em 638,700 segundos. Direcionados: 33 assistidos, 34 de
persistência e 25 do fluxo automatizado aprovados. `git diff --check` sem erros.
Nenhum acesso a arquivos confidenciais/bancos operacionais, HTTP real ou publicação.

Foi reproduzido e corrigido um defeito diretamente relacionado ao journal: o
filtro `LIKE 'sqlite_%'` usava `_` como curinga e podia esconder um trigger
`sqliteX...`. Agora o prefixo interno é filtrado literalmente com `GLOB`, e esse
objeto incompatível bloqueia o acesso antes de gravar ou enviar. Não há remoção
automática de triggers nem reparo de dados.

Arquivos desta etapa: `app/publicacao_assistida.py`, `app/publicar_assistido.py`,
`app/persistencia_revisao.py`, `app/mensagens_publicacao.py`,
`app/fluxo_semiautomatico.py`, `tests/test_publicacao_assistida.py` e os guias de
publicação assistida, fluxo semiautomático e revisão manual. Alterações anteriores
preservadas; sem commit ou push.

## Validação da correção de catálogo e formulário

- 19 regressões novas em `tests/test_conferencia_catalogo_assistida.py` aprovadas.
- Os 33 testes anteriores da publicação assistida continuam aprovados.
- Suíte completa: **968 testes aprovados** (949 anteriores + 19 novos), em 505,844 segundos.
- `git diff --check` sem erros. Testes somente com SQLite temporário e Telegram
  simulado; nenhuma oferta real, credencial ou base operacional foi consultada.
- A pesquisa externa ficou restrita ao uso autorizado da documentação pública;
  nenhuma API de anúncios, vendedores, User Products ou Telegram foi chamada.
- Os validadores do modo comercial automatizado não foram alterados.

Arquivos desta rodada: `app/publicacao_assistida.py`, `app/publicar_assistido.py`,
`app/persistencia_revisao.py`, `tests/test_conferencia_catalogo_assistida.py` e
este guia. Alterações anteriores preservadas, sem commit ou push.

Para usar as correções, encerre a sessão antiga e reabra o terminal assistido
com o **mesmo diretório de revisão**. Não reutilize uma conferência antiga para
presumir a cor: faça `conferir ID`, selecione `3 OPCAO_CATALOGO`, registre a cor
e confira novamente as identidades e o preço. Examine a nova prévia. A execução
real de `publicar` continua dependendo da autorização operacional separada e de
todas as verificações já existentes.
