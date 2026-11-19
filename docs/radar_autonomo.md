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

São persistidos o mapa público de categorias, o cursor, a próxima execução,
falhas, bloqueios, capturas e uma importação local pendente. O resultado remoto
é reduzido aos campos públicos de oferta; não armazena token, headers, corpo
HTTP, URL OAuth ou exceções livres. A conexão do armazenamento é própria e fecha
ao sair do contexto. Escritas críticas usam transação SQLite; exclusão de ciclos
usa lock do SO (`msvcrt` no Windows, `flock` no Linux), liberado ao encerrar processo.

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
o ID a cada execução. O mapa não pode mudar silenciosamente depois da criação.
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

## Recuperação e negativas de acesso

- Timeout/falha de conexão conhecida ou HTTP 5xx sem resultados válidos adiam o
  próximo ciclo: espera progressiva, limitada a seis horas. Não repetem o GET
  no mesmo ciclo. A rotação avança; não recomeça imediatamente a mesma categoria.
- Capturas válidas anteriores a uma falha posterior são preservadas como
  observadas e podem ir para revisão; o próximo ciclo ainda aguarda a espera.
- HTTP 4xx, inclusive 401/403/429, persistem `acesso_negado` e bloqueiam novas
  chamadas, inclusive após reiniciar. Nem aguardar o intervalo desbloqueia.
- Falhas de token/provedor bloqueiam `oauth_nao_confirmado`. Resultado ou término
  de worker não confirmados também bloqueiam. Não se presume que a chamada falhou.
- Se o processo morrer em `EM_COLETA`, sem resultado durável, a próxima execução
  registra `interrupcao_incerta` e não acessa a API. É necessária conferência humana:
  não se sabe se uma negativa de acesso foi recebida antes da interrupção.
- Após salvar capturas e pacote pendente, a revisão é importada separadamente.
  Uma interrupção nessa janela é recuperada localmente, sem HTTP novo. Replay
  da captura é idempotente e a revisão mantém um candidato por identidade.
- SQLite e a revisão são bancos separados: não há transação distribuída. Uma
  confirmação local perdida não prova que a importação não aconteceu. Não apagar
  bancos para resolver uma incerteza. Capturas e decisões anteriores são preservadas.

`status` não renova token ou resolve journal. Após reconciliação e nova homologação,
o usuário poderá usar `desbloquear --diretorio .\radar_autonomo`, confirmando
`REVALIDAR_RADAR`. Isso limpa somente o bloqueio local da agenda; não toca em
journals, tokens ou reservas de publicação. Não deve ser usado para contornar 403.

## Comparação e oportunidades

O comparador lê somente o mesmo anúncio, produto, vendedor, variação declarada e
BRL, em 30 dias anteriores à captura atual. Exige pelo menos dois dias distintos
separados por 24 horas e preço atual abaixo do menor anterior. Mesmo assim, o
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
janela podem ser observados novamente para acompanhar preços. Se todos os
candidatos estiverem recentes, o ciclo pode ficar vazio sem aumentar os limites.

Ranking consultivo local:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\radar_autonomo.py oportunidades --diretorio .\radar_autonomo --diretorio-revisao .\revisao_manual
```

Ele informa queda apenas observada, vantagem não demonstrada e gift card nominal,
diversificando por produto. Não revalida reputação/estoque e não autoriza publicar.
Afiliados em lote e a publicação assistida continuam etapas separadas, com
conferência recente, link, mensagem, canal e aprovação individual. Tentativas
incertas/consumidas de publicação não são desbloqueadas pelo radar.

## VPS Linux e renovação futura

O armazenamento permanente já pode durar entre execuções e usa apenas Python e
SQLite. O novo código evita Edge/CDP. Os comandos equivalentes no Linux usam
`./.venv/bin/python`; o ramo `flock` e execução contínua ainda precisam homologação
na VPS. Use disco local com locks funcionais, usuário dedicado, pasta privada,
relógio sincronizado e uma instância. Não colocar esta base em compartilhamento
de rede nem copiar bases abertas para ativar múltiplos publicadores.

O núcleo `executar_se_devido` aceita coletor injetado. `criar_coletor` aceita
`provedor_token(permitir_renovacao=False)`. Esse contrato permite futura execução
sem prompt, com provedor privado explicitamente homologado. O valor padrão não
autoriza renovar. A CLI atual usa token temporário, não é um serviço systemd
pronto para iniciar sem terminal e não renova sozinha.

A implementação OAuth existente em `credenciais_oauth.py` já tem lock, validação
de expiração, journal de tentativas e persistência atômica. Uma integração futura
deverá usar esses mecanismos, caminho privado explícito e autorização própria;
não chamar o wrapper que procura `.env` implicitamente. Deve retornar o Access
Token somente após confirmação de validade/persistência. Journal pendente/incerto,
refresh recusado ou resultado remoto incerto devem bloquear o provedor, nunca
gerar repetição automática. Essa ligação **não foi ativada nem testada com dados
reais**. Nenhum segredo será salvo na configuração pública do radar.

Não foi instalado cron, systemd ou tarefa Windows. Primeiro homologar uma execução,
depois reinício, rede, limites, IDs e permissão; só então autorizar agendamento e,
separadamente, o provedor privado para funcionamento sem intervenção.

## Validação offline desta entrega

**308 testes distintos aprovados**, sem executar a suíte completa: 25 do radar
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
As alterações anteriores foram preservadas. Não há migração automática de bancos
temporários/legados, exclusão de capturas, mudança de retenção ou desbloqueio de
publicações anteriores. Fila de revisão cheia ou importação inválida bloqueia
novas coletas até recuperação local; não apaga candidatos para abrir espaço.
