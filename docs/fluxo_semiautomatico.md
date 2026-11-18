# Fluxo semiautomático do Telegram

O usuário relatou homologação prática de coleta, revisão, decisões, link declarado
e exportação com produtos reais. As alterações desta rodada foram ensaiadas
somente offline. **Publicação comercial automatizada continua bloqueada**:
`validacao_comercial.obter_evidencias_confiaveis()` não tem fornecedor operacional.
Revisar/aprovar uma ficha não substitui esse fornecedor nem cria prova de afiliado.
Nenhum teste injeta evidências na operação; os fornecedores fictícios existem
exclusivamente nas fixtures temporárias de `tests/`.

Existe agora uma política separada de [publicação assistida](publicacao_assistida.md),
baseada em declarações humanas recentes e opt-in específico. Ela não instala
fornecedor comercial nem altera as exigências deste modo automatizado.

## Usar a revisão, sem serviços externos

No PowerShell, a partir da raiz do projeto:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\revisao_manual.py --diretorio-revisao .\revisao_manual
```

O modo padrão não lê configuração operacional nem importa publicador, IA ou
gerador autenticado. A base dedicada preserva fichas, links, decisões e prévias.
Os campos públicos continuam visíveis ao digitar. Não informe segredos.

Na sessão, para um candidato já importado:

```text
listar pendentes
buscar fone Bluetooth
ver 1
bloqueios 1
link 1
APROVAR MANUALMENTE 1
previa 1 -1000000000000
exportar 1
sair
```

O número de canal acima é **fictício**: substitua pelo ID numérico previamente
conferido, somente quando preparar uma prévia para seu destino. `link` exige a
declaração de geração oficial; a aprovação da ficha pede as conferências e a
confirmação individual. O link declarado não comprova anúncio ou comissão.

`previa` guarda o texto exato e o destino. A mensagem contém título curto,
preço observado em linha própria, características extraídas literalmente do nome,
link declarado, identificação publicitária e aviso de alteração de preço e
disponibilidade. Não mostra IDs de anúncio/vendedor nem horário UTC ao consumidor;
esses dados continuam na ficha interna. Não calcula desconto, não inventa
benefícios e não chama IA. Nomes com alegações promocionais não comprovadas ou
URLs exigem correção da origem antes da composição. Links com query/fragmento
não são reproduzidos; use o link curto público gerado pela ferramenta oficial.
`exportar` mostra um rascunho copiável e o código
`EXPORTACAO_MANUAL_NAO_AUTORIZA_BOT`; não aprova a ficha, não altera reservas e
não cria permissão de envio. Pode exportar candidato pendente: o texto continua
um rascunho observado, não uma promoção comercialmente comprovada. A avaliação
do conteúdo e das regras do programa/canal continua necessária para uso manual.

Uma nova aprovação da ficha modifica sua versão. Faça `previa` **depois** da
decisão. Mudança da oferta, link, versão, mensagem ou destino invalida a prévia;
ela também vence após 15 minutos. Ao reabrir, `publicar` recupera a prévia guardada,
sem gerar silenciosamente uma mensagem diferente. Uma prévia bloqueada exige
nova preparação explícita, sem retry automático.

Prévias antigas com o formato anterior ficam inválidas, sem alterar os registros
já guardados nem a mensagem aprovada silenciosamente. Prepare uma nova prévia e
confirme o texto exato antes de qualquer solicitação operacional.

## Seleção e diagnóstico do MVP

`buscar TERMO` ordena as fichas existentes por relevância ao termo sem modificar
decisões, preços, links ou evidências. Palavras/modelos são comparados por tokens
completos; números têm peso maior, e variantes como Ti/Pro não solicitadas reduzem
a prioridade. É uma heurística de revisão, não comprovação da identidade comercial.

O resultado do coletor inclui `ordem_revisao`, uma permutação dos índices de
`ofertas`; a lista original permanece na mesma ordem por compatibilidade. O
importador valida a permutação e a usa na fila. Usa somente o
lote já capturado, dentro dos limites atuais, sem examinar mais anúncios ou fazer
GETs extras. Nos empates de relevância, prioriza queda comprovada contra o menor
histórico comparável, vendedor que atende à política existente e loja oficial
informada pelo catálogo. A reputação vem do cache de `/users/{id}`, com identidade
exata e validade de 15 minutos. `4_light_green` continua fora da política `5_green`.

O indicador `loja_oficial_informada` não comprova reputação, estoque ou segurança
contra golpes. Preços brutos ou `original_price` de outro vendedor não se tornam
desconto. Sem histórico confiável, competitividade fica `null`, não `true`.
Não há histórico comercial consultado automaticamente dentro do worker.

`priorizar_candidatos` aceita provas por argumento interno de chamador confiável,
não pelas flags da oferta. Provas desconhecidas, vencidas ou com vendedor diferente
não recebem confiança. Metadados de priorização não entram na persistência da
ficha como provas: ao reabrir, `buscar` calcula relevância, sem declarar reputação
verificada com base em JSON anterior. A ordem inicial da importação acompanha a
permutação; IDs e decisões de candidatos já existentes continuam estáveis.
Relatórios anteriores sem `ordem_revisao` mantêm a ordem original. Permutação
incompleta, duplicada ou inválida é recusada antes de importar qualquer candidato.

`bloqueios ID` mostra os requisitos ausentes sem importar o publicador, ler
configuração ou consultar o banco operacional. Usa o validador comercial existente
e a fronteira de fonte independente. A deduplicação operacional, a prova de
afiliado, a revalidação e a confirmação final permanecem exigências separadas;
esse diagnóstico parcial nunca informa que o envio está autorizado. Erros da
fonte são sanitizados e bloqueiam, sem imprimir exceções ou conteúdo bruto.

Prévia/exportação mostram a mensagem com quebras de linha reais no terminal,
entre marcadores de início/fim. Para divulgação manual, copie somente o conteúdo
entre os marcadores; o aviso de exportação não é autorização de envio pelo bot.

### Soluções concretas e dependências externas

| Bloqueio | Caminho mínimo preservando as regras |
| --- | --- |
| Fonte operacional retorna `None` | Conectar um adaptador interno somente após homologar uma fonte autorizada que forneça identidade, preço, vendedor, variação e escopo real do estoque. Não ligar a revisão/JSON como fornecedor. |
| Catálogo e usuários públicos não comprovam estoque/variação do anúncio | Obter orientação oficial e acesso permitido para esses dados; se exigirem autorização do proprietário, ela precisa existir. Um GET 200, `available_quantity` referencial ou autorização humana de compra não substituem esse requisito. Não há endpoint alternativo implementado para contornar 403. |
| Histórico real insuficiente | Reutilizar `preparar_pacote_comercial` e `construir_evidencia` de `persistencia_observacoes` quando existirem provas atuais legítimas. O armazenamento atual é isolado/temporário; sua ativação persistente dedicada ainda exige preparação e revisão, sem promover OBSERVADO a COMERCIAL_VERIFICADO. Depois, acumular dois dias separados por 24 h dentro de 30 dias. |
| Link manual sem prova operacional do anúncio | Homologar uma saída oficial que demonstre anúncio exato e atribuição disponível, reutilizando os validadores. O percurso social/produto e a etiqueta declarada não bastam. Comissão não é inventada. |
| Revalidação atual depende de `/items/{id}` | Homologar acesso autorizado ou uma nova fonte oficialmente confirmada que preserve o contrato existente, antes de trocar o adaptador. Sem isso, manter o veto. |

Nesta entrega não foi identificada no código uma fonte já habilitada que resolva
os dados privados/ausentes de anúncios de terceiros. Não foi acrescentado um
provedor fictício de produção. Catálogo/reputação melhoram a descoberta e revisão;
o envio automático continua bloqueado pelas pendências acima. Alterar a política
para permitir publicação baseada só na declaração humana seria outra decisão
explícita, não uma solução técnica aplicada silenciosamente aqui.

## Importação direta do coletor existente

Não é um novo radar. O supervisor existente recebeu uma opção de destino de
revisão. **O comando abaixo usa a API real e requer autorização separada; não
foi executado nesta entrega.** Não é necessário usá-lo para experimentar a revisão.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\homologar_coleta.py --homologacao --termo "fone de ouvido" --max-produtos 1 --max-ofertas 3 --evidencias-publicas --diretorio-revisao .\revisao_manual
```

O token continua exclusivamente no prompt mascarado. Limites permanecem 12 GETs,
60 segundos e três ofertas, sem consultas adicionais para persistir a revisão.
Somente após o worker encerrar, o supervisor importa a projeção pública do
resultado na fila dedicada. O worker não recebe a opção nem acesso SQLite.
Resultados parciais com ofertas também podem virar candidatos observados; isso
não cancela o diagnóstico/parada HTTP nem completa informações ausentes.
`persistencia=false` continua significando ausência de persistência operacional;
`persistencia_revisao=true` e `candidatos_revisao` indicam a importação separada.
Se a importação não for confirmada, o código sanitizado é exibido sem repetir a
coleta. O importador de JSON público anterior continua disponível.

## Solicitação individual de publicação: preparada, ainda bloqueada

O modo padrão não habilita o gateway. Depois de resolver os bloqueadores abaixo,
revisar a configuração e receber autorização para operação real, o comando será:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B app\revisao_manual.py --diretorio-revisao .\revisao_manual --telegram-operacional
```

Na sessão, após revisar a ficha e guardar a prévia:

```text
publicar 1 -1000000000000
```

Esse opt-in **não libera publicações nem fornece evidências**. A ausência do
fornecedor comercial bloqueia antes de importar módulos que carregam configuração
ou acessam a fila operacional. Não use o modo operacional para o ensaio offline.
Se futuramente existir fonte confiável, o gateway utilizará a configuração e a
base operacionais já existentes; não está isolado delas como o modo padrão.

Com todas as provas presentes, o gateway associa o candidato à fila operacional
existente (item/dia), sem criar um segundo publicador. Uma admissão nova usa o
validador comercial da fila e deixa pontuações desconhecidas sem invenção.
A prova de afiliado precisa já existir pelo mecanismo operacional reconhecido
e corresponder ao **mesmo link**, produto e anúncio. O link declarado nunca é
copiado para os campos de prova nem marcado como verificado.

O DML de mensagem é compartilhado com `gerar_promocao.py`, sem importar IA na
revisão. Ele verifica o snapshot e o contexto comercial em transação, e recusa
reescrever mensagens reservadas, em envio, incertas ou confirmadas.

O publicador Telegram existente exibe a mensagem final e exige `PUBLICAR`,
vinculando mensagem, oferta, canal e destino na reserva. A aprovação da ficha
é anterior e distinta dessa confirmação decisiva. Depois de `PUBLICAR`, o envio
é automático **se** todas as validações passarem; não é necessário copiar a
mensagem para o Telegram. A revalidação operacional existente continua obrigatória.
Callbacks apenas acrescentam vetos: rechecagem da revisão antes da reserva,
depois da confirmação/revalidação e imediatamente antes do transporte.

## Registro e consumo único

Antes de delegar ao gateway, uma transação `BEGIN IMMEDIATE` grava `SOLICITADA`
na base dedicada. Outra execução, mesmo em destino diferente, não pode consumir
outra prévia do mesmo candidato enquanto o envio estiver solicitado, incerto ou
confirmado. Não há transação de revisão aberta durante prompts ou HTTP.

O controle operacional continua a autoridade do envio: reserva atômica, lock,
consumo único, recibo e confirmação com histórico. O registro da revisão é um
espelho consultivo, não substitui essas garantias. Resultados persistidos:

- `CONFIRMADA`: confirmação operacional encontrada; bloqueia repetição.
- `BLOQUEADA`: validação/negação antes de envio; não há retry automático.
- `INCERTA`: possível envio, falha de resultado ou interrupção; bloqueia repetição.
- `SOLICITADA` ao reiniciar: interrompido antes do resultado local; também bloqueia.

Falha ao gravar o espelho após envio não é tratada como falha remota: o estado
solicitado permanece bloqueado e exige conferir o controle operacional. Não há
comando novo para limpar/desbloquear incertezas. Preserve os registros e use a
reconciliação existente sob revisão específica; nunca apague o banco para repetir.
`publicacao_autorizada=false` nos resultados significa que o registro não é uma
autorização reutilizável; um envio já realizado é informado por `CONFIRMADA`.
O histórico das tentativas é preservado ao preparar novamente um bloqueio, até
o teto de 100 registros por candidato/destino, sem exclusão automática.

## Bloqueadores indispensáveis da primeira oferta real

1. **Fonte independente operacional** de evidências atuais: identidade do anúncio,
   vendedor `5_green`, disponibilidade, variação e preço, com validade de 15 min.
   Não vale ligar o JSON da coleta, decisão humana ou flags como fornecedor de prova.
2. **Histórico comercialmente verificado** do mesmo anúncio/vendedor/variação:
   dois dias distintos, intervalo mínimo 24 h, janela 30 dias e preço atual abaixo
   do menor histórico comparável. Preços apenas observados não cumprem a regra.
3. **Prova operacional de afiliado** do anúncio exato para o link anexado. O
   percurso curto/social/produto manual continua insuficiente para criá-la.
4. **Revalidação operacional autorizada**: `revalidar_fila` ainda depende de
   detalhes `/items/{id}` que apresentaram 403. Esta entrega não remove essa
   verificação nem usa `/items/bulk` para contornar restrições.
5. Configuração de segurança, banco/schema validados, destino correto, autorização
   do canal/programa e confirmação humana final continuam necessários. A homologação
   técnica do Telegram prova o transporte, não a elegibilidade de uma promoção.

## Fronteiras para evolução

`FluxoSemiautomatico` guarda um contexto imutável e delega `enviar` a um gateway.
Hoje somente `TelegramExistente` está implementado. A preparação e a revisão são
reutilizáveis para um canal futuro; WhatsApp não foi implementado. Substituir a
confirmação humana por critérios automáticos exigirá homologação específica da
estratégia de autorização no mecanismo existente, sem criar um segundo transporte,
sem JSON de aprovação e sem relaxar provas, reserva, deduplicação ou incerteza.

## Ensaio offline

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_fluxo_semiautomatico.py -v -b
.\.venv\Scripts\python.exe -X utf8 -X faulthandler -B -m unittest discover -s tests -p 'test_*.py' -v -b
git diff --check
```

Os testes instalam as barreiras antes dos imports: SQLite exclusivamente temporário,
ambiente fictício, nenhum arquivo operacional e provedores/transporte falsos. O
fluxo completo usa o coletor, provas sintéticas, gerador e publicador já existentes.
Casos adicionais cobrem ausência de provas, decisões pendentes/rejeitadas,
invalidação, concorrência, negação humana, consumo único, timeout e reabertura.

Validação da integração anterior: **25 testes novos direcionados aprovados; suíte completa
com 892 testes aprovados** (867 anteriores + 25 novos), em 340 segundos.
`git diff --check` sem erros. Nenhuma chamada real, credencial ou base operacional
foi utilizada. Alterações anteriores preservadas, sem commit ou push.

As bases de revisão e operação não formam uma transação distribuída com o Telegram.
Os vetos conferem o snapshot até imediatamente antes do transporte; uma alteração
ou interrupção após iniciar o envio não garante cancelamento remoto. O resultado
deve ser confirmado/reconciliado, nunca presumido como falha para repetir.

## Validação da apresentação e seleção do MVP

- 24 novos testes em `tests/test_apresentacao_selecao_mvp.py` aprovados.
- 98 testes direcionados aprovados: 24 novos, 49 de evidências e 25 do fluxo integrado.
- Suíte completa final: **916 testes aprovados**, em 421,546 segundos.
- `git diff --check` e conferência de whitespace dos novos arquivos sem erros.
- A primeira integração de ordenação provocou 13 falhas por troca da posição de
  ofertas; foi corrigida preservando `ofertas` e adicionando `ordem_revisao`.
  Os testes antigos de evidências foram mantidos sem afrouxar suas verificações.
- Publicação real desabilitada; nenhum acesso operacional, chamada externa,
  credencial, commit ou push foi utilizado nesta rodada.

Arquivos desta rodada: `app/mensagens_publicacao.py`, `app/fluxo_semiautomatico.py`,
`app/ofertas_catalogo.py`, `app/perfil_coleta.py`, `app/revisao_manual.py`,
`tests/test_apresentacao_selecao_mvp.py` e os dois guias de fluxo/revisão.
