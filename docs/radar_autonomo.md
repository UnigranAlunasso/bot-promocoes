# Histórico dedicado e agenda do radar

O novo `app/radar_autonomo.py` reutiliza o modelo de snapshots, o supervisor
isolado, a revisão persistente, a priorização por reputação do perfil e a
deduplicação existentes. Não importa o gerador Edge, o publicador ou o cofre OAuth.
Não publica, aprova, gera links, inventa desconto ou transforma declarações em
provas comerciais. As alterações de afiliados em lote continuam disponíveis.

## Armazenamento permanente

A abertura exige diretório explícito chamado `radar_autonomo`, fora de `data`,
`.git`, `.env`, `logs` e `backups`. O arquivo fixo é `radar.sqlite3`, identificado
por `.radar-v1`, application ID, versão e esquema exatos. Não adota bancos sem
marca nem tenta reparar esquemas. Symlinks, junctions e hardlinks são recusados;
objetos extras, inclusive triggers, bloqueiam operações. Não há `integrity_check`
global que execute expressões desconhecidas. Falha durante inicialização pode
deixar um armazenamento incompleto: ele bloqueia a abertura, sem apagar arquivos.

O esquema de snapshots foi extraído para uma constante da implementação antiga,
mantendo seus contratos. O adaptador experimental temporário permanece disponível.
O adaptador permanente aceita **somente OBSERVADO**, nunca provas comerciais.
Não mistura registros comerciais verificados, nem transfere dados de bancos antigos.
Não existe remoção automática de capturas ou política nova de retenção histórica.

A versão atual do esquema dedicado é **3**. Na próxima abertura autorizada de
uma base v1 reconhecida, a atualização aditiva cria `acompanhamentos` e recupera
as identidades já presentes em `observacoes_preco`. Bases v1 e v2 reconhecidas
recebem também `reconciliacoes`, para registrar liberações explícitas da agenda.
Capturas, acompanhamentos, agenda, bloqueios e pacotes pendentes são preservados.
DDL, preenchimento e validação final ficam
na mesma transação; falha reverte a atualização. Bases sem marca ou com esquema
desconhecido continuam bloqueadas. Isso vale também para a abertura por `status`
ou `oportunidades`; bases v1/v2 ainda exigem essa atualização local. Nesta rodada
a atualização foi executada exclusivamente em bancos temporários de teste.

A configuração persistida é analisada por `carregar_json_publico` e
`validar_categorias` mesmo quando o chamador não fornece categorias. JSON
inválido, estrutura diferente das oito áreas, IDs malformados ou repetidos
bloqueiam com `configuracao_persistida_radar_invalida`.

O pacote pendente aceita os envelopes históricos `{"ofertas": [...]}` e
`{"ofertas": [...], "ordem_revisao": [...]}`, com até três ofertas. Reutiliza
identidade, preço, horário com timezone e o modelo de revisão **em memória**
para validar ordem e conflitos. Não abre banco de revisão. Capturas antigas não
são rejeitadas por frescor nesta validação de armazenamento; isso não as torna
aptas a publicar. Estruturas desconhecidas ou dados inválidos bloqueiam com
`pacote_pendente_radar_invalido`; fase PENDENTE_IMPORTACAO sem pacote bloqueia com
`pacote_pendente_radar_ausente`. Não há normalização gravada ou reparo automático.

As duas verificações ocorrem antes do DDL/preenchimento de v1/v2 e novamente na
validação final, dentro da transação, também para v3. Uma rejeição preserva a
versão, o esquema e todos os registros anteriores. O procedimento de backup está
em [backup_radar_verificavel.md](backup_radar_verificavel.md); foi apenas preparado,
não executado no armazenamento real.

São persistidos o mapa público de categorias, o cursor, a próxima execução,
falhas, bloqueios, capturas e uma importação local pendente. O resultado remoto
é reduzido aos campos públicos de oferta; não armazena token, headers, corpo
HTTP, URL OAuth ou exceções livres. A conexão do armazenamento é própria e fecha
ao sair do contexto. Escritas críticas usam transação SQLite; exclusão de ciclos
usa lock do SO (`msvcrt` no Windows, `flock` no Linux), liberado ao encerrar processo.

## Esquema v4 e telemetria por ciclo (etapas 3B e 3C)

A inicialização continua criando v3. A abertura comum de v1/v2 mantém o caminho
existente até v3. Somente o subcomando `migrar-v4` promove uma base v3 existente.
O exemplo abaixo se aplica a uma **fixture SQLite sintética** já inicializada.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\radar_autonomo.py migrar-v4 --diretorio C:\TEMP\ensaio\radar_autonomo
.\.venv\Scripts\python.exe -X utf8 -B app\radar_autonomo.py status --diretorio C:\TEMP\ensaio\radar_autonomo
```

O comando verifica o marcador, a identidade do arquivo, o `application_id`, o
esquema e os metadados antes da DDL. Usa o mesmo lock da agenda e uma transação
`BEGIN IMMEDIATE`. A inclusão das tabelas e da coluna, o `user_version=4` e a
validação final pertencem a essa transação. O sucesso imprime
`ESQUEMA_V4_VALIDADO`. Sobre v4 íntegro, a mesma ação apenas valida.

| Estrutura | Contrato |
|---|---|
| `ciclos_http` | ID local positivo. `INDISPONIVEL` exige total NULL, `COMPLETA` aceita 0 a 12, `PARCIAL` aceita 1 a 12. |
| `eventos_http` | Chave primária (ciclo, sequência de 1 a 12), GET, família e resultado da lista fechada v1, status e duração em ms quando conhecidos. |
| `ciclos_observacoes` | Chave primária (ciclo, observação). A mesma captura pode ser referenciada por ciclos diferentes. |
| `agenda.ciclo_atual_id` | Referência opcional ao ciclo. A migração deixa NULL e cria as três tabelas vazias. |

As conexões do radar ativam chaves estrangeiras. Na abertura de v4, a validação
confere a DDL exata, `integrity_check`, `foreign_key_check`, a contagem por ciclo,
a sequência contígua e a presença de tentativa inconclusiva em ciclos parciais.
O `status` informa `user_version=4` após validação. As consultas de histórico
continuam disponíveis. Em v4, a abertura comum entrega uma conexão em
`query_only`. A CLI pede acesso operacional explicitamente em `executar`
e `desbloquear`. O v3 mantém o protocolo anterior e não grava eventos HTTP.

### Reserva e conclusão em v4

1. Sob o lock da agenda, o pai insere uma linha em `ciclos_http`. O SQLite
   atribui a chave primária inteira local. O pai grava esse ID na agenda,
   avança o cursor e reserva `EM_COLETA` na mesma transação. Uma agenda
   desabilitada, bloqueada ou ainda não vencida não reserva ciclo.
2. Após o commit, o pai pode consultar o provedor OAuth e iniciar o supervisor.
   O worker recebe apenas um campo adicional, `ciclo_id`, no pipe autenticado
   pelo nonce. A resposta v1 deve devolver exatamente esse inteiro. As
   execuções sem reserva continuam a usar `ciclo_id=null`. Permanecem os
   limites de 12 GETs, 60 segundos e 65.536 bytes UTF-8 para o resumo.
3. O pai valida a identidade, sequência, contagem, famílias, status e resultados
   e grava somente os campos da tabela. URLs, valores de autenticação, dados de
   vendedores e texto livre ficam fora da telemetria. O último status conhecido
   de um GET que falhou durante a leitura do corpo pertence ao próprio evento.
4. Uma única transação confirma a telemetria, a decisão da agenda e, quando há
   ofertas aproveitáveis, as observações, seus vínculos e o pacote de revisão.
   A deduplicação conserva uma única captura mesmo quando ela está vinculada a
   dois ciclos. A fila de revisão tem seu próprio commit. Só após a importação
   confirmada o pai limpa o pacote. A recuperação repete apenas a operação local
   idempotente e conserva um bloqueio de acesso já registrado.

| Evidência recebida | Registro e decisão |
|---|---|
| Todas as tentativas contabilizadas | `COMPLETA`. Pode incluir um GET com erro HTTP ou de leitura. O estado operacional depende do resultado da coleta. |
| Recusa do provedor antes de iniciar o worker | `COMPLETA`, zero GETs do coletor, bloqueio OAuth. |
| Eventos válidos com tentativa inconclusiva | `PARCIAL`. O total conta as tentativas identificadas no envelope v1. A coleta fica bloqueada. |
| Intenção sem retorno, processo interrompido, resumo inválido ou de outro ciclo | `INDISPONIVEL`, total `NULL`. Nenhum evento é inferido. Uma negativa HTTP confirmada mantém seu bloqueio. |
| HTTP 5xx confirmado, sem ofertas e com telemetria completa | Registra o status e adia a agenda com o intervalo de falha existente. |

O ID permanece na agenda enquanto houver intenção, pacote ou bloqueio deste
ciclo. Conclusão sem bloqueio ou reconciliação explícita liberam a referência
quando não há pacote. As linhas de telemetria e os vínculos permanecem no
histórico. Pendências herdadas do v3 podem ter ID nulo. A migração não reconstrói
seus eventos. Para ciclos antigos, os eventos e vínculos mostram o que foi
observado. O esquema v4 não mantém uma cópia de cada fase anterior da agenda.

Se houver erro SQLite na reserva, conclusão ou limpeza do pacote, a execução
para. Sob o mesmo lock, o pai tenta reler o estado persistido em uma conexão
independente `mode=ro`, com `query_only`. O diagnóstico inclui a fase, a
existência de pacote e o último ciclo quando essa leitura funciona. Se a
leitura falhar, o estado permanece indeterminado. Um erro perto do commit
exige conferir esse resultado antes de retomar. Uma intenção não resolvida
continua exigindo reconciliação explícita. A verificação não repete o worker.

Antes de qualquer adoção operacional serão necessárias autorização específica,
ausência de instâncias concorrentes e cópia consistente com restauração
verificada conforme [o procedimento de backup](backup_radar_verificavel.md).
Preserve o original, o manifesto e os backups existentes. Após erro perto do
commit, interrompa a operação e confira a versão, esquema, integridade e dados
de controle em cópia isolada. Uma versão incompatível com seus objetos, uma
referência órfã ou uma validação incompleta exige investigação. Não repita
a migração nem restaure automaticamente.

## Contabilidade da coleta e da revisão

O resumo de descoberta e revisita apresenta `contagem_coleta` com totais
separados para produtos e ofertas. A contagem é por entrada recebida em
resposta estruturalmente aceita. Uma entrada examinada recebeu uma decisão
de seleção ou descarte, inclusive nos filtros anteriores às consultas
individuais. Os campos legados `produtos_examinados` e
`ofertas_examinadas` continuam medindo as consultas de detalhes e as ofertas
da amostra submetidas ao filtro de catálogo, respectivamente.

- `descartados` é a soma dos motivos permitidos. Cada entrada conta apenas no
  primeiro critério que a excluiu, como identidade divergente, repetição,
  termo incompatível, moeda ou preço.
- `fora_da_amostra` conta entradas que sobraram quando a seleção parou ou
  atingiu o limite. A quarta oferta compatível com a identidade de busca,
  por exemplo, fica fora da amostra quando o teto é três.
- `sem_decisao` conta entradas recebidas cujo exame ficou incompleto após
  uma interrupção. Se o supervisor perdeu o resumo, a contagem fica ausente.
- `fichas_revisao` mede as operações confirmadas na fila. Uma captura mais
  recente pode atualizar a ficha. Repetições idênticas ou mais antigas
  contam como deduplicação. Uma recuperação reporta as operações dessa
  importação local. Em um ciclo novo, `fora_da_revisao_por_diversificacao`
  mede as ofertas válidas mantidas no histórico que não entraram no pacote.

Os contadores ficam no resumo e não exigem migração. Seleção indica adequação
ao fluxo de descoberta. As regras vigentes de validação comercial e
publicação continuam a reger a elegibilidade.

## Configurar os oito IDs oficiais

Não foram lidos IDs de configuração operacional, nem inventados IDs de categorias.
O usuário deve fornecer um JSON público, com **exatamente** estas oito chaves:

```json
{
  "informatica": "MLB_ID_OFICIAL",
  "eletronicos": "MLB_ID_OFICIAL",
  "celulares": "MLB_ID_OFICIAL",
  "eletrodomesticos": "MLB_ID_OFICIAL",
  "ferramentas": "MLB_ID_OFICIAL",
  "casa": "MLB_ID_OFICIAL",
  "beleza": "MLB_ID_OFICIAL",
  "games": "MLB_ID_OFICIAL"
}
```

O exemplo tem placeholders inválidos: substitua pelos IDs distintos confirmados
na API/documentação oficial. O formato não prova que um ID existe nem que a área
foi corretamente escolhida; o coletor existente consulta a categoria e confirma
o ID nos ciclos de descoberta. Revisitas usam o produto já acompanhado. O mapa
não pode mudar silenciosamente depois da criação.
Uma alteração futura de mapa exige procedimento específico; não recrie a base
para zerar o cursor ou desbloquear problemas.

Após autorização de uso do armazenamento dedicado, o usuário poderá executar:

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Get-Content -Raw -Encoding utf8 .\categorias-radar.json | .\.venv\Scripts\python.exe -X utf8 -B app\radar_autonomo.py inicializar --diretorio .\radar_autonomo
.\.venv\Scripts\python.exe -X utf8 -B app\radar_autonomo.py status --diretorio .\radar_autonomo
```

Nesta entrega foram usados somente diretórios temporários e IDs fictícios nos
testes. Nenhum banco existente ou arquivo local de lote foi aberto pelo Codex.

## Agenda desabilitada por padrão

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\radar_autonomo.py executar --diretorio .\radar_autonomo
```

Esse comando retorna `DESABILITADO` antes de abrir armazenamento ou pedir token.
Não cria serviço, tarefa agendada ou autostart. O intervalo padrão é 900 segundos,
com mínimo de 300 e máximo de 86400; não permite loops rápidos para ampliar quotas.
A próxima execução é persistida antes da coleta. Uma chamada executa uma categoria,
avança o cursor e respeita os mesmos 12 GETs/60 segundos, três detalhes e três
ofertas. O período é entre ciclos, não entre todos os oito grupos juntos.

Somente após **homologação específica e autorização separada**, a execução real
poderá usar:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\radar_autonomo.py executar --diretorio .\radar_autonomo --diretorio-revisao .\revisao_manual --intervalo 900 --habilitar-agendamento
```

Além da flag, exige terminal interativo, a frase `AUTORIZAR_RADAR_SEM_PUBLICACAO`
e Access Token mascarado. Sem `--continuo`, executa no máximo um ciclo devido.
Acrescentar `--continuo` mantém um loop de consulta da agenda a cada 30 segundos;
essa consulta local **não** significa um GET de API a cada 30 segundos. O token
fica somente em memória, não é renovado por esse comando e nunca vai em argv ou
ambiente do worker. O perfil consulta vendedores públicos e preserva reputações
desconhecidas como desconhecidas; erros de acesso não acionam alternativas.

### Códigos de saída de `executar`

- `0` com `COLETADO` indica ciclo concluído e importação confirmada.
- `0` com `AGUARDANDO`, `DESABILITADO` ou `IMPORTACAO_RECUPERADA` indica
  que nenhuma coleta foi iniciada nessa execução da agenda.
- `2` indica bloqueio, adiamento, coleta parcial, erro ou resultado não confirmado.
  O comando encerra ao receber esse resultado. Consulte o diagnóstico antes
  de decidir como retomar.

## Recuperação e negativas de acesso

- Antes de chamar o provedor/worker/coletor, a agenda confirma uma intenção
  durável: `fase=EM_COLETA`, cursor e próximo horário, numa transação própria
  `BEGIN IMMEDIATE`. Qualquer erro nesse UPDATE ou commit impede a chamada.
  Se o commit ficar incerto, a execução termina sem iniciar o worker.
- HTTP 5xx com resultado conclusivo do worker adia o próximo ciclo: espera
  progressiva, limitada a seis horas. Não repete o GET
  no mesmo ciclo. A rotação avança; não recomeça imediatamente a mesma categoria.
- Timeout, falha de conexão ou resposta não conclusiva não provam que uma chamada
  falhou antes de chegar à API. Agora bloqueiam para reconciliação; não retomam
  automaticamente por backoff, mesmo depois de reiniciar. Isso é uma mudança
  intencional em relação à versão anterior.
- Capturas válidas anteriores a uma falha posterior são preservadas como
  observadas e podem ir para revisão. A importação local não remove o bloqueio.
- HTTP 4xx, inclusive 401/403/429, persistem `acesso_negado` e bloqueiam novas
  chamadas, inclusive após reiniciar. Nem aguardar o intervalo desbloqueia.
  Se a gravação desse bloqueio falhar, a intenção EM_COLETA já confirmada não é
  apagada: ela própria impede qualquer nova chamada. Não se depende de uma
  segunda escrita SQLite para preservar a segurança.
- Falhas de token/provedor bloqueiam `oauth_nao_confirmado`. Resultado ou término
  de worker não confirmados também bloqueiam. Não se presume que a chamada falhou.
- Se o processo morrer em `EM_COLETA`, sem resultado durável, a próxima execução
  retorna `interrupcao_incerta` e não acessa a API, sem precisar gravar outro
  bloqueio. É necessária conferência humana:
  não se sabe se uma negativa de acesso foi recebida antes da interrupção.
- Após salvar capturas e pacote pendente, a revisão é importada separadamente.
  Uma interrupção nessa janela é recuperada localmente, sem HTTP novo. Replay
  da captura é idempotente e a revisão mantém um candidato por identidade.
  O pacote confirmado não pode ser sobrescrito. Mesmo um checkpoint antigo com
  fase PRONTO é recuperado quando seu pacote está presente. Uma falha SQLite
  depois do commit das capturas não pode redefini-lo como coleta nova.
  A limpeza só ocorre após confirmar a importação local e conferir o pacote
  exato; se a confirmação se perder, a importação pode ser repetida localmente.
  Uma intenção EM_COLETA tem precedência: mesmo que exista pacote pendente,
  ele fica preservado e sua importação aguarda reconciliação. Importar dados
  não é prova de que o worker terminou.
- SQLite e a revisão são bancos separados: não há transação distribuída. Uma
  confirmação local perdida não prova que a importação não aconteceu. Não apagar
  bancos para resolver uma incerteza. Capturas e decisões anteriores são preservadas.

`status` informa `intencao_pendente`, `requer_reconciliacao` e um contexto opaco
da pendência. `bloqueio` vazio não libera uma intenção EM_COLETA. A leitura não
renova token ou resolve journal. Um diagnóstico de bloqueio pode trazer
`persistencia_bloqueio_confirmada=false`: isso não significa liberação nem
confirma que o UPDATE deixou de ser confirmado; a intenção anterior continua
sendo a proteção durável.

Somente após conferir o término do worker, o resultado anterior e as permissões
pelos meios legítimos, o usuário poderá reconciliar explicitamente:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\radar_autonomo.py desbloquear --diretorio .\radar_autonomo
```

O terminal exige, sem preencher respostas automaticamente:

1. `CONCLUSAO_E_PERMISSOES_CONFERIDAS`.
2. `REVALIDAR_RADAR`.

O contexto capturado antes dos prompts deve continuar igual dentro da transação.
Uma confirmação antiga não libera uma execução posterior. Pela API Python,
`desbloquear` exige `decisao` e `contexto` explicitamente; a chamada antiga com
apenas a frase não libera mais a agenda.

Registro e liberação são confirmados juntos. `reconciliacoes` guarda somente
data UTC, fase anterior, bloqueio anterior e o código da decisão humana. Não
contém corpo HTTP, credenciais ou texto livre; não há remoção automática desse
histórico. Se INSERT, UPDATE ou commit falhar, não se presume liberação: é preciso
consultar o estado antes de qualquer outra ação. A reconciliação não executa
coleta, não resolve OAuth e não limpa reservas/publicações. Não deve ser usada
para contornar 403. Após liberar, iniciar coleta ainda exige autorização própria.
Esta implementação não fez nenhuma reconciliação no armazenamento real.

## Comparação e oportunidades

O comparador lê somente o mesmo anúncio, produto, vendedor, variação declarada e
BRL, em 30 dias anteriores à captura atual. Exige **duas observações anteriores**,
em dois dias UTC distintos, separadas por pelo menos 24 horas. Duas capturas no
total ainda não bastam: é necessário o histórico anterior e a captura atual.
Só identifica queda quando o preço atual é inferior ao menor anterior. O
resultado é **queda observada**, com `desconto_comercial_comprovado=false`.
Preço observado não prova estoque, variação, reputação ou desconto comercial.

Todos os preços válidos do lote são guardados; para a revisão, seleciona-se um
candidato por produto respeitando a preferência de vendedor recebida do perfil.
Na ordenação entre produtos, quedas observadas vêm antes de vantagem desconhecida.
Gift cards ao valor nominal vão para baixo: a identificação exige a classe no
título e valor BRL explícito igual ao preço. Não se inventa valor nominal a partir
de um número de modelo, nem se usa moeda estrangeira como referência em reais.
Nenhum desses critérios é aprovação e gift cards não são apagados automaticamente.

Os últimos 20 produtos observados em seis horas são enviados ao worker como IDs
públicos a ignorar, evitando buscar sempre o primeiro do ranking. Depois dessa
janela podem ser observados novamente na descoberta. Essa exclusão não bloqueia
a revisita planejada de uma identidade conhecida. Se todos os candidatos da
descoberta estiverem recentes, o ciclo pode ficar vazio sem aumentar os limites.

Ranking consultivo local:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\radar_autonomo.py oportunidades --diretorio .\radar_autonomo --diretorio-revisao .\revisao_manual
```

O comando lê a **última captura persistida de cada identidade exata**
`item_id + vendedor + variation_id`, em vez de usar somente a data/preço da ficha.
Se o Product ID mudou, usa a nova série do catálogo sem misturar os dois produtos.
NULL continua distinto de uma variação concreta e não comprova uma opção/cor.

A saída mantém `preco` como preço observado atual, `comparacao` e
`publicacao_autorizada=false`. Acrescenta vendedor, variação e `diagnostico`:

| Campo | Significado |
| --- | --- |
| `quantidade_observacoes` | Total persistido da série exata, exclusivamente OBSERVADO |
| `primeira_observacao`, `ultima_observacao` | Extremos dessa série, em UTC |
| `dias_distintos` | Quantidade de datas UTC da série total |
| `menor_preco_observado` | Menor preço da série total, incluindo a captura atual; não é alegação publicitária |
| `preco_atual_observado` | Preço usado na análise; NULL quando não há captura persistida |
| `intervalo_observacoes_horas` | Amplitude entre os extremos da série total |
| `quantidade_anteriores_comparaveis`, `dias_anteriores_distintos` | Cobertura anterior à atual, somente nos 30 dias |
| `primeira_anterior`, `ultima_anterior`, `intervalo_anteriores_horas` | Extremos e intervalo da janela anterior |
| `menor_preco_anterior` | Referência anterior disponível, ainda que insuficiente para concluir queda |
| `motivo_insuficiencia` | Código exato de insuficiência; NULL quando os critérios foram atendidos |

Códigos: `sem_observacoes_persistidas`,
`menos_de_duas_observacoes_anteriores`, `dias_anteriores_insuficientes`,
`intervalo_anterior_menor_24h` e `excesso_observacoes_na_janela`.
O limite conservador de 1.000 observações anteriores continua válido, sem
carregar um corpo de histórico ilimitado em memória.

`comparacao.menor_preco_observado` conserva o contrato anterior: mínimo dos
preços anteriores **somente quando há suficiência**. Ele difere do mínimo bruto
em `diagnostico`. `motivo=historico_observado_insuficiente` distingue ausência
de base comparável de `sem_queda_observada`. O booleano legado
`queda_observada=false` sozinho não demonstra que o preço não caiu.

`snapshot_revisao` informa o preço/data/contexto/estado originais e
`revisao_desatualizada` indica diferença para a captura usada. Esta consulta não
escreve na ficha nem renova sua aprovação. Um novo preço não herda autorização
para publicar. A diversificação por produto prioriza queda, suficiência e
frescor, sem ocultar uma referência suficiente atrás de outra insuficiente.
Gift cards nominais continuam despriorizados. Reputação e estoque não são
revalidados por esse comando e nenhuma publicação é autorizada.

Captura recente, mínimos e agregados são lidos dentro da mesma transação SQLite
de leitura (`BEGIN DEFERRED`). O diagnóstico isolado também usa snapshot. Se o
chamador já tem transação, a leitura participa dela sem confirmar ou descartar
seu trabalho. Em WAL um escritor pode confirmar novos dados enquanto a consulta
continua vendo o snapshot inicial; em DELETE seu commit pode precisar aguardar
o fim da leitura. Não há repetição HTTP para resolver essa disputa local.
A revisão usa seu próprio banco: não se promete snapshot distribuído entre os
dois arquivos. A consulta não altera a ficha ou sua aprovação humana.
Afiliados em lote e a publicação assistida continuam etapas separadas, com
conferência recente, link, mensagem, canal e aprovação individual. Tentativas
incertas/consumidas de publicação não são desbloqueadas pelo radar.

## Revisitas persistentes

Cada captura válida passa a acompanhar a identidade exata em `acompanhamentos`.
Replay da mesma captura não adia continuamente sua revisita. A área da primeira
descoberta é preservada mesmo quando o produto reaparece em outra categoria.
Na atualização de bases v1 a área não era conhecida: essas identidades ficam
sem área e podem ocupar um ciclo de qualquer categoria, sem inventar categoria.

Antes de cada ciclo, a agenda procura uma identidade com revisita vencida da
área atual (ou legada sem área). Dentro da lista limitada de 32 vencidas mais
antigas, prioriza falta de cobertura histórica. Se houver alvo, faz **uma
revisita em lugar da descoberta**; caso contrário, executa a descoberta normal.
O cursor das oito categorias avança nos dois casos. Tentativa e próximo horário
são persistidos antes do worker; reiniciar não provoca repetição imediata.

O intervalo mínimo por identidade é seis horas, aproveitando a janela já usada
para produtos recentes. Com intervalo global de 900 segundos, cada categoria
tem um ciclo ideal a cada duas horas. Mais identidades acompanhadas e pausas
aumentam a espera; não há promessa de revisar todo anúncio a cada seis horas.
Com muitas identidades vencidas, ciclos de descoberta cedem espaço às revisitas.

O coletor protegido reutiliza `buscar_detalhes_produto` e `buscar_ofertas`:

1. GET `/products/{product_id}`.
2. GET `/products/{product_id}/items`.
3. Consulta pública do vendedor já existente, quando habilitada e disponível.

Não chama `/items/{id}` ou `/items/bulk`, não busca endpoint alternativo após
negativa e não usa scraping. O filtro do anúncio/vendedor/variação ocorre antes
de selecionar as três ofertas processadas. Se a identidade não estiver na lista
recebida, registra `busca.conclusao=anuncio_acompanhado_ausente`, sem substituí-la
por outro vendedor ou variação. A ausência não comprova estoque zero.

Cada ciclo continua sob **12 GETs, 60 segundos, até três produtos e três ofertas**,
com streaming, limites de resposta, cache de vendedores, sem retry/redirect.
Na revisita consulta somente um produto e processa a identidade escolhida. Não
faz descoberta adicional para preencher a quota. 401/403/429 bloqueiam a agenda;
não há retry automático após reinício. O callback injetado de `criar_coletor`
agora aceita `revisita=None`, contendo somente os IDs públicos quando presente.

A API pode omitir o anúncio da resposta de catálogo ou recusar acesso. Nesse
caso não há captura fictícia. A revisita melhora a cobertura quando os dados
autorizados existem, mas não comprova estoque, variação ou desconto comercial.
Agendamento permanece desabilitado por padrão e nenhuma execução real foi
realizada nesta implementação.

## VPS Linux e renovação futura

O armazenamento permanente já pode durar entre execuções e usa apenas Python e
SQLite. O novo código evita Edge/CDP. Os comandos equivalentes no Linux usam
`./.venv/bin/python`; o ramo `flock` e execução contínua ainda precisam homologação
na VPS. Use disco local com locks funcionais, usuário dedicado, pasta privada,
relógio sincronizado e uma instância. Não colocar esta base em compartilhamento
de rede nem copiar bases abertas para ativar múltiplos publicadores.

O núcleo `executar_se_devido` aceita coletor injetado. `criar_coletor` aceita
`provedor_token(permitir_renovacao=False)`. O modo manual com prompt mascarado
continua disponível, sem leitura de configuração OAuth.

O provedor privado `tokens_radar.ProvedorTokenRadar` usa diretamente o lock,
journal, validação de rotação e persistência atômica de `credenciais_oauth.py`.
A CLI exige `--oauth-config` absoluto e explícito, sem procurar `.env`. Renovação
preventiva depende de `--autorizar-renovacao-oauth`; execução sem terminal exige
também `--autorizar-radar-sem-publicacao`. Todos permanecem desabilitados por
padrão. Nenhum token é exportado ao ambiente pelo provedor ou passado em argv.
O worker continua recebendo apenas o Access Token por pipe anônimo, em ambiente
filtrado. Procedimento e limites em [radar_oauth_privado.md](radar_oauth_privado.md).

Os novos bloqueios conhecidos são persistidos como `http_401`, `http_403` ou
`http_429`, sem alteração do esquema v3. `status.http_status` reflete somente
esses códigos. O código anterior agrupava negativas em `acesso_negado`, sem
guardar o status exato. Registros legados assim permanecem válidos e bloqueados,
com `http_status=null`; não é possível inferir o código da negativa anterior.
Se falhar a gravação explicativa da negativa, a intenção EM_COLETA já confirmada
continua impedindo outra chamada; o código exato pode não estar persistido.
Renovação não serve para resolver esse estado nem recuperar permissões negadas.

A integração foi testada somente com credenciais fictícias e HTTP simulado;
**não foi ativada nem homologada com dados reais**. Não há instalação de serviço
systemd e nenhum segredo é salvo na configuração pública do radar.

Não foi instalado cron, systemd ou tarefa Windows. Primeiro homologar uma execução,
depois reinício, rede, limites, IDs e permissão; só então autorizar agendamento e,
separadamente, o provedor privado para funcionamento sem intervenção.

## Validação offline desta entrega

Nesta rodada, **20 testes novos de intenção e snapshot** passaram. Antes da
correção, os testes reproduziram a perda de bloqueio e a mistura de preço/data
em DELETE/WAL. Os testes atuais comprovam 401/403/429 com falha no UPDATE do
bloqueio, fechamento/reabertura sem nova chamada, intenção confirmada antes do
callback, falhas de commit, reconciliação vinculada e registrada, precedência
da intenção sobre o pacote pendente e snapshots concorrentes coerentes. As
regressões direcionadas anteriores também passaram. A suíte completa do código
final passou com **1.128 testes**, sem falhas ou testes ignorados, em 388,508
segundos: os 1.108 anteriores e os 20 novos. `git diff --check` e as checagens
separadas dos arquivos novos passaram. Alterações locais, sem commit ou push.

Na implementação anterior de correções do histórico, foram aprovados **1.108 testes na
suíte completa**, sem falhas ou testes ignorados, incluindo os 23 testes da
auditoria e **30 novos** de histórico contínuo. Os três defeitos foram
reproduzidos antes da correção e convertidos em regressões. Foram exercitados
rollback e resultado de commit perdido em DELETE/WAL, replay de importação,
reinício, preservação de decisões, última captura, diagnóstico, revisita e
orçamento do transporte. `git diff --check` passou; nenhum banco real ou
credencial foi acessado e não houve chamada externa.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_historico_continuo.py -b
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_auditoria_historico_precos.py -b
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_radar_intencao_snapshot.py -b
.\.venv\Scripts\python.exe -X utf8 -X faulthandler -B -m unittest discover -s tests -p 'test_*.py' -b
git diff --check
```

Resultado histórico da primeira entrega: **308 testes distintos aprovados**,
sem executar a suíte completa: 25 do radar
autônomo, 89 de coleta/evidências, 16 de modalidades, 23 de persistência de
observações, 35 de histórico, 12 de busca, 11 de afiliados em lote, 33 de publicação
assistida, 34 de revisão persistente e 30 de ciclo completo simulado. São 27
testes novos nesta etapa (25 de agenda/histórico permanente e dois de diversificação
no transporte). Os testes usam somente diretórios temporários, preços fictícios,
relógios controlados e coletores falsos sob as barreiras de segurança existentes.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_radar_autonomo.py -b
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_modalidades_radar.py -b
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_persistencia_observacoes.py -b
git diff --check
```

Nenhum arquivo de credenciais, `.env`, banco operacional, journal ou sessão foi
consultado; nenhuma coleta/publicação real, renovação OAuth, commit ou push.
As alterações anteriores foram preservadas. Não há adoção de bancos temporários
ou alheios; a atualização aditiva v1/v2 → v3 é restrita à base dedicada reconhecida,
conforme descrito acima. Não há exclusão de capturas, mudança de retenção ou desbloqueio de
publicações anteriores. Fila de revisão cheia ou importação inválida bloqueia
novas coletas até recuperação local; não apaga candidatos para abrir espaço.
