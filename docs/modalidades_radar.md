# Modalidades do radar — execução limitada, sem envio

Atualização: o [guia do radar autônomo](radar_autonomo.md) descreve o novo
armazenamento permanente dedicado e o agendamento opt-in. O adaptador experimental
temporário desta etapa anterior continua restrito e não deve receber a base nova.

## Contratos oficiais consultados

- [Buscador de produtos](https://developers.mercadolivre.com.br/pt_br/publicacao-de-produtos/buscador-de-produtos):
  documenta `GET /products/search`, `site_id`, `status`, `q`, `limit` e resposta
  `results` com identificadores e nomes. O contexto da documentação é catálogo
  para vendedores; a existência do recurso não comprova acesso pela conta de afiliado.
- [Tendências](https://developers.mercadolivre.com.br/pt_br/publicacao-de-produtos/tendencias):
  documenta `/trends/MLB/{category_id}` e palavras-chave por categoria.
- [Mais vendidos](https://developers.mercadolivre.com.br/pt_br/escolha-tipo-de-servico/mais-vendidos-no-mercado-livre):
  documenta `/highlights/MLB/category/{category_id}`. Popularidade não é desconto.
- [Categorias](https://developers.mercadolivre.com.br/pt_br/identificadores-de-produtos/categorias-e-publicacoes):
  referência para obter IDs oficiais; não foram inventados IDs para as áreas.

Algumas páginas retornaram 403 ao navegador de documentação; foram usados os
trechos públicos indexados do próprio domínio oficial. Nenhuma API foi chamada.

## Busca específica

O perfil `especifica` consulta uma página de até 10 sugestões solicitadas em
`/products/search?site_id=MLB&status=active&q=...&limit=10`. Não presume que o
servidor respeite a quantidade: o corpo continua limitado por streaming e o
orçamento de detalhes continua sendo de até três. Não pagina automaticamente.

Os resultados são filtrados e ordenados pelos validadores existentes de marca,
modelo e tokens completos. O detalhe de cada produto selecionado é revalidado
antes das ofertas. Um resultado do buscador não comprova anúncio, estoque,
vendedor, variação ou desconto. Busca vazia é diferente de resposta malformada.
Qualquer 401/403/429 ou erro encerra o perfil, sem recorrer ao ranking.

### Futura homologação supervisionada — exige autorização separada

Não executar automaticamente os comandos desta seção. Eles podem fazer GETs
reais quando o usuário os executar. O token é solicitado por `getpass` no terminal
interativo e enviado ao worker somente pelo pipe anônimo existente. Nunca usar
`.env`, argumentos ou variáveis de ambiente para fornecer o token.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\homologar_coleta.py --homologacao --modalidade especifica --termo "mouse Logitech G203" --max-produtos 1 --max-ofertas 3
```

Quando houver correspondência imediata, o fluxo previsto é busca, detalhe e
ofertas: três GETs. Pode haver mais detalhes incompatíveis, dentro do orçamento.
Não repetir automaticamente um erro nem concluir que HTTP 200 comprova uma promoção.
Verificar o diagnóstico `busca`, IDs e os campos comerciais ainda não verificados.

## Radar automático por categoria

O perfil `automatico` recebe um ID público explícito e validado de categoria.
Consulta a categoria, suas tendências e seu ranking, um detalhe selecionado e
as ofertas. Não segue URLs recebidas em tendências. Uma tendência serve apenas
à ordenação: candidatos da categoria não precisam conter seu nome genérico no
título, e produtos populares não são apresentados como promoções comprovadas.

Use `--evidencias-publicas` para obter vendedores e aproveitar a ordenação
existente por reputação realmente recebida. Reputação desconhecida permanece
desconhecida, não equivalente a confiável. As regras comerciais, inclusive
`5_green`, aprovação humana e publicação assistida, não mudam.

Após nova autorização, substitua o placeholder por um ID oficial real:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\homologar_coleta.py --homologacao --modalidade automatico --categoria MLB_ID_OFICIAL --termo "informatica" --max-produtos 1 --max-ofertas 3 --evidencias-publicas
```

`--sem-tendencias` seleciona apenas ranking **antes da coleta**, quando a conta
não tem permissão para tendências. Nunca é usado como fallback após um 403.
Para importar o lote na revisão existente, acrescentar `--diretorio-revisao
.\revisao_manual`: isso acontece só no supervisor, depois que o worker termina.
Continuam disponíveis os comandos existentes de afiliados em lote e assistida;
coletar/importar não gera links, não aprova e não publica.

Ambos os modos preservam 12 GETs/60 segundos por execução, três detalhes de
produtos e três ofertas no máximo, sem retries/redirects/proxies de ambiente,
sem SQLite dentro da coleta e com encerramento supervisionado do worker.
O modo padrão `ranking` antigo continua compatível e disponível.

## Ciclos e início do acompanhamento persistente

`modalidades_radar.executar_ciclo` executa **uma categoria por chamada**, usando
um coletor injetado que deverá encaminhar ao supervisor existente. Não contém
loop infinito, cron, fonte de credenciais ou publicação. As áreas reconhecidas
são `informatica`, `eletronicos`, `celulares`, `eletrodomesticos`, `ferramentas`,
`casa`, `beleza` e `games`. O chamador fornece um mapa dessas áreas para IDs
oficiais; subconjuntos são aceitos, IDs duplicados não.

O histórico SQLite experimental existente passou a manter também um cursor
rotativo. Reservar o próximo ciclo é transacional; o cursor sobrevive a fechar
e reabrir. Uma falha não inicia retry: a chamada posterior passa à próxima área.
Repetições de uma mesma oferta são deduplicadas na revisão; capturas idênticas
usam o identificador de observação existente, sem criar outro sistema de histórico.

Depois que a coleta fecha, `historico.registrar` grava somente `OBSERVADO`, sem
receber provas externas ou promovê-las. Dois dias de preços observados **não**
comprovam desconto comercial. Históricos verificados continuam separados e
sujeitos às regras antigas. O cursor, os snapshots e a revisão não formam uma
transação única: se uma etapa local falhar, o resultado fica inconclusivo e deve
ser inspecionado; a repetição da mesma captura é idempotente. Não há envio remoto.

### Limite deliberado desta entrega

O adaptador `abrir_historico_isolado` continua **restrito a diretórios temporários**.
Essa barreira não foi removida. Foram demonstrados ciclos persistentes em testes,
não ativado um banco de histórico operacional. Para funcionamento contínuo real,
faltam homologar permissões dos endpoints, configurar IDs oficiais por área,
promover o histórico a armazenamento dedicado validado, prover credenciais de
forma autorizada e definir agendamento/monitoramento. Não instalar nem iniciar
um serviço com o adaptador experimental.

O código novo de modalidades/ciclos não depende de Edge/CDP. O supervisor usa
`sys.executable` e flags condicionais de Windows, preparando a mesma entrada para
Linux. Na futura VPS, o comando equivalente usa `./.venv/bin/python`; a implantação
e a homologação em Linux não foram feitas nesta etapa. Execute uma só instância
do agendador, com intervalo explícito e sem reiniciar automaticamente chamadas
incertas ou negadas. As configurações do Telegram e da publicação permanecem fora
do radar e não são usadas por esses ciclos.

## Validação desta entrega

**203 testes direcionados/regressões aprovados:** 14 novos de modalidades e
ciclos, 89 de coleta/evidências, 23 de persistência de observações, 12 de busca,
24 de apresentação/seleção, 11 de afiliados em lote e 30 do ciclo completo
sintético. A suíte geral não foi repetida, conforme solicitado.

Foram preservadas as alterações locais anteriores. O arquivo local de lote
não foi aberto. Nenhum token, `.env`, sessão, journal ou banco operacional foi
acessado; nenhum GET/POST de API, publicação, commit ou push foi executado.

Para repetir os testes novos:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_modalidades_radar.py -b
git diff --check
```
