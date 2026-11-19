# Links oficiais: preparação e importação em lote

## Decisão e fontes oficiais consultadas

A documentação pública consultada descreve o Gerador de Links no computador,
a Barra de Afiliados e a Central de Afiliados e Criadores. O usuário fornece
as URLs à ferramenta e copia os resultados. Não foi localizado um contrato
público de API autorizado para geração automatizada nesta conta. Isso não prova
que inexistam integrações privadas oferecidas pelo Mercado Livre a parceiros.

- [Como gerar links](https://www.mercadolivre.com.br/l/afiliados-gere-seus-links)
- [Central de Afiliados](https://www.mercadolivre.com.br/l/visite-o-portal-de-afiliados)
- [Primeiros passos](https://www.mercadolivre.com.br/l/afiliados-primeiros-passos)
- [Páginas não permitidas](https://www.mercadolivre.com.br/l/afiliados-paginas-nao-permitidas)

Algumas páginas retornaram 403 ao navegador de documentação; a pesquisa pública
oficial permitiu consultar o conteúdo indexado. Nenhuma API foi chamada e nenhuma
sessão autenticada foi aberta. Não foram utilizados tutoriais ou ferramentas
de terceiros como prova de autorização.

O gerador legado em `app/afiliado.py` depende de Edge/CDP, importa configuração
operacional e contém chamadas internas do site. Sua existência não demonstra
autorização para automatizar essas chamadas. Este fluxo **não o importa, executa
ou reutiliza sessões**. Esse gerador não deve ser habilitado na VPS com base
nesta entrega. Para automatizar a geração remota, falta uma autorização e um
contrato técnico oficial do Mercado Livre aplicável à conta.

## O que foi reaproveitado

`FilaRevisaoPersistente`, seu SQLite dedicado e suas transações, os candidatos
normalizados do coletor, o contexto de revisão e `anexar_link_declarado`.
A classificação de URLs e a homologação manual continuam nos validadores
existentes. Não foi criado outro cadastro de links ou fila de aprovação.

O novo comando `app/afiliados_lote.py` apenas prepara e importa JSON público.
Não usa rede, `.env`, tokens, banco operacional, navegador, afiliado legado,
IA ou publicadores. Aprovar/publicar não são comandos disponíveis aqui.

## Procedimento no Windows

Use o mesmo diretório dedicado da revisão já existente. Não forneça caminhos
de bancos operacionais. Os comandos abaixo são para execução futura pelo usuário;
nesta implementação foram usados somente candidatos e bases temporárias.

1. Prepare o lote, com até 100 candidatos sem link. Rejeitados ou candidatos
   sem produto/anúncio/vendedor não entram. Links já cadastrados são preservados.

```powershell
$lotePublico = & .\.venv\Scripts\python.exe -X utf8 -B app\afiliados_lote.py preparar --diretorio-revisao .\revisao_manual
if ($LASTEXITCODE -eq 0) { $lotePublico | Set-Content -Encoding utf8 .\lote-afiliados.json }
```

2. Abra o JSON em um editor. Para cada linha, use a URL de `oferta.url` na
   ferramenta oficial, privadamente, na sua sessão normal. Confira o anúncio,
   vendedor e opção: a URL gerada pelo bot representa a identidade solicitada,
   mas não prova qual oferta a página realmente selecionou. A capacidade de
   colar vários links depende da ferramenta disponível na sua conta; o bot
   não presume limites nem formato de exportação do Mercado Livre.
3. Preencha somente `link_curto` com o link `https://meli.la/...` recebido,
   `destino_observado` com a URL pública final após navegar manualmente e
   `geracao_oficial_declarada` com `true`, exclusivamente se você realmente
   gerou o link na ferramenta oficial. Não altere `id`, `contexto` ou `oferta`.
   Nunca inclua cookies, tokens, senhas, respostas privadas ou URLs OAuth.
   Se gerou apenas parte dos links, remova do lote as linhas ainda não preenchidas.
4. Importe os resultados. Nenhum nome de arquivo de entrada é aceito pelo
   programa: o JSON público vem pela entrada padrão, com limite de 1 MiB.

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Get-Content -Raw -Encoding utf8 .\lote-afiliados.json | .\.venv\Scripts\python.exe -X utf8 -B app\afiliados_lote.py importar --diretorio-revisao .\revisao_manual
```

O resultado informa apenas a quantidade importada e que publicação e comissão
comprovada continuam falsas. Não imprime novamente URLs de destino. O modelo
exportado contém somente os campos públicos já normalizados da revisão; URLs
longas de destino importadas não são persistidas pelo cadastro de links.

5. Reabra o terminal de revisão/assistido existente e use `ver ID` para conferir
   o link anexado. A aprovação individual, a conferência comercial humana recente
   e a prévia exata continuam nas etapas existentes. Este importador não decide
   nem publica ofertas e não habilita nenhum modo de envio.

## Integridade, repetição e limites da evidência

- O lote inteiro usa um `BEGIN IMMEDIATE` e um commit no repositório existente.
  Uma linha inválida, contexto antigo ou erro de gravação impede o lote inteiro.
- Produto, anúncio, vendedor, variação, preço e demais dados do snapshot precisam
  continuar iguais. Rejeição ou decisão posterior também altera o contexto.
- Mesmo link curto para identidades diferentes é bloqueado, incluindo links já
  cadastrados na mesma base. IDs repetidos no lote são recusados. Uma alteração
  de link invalida a aprovação anterior e preserva o registro de decisões.
- Reimportar o mesmo snapshot depois do sucesso é recusado como desatualizado,
  sem criar duplicatas. Prepare um novo lote: os candidatos com link já anexado
  não serão solicitados outra vez. Se o resultado local for desconhecido, reabra
  a revisão antes de gerar novos links.
  Se a coleta mudou o contexto antes da importação, prepare um snapshot atual
  e confira se o link já gerado ainda corresponde à identidade e ao destino;
  ele pode ser preenchido novamente pelo usuário, sem gerar outro link apenas
  para resolver um erro de contexto.
- Uma URL de outro anúncio/produto é recusada. Um destino apenas de produto,
  sem Item ID, pode ser anexado **como declaração pendente**, sem comprovar o
  anúncio. Página social isolada não permite associação exclusiva e é recusada.
- Não há resolução automática de redirecionamentos. Identificadores em campos
  declarados, etiqueta, domínio e declaração de ferramenta oficial não são
  provas independentes de atribuição, comissão ou elegibilidade comercial.
- Não há aprovação em massa. Toda associação continua `DECLARACAO_HUMANA`,
  `comissao_comprovada=false`, `anuncio_especifico_comprovado=false` e
  `publicacao_autorizada=false`. As travas dos dois modos de publicação continuam
  inalteradas; trocar links não desbloqueia tentativas consumidas/incertas.

## Preparação para Linux

O adaptador novo usa Python/SQLite e entrada/saída JSON, sem Edge/CDP ou SDKs
adicionais. Pode separar a preparação/importação no servidor da geração manual
no computador do usuário. Não foi implantado nem homologado em Linux nesta etapa.
Mantenha uma base de revisão como autoridade, preserve backups privados e não
crie cópias concorrentes para publicar no mesmo canal.

```sh
./.venv/bin/python -B app/afiliados_lote.py preparar --diretorio-revisao ./revisao_manual > lote-afiliados.json
./.venv/bin/python -B app/afiliados_lote.py importar --diretorio-revisao ./revisao_manual < lote-afiliados.json
```

## Testes offline

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_afiliados_lote.py -b
.\.venv\Scripts\python.exe -X utf8 -X faulthandler -B -m unittest discover -s tests -p 'test_*.py' -b
git diff --check
```

As regressões usam a barreira existente antes dos imports, dados fictícios,
SQLite temporário e nenhum serviço externo. Incluem reabertura, rollback
DELETE/WAL, associações divergentes, reaproveitamento indevido de links,
replay, perda de validade da aprovação e importação via entrada padrão.

Validação desta entrega: **1.002 testes offline aprovados** (991 anteriores +
11 novos), em 605,217 segundos. Os 11 testes direcionados também passaram.
`git diff --check` e a verificação dos arquivos novos não indicaram erros de
whitespace. Nenhuma credencial, sessão ou base operacional foi acessada;
nenhum link real foi gerado e nenhuma publicação, commit ou push foi realizado.
