# Ciclo completo sintético

`tests/test_ciclo_completo.py` exercita o fluxo existente, sem chamar o bot
operacional. Não há um publicador alternativo nem uma autorização de teste
adicionada ao código de produção.

| Etapa | Código de produção exercitado |
| --- | --- |
| Tendência recebida | `banco.criar_banco`, filtros incremental/comercial e `classificar_categorias` |
| Coleta de produto e ofertas | `radar_mercadolivrre.executar_radar`, descoberta de categorias, detalhes, ofertas e compatibilidade do termo |
| Seleção e deduplicação | Ranking, `oportunidade_aprovada`, `montar_ranking_final`, `fila_publicacao.salvar_candidato_fila` |
| Conferência comercial | `revalidar_oferta.revalidar_fila`, ranking e `validar_item_catalogo` |
| Afiliado | `afiliado.salvar_link_afiliado`, validação da resposta do gerador, confirmação SALVAR e revalidação final |
| Mensagem | `processar_prontos.processar_item`, `gerar_promocao.gerar_texto`, roteador real Gemini/Groq, validação contextual, fallback e persistência |
| Aprovação e reserva | `seguranca_publicacao._solicitar_confirmacao_humana`, hash do contexto e `reservar_publicacao` |
| Envio e confirmação | `publicador_telegram.publicar`, revalidação posterior à aprovação, início do envio, adaptador Telegram, confirmação atômica e `desempenho.registrar_publicacao` |

As respostas HTTP de Mercado Livre e Telegram, o SDK Gemini e o HTTP da Groq
são falsos. O método de requisição ao gerador Edge é substituído antes de
qualquer acesso ao navegador. O teste não substitui filtros, ranking, roteador,
validador do afiliado, autorizador, reserva ou confirmação. Falhas de persistência
são injetadas exclusivamente para testar o rollback.

Os IDs, a etiqueta de afiliado, os tokens, o destino e a resposta do gerador
são exclusivamente sintéticos. A prova passa pelo validador real e só existe
no SQLite temporário. Isso não comprova afiliação ou redirecionamento reais e
não autoriza reutilizar esses registros em produção.

O ambiente é limpo antes dos imports. A barreira compartilhada restringe SQLite
à pasta temporária, impede ATTACH externo, rede, navegador, leitura de `.env`
e perfis operacionais. Nos testes integrados, subprocessos são proibidos. As
suítes antigas que precisam de processos usam o bootstrap protegido já testado.
`dotenv` é falso e tentativas de gravar configuração são erros.

As flags de publicação ficam ativas apenas nesse ambiente efêmero para
exercitar a máquina de estados real. O status `publicado` nos bancos de teste
representa aceitação pelo transporte falso, não uma publicação em canal real.

## Aprovação humana

A entrada simulada confere item, mensagem e estado e registra em memória um
operador fictício. A CLI real apresenta os dados, lê a resposta e vincula a
confirmação ao hash de item/canal/destino/mensagem. Nenhum teste substitui essa
função por aprovação incondicional. Mensagem alterada após a resposta, ausência
de terminal e rejeição não produzem autorização de envio.

A CLI atual não autentica individualmente o operador. O nome fictício do teste
não cria essa capacidade. Aprovação remota autenticada continua pendente.

## Passagem pela triagem e histórico conservadores

O ensaio reaproveita também `ofertas_catalogo` e `persistencia_observacoes`.
O helper `triagem_sintetica` usa as funções de coleta já existentes e a mesma
normalização `PerfilColeta.observar`, sem criar outro radar ou ativar outro
cliente. Tudo permanece sob HTTP falso e a barreira externa do teste.

O cenário completo fornece explicitamente item ativo sem variações, vendedor
ativo `5_green` e dois snapshots comerciais fictícios, de sete e dois dias
antes. Os snapshots passam pelo armazenamento SQLite temporário e pelo
comparador existentes. A deduplicação é consultada na fila temporária. Os dados
não são amostras reais nem inferências a partir de outros vendedores.

Três regressões acrescentam somente a ligação entre essas etapas no ensaio:

- Oferta coletada sem evidências: triagem `PENDENTE_VERIFICACAO`, sem permissão
  de solicitar aprovação. O autorizador existente recusa esse estado por
  status; nenhum candidato é inserido e não há gerador, confirmação ou envio.
- Oferta sintética elegível: passa pelo afiliado e geração de mensagem já
  testados e chega à confirmação da mensagem/destino. Responder `CANCELAR`
  não cria reserva nem publicação confirmada.
- A mesma oferta elegível, com confirmação específica: reutiliza integralmente
  `exigir_ciclo_completo`, incluindo recibo falso, confirmação/auditoria/métricas
  temporárias e bloqueio da segunda tentativa. Nenhum publicador foi duplicado.

A triagem agora é obrigatória no fluxo operacional: `validacao_comercial`
reutiliza `avaliar_oferta_coletada` antes de inserir na fila, revalidar, gerar ou
registrar afiliado e mensagem, reservar e iniciar envio. O adaptador confere
novamente imediatamente antes do transporte. Ranking, status legado e flags
na oferta não substituem evidências independentes. Sem fonte confiável,
a operação fica bloqueada; `obter_evidencias_confiaveis` retorna `None` por
padrão. Nenhuma aquisição real foi habilitada nesta integração.

Os testes substituem somente essa fonte por snapshots fictícios congelados em
memória; o validador comercial permanece real. A deduplicação é consultada no
SQLite temporário, desconsiderando somente a própria linha durante revalidação.
Dentro das transações é usada a mesma conexão, sem confirmar trabalho alheio.

A reserva vincula em memória os fatos comerciais aprovados ao token já
existente. Preço, identidade, estoque, vendedor ou histórico diferentes exigem
nova aprovação, assim como alteração de mensagem ou destino. Reconsultar os
mesmos fatos não invalida a aprovação; evidências devem continuar dentro dos
15 minutos e o vínculo também expira em 15 minutos. Não foram adicionadas
tabelas ou evidências na fila. Reiniciar o processo perde esse vínculo e
bloqueia o envio da reserva: é necessária revisão pelo fluxo existente e nova
aprovação. Reservas antigas não ganham autorização automaticamente.

Depois de um envio, registrar o recibo e reconciliar resultados incertos
continua independente da validade comercial posterior. Vencimento após a ação
externa não pode apagar seu registro nem autorizar repetição.

Continuam separados: coleta de homologação sem persistência/IA/envio,
armazenamento experimental restrito a temporários e fluxo de publicação
existente. A falta de acesso autorizado a detalhes/estoque/variação impede
obter evidências reais completas. Afiliados, provedores de texto e canal/destino
Telegram reais ainda exigem homologação e autorização próprias.

## Resultados de falha

| Situação | Estado/resultado esperado |
| --- | --- |
| Aprovação ausente/rejeitada ou mensagem modificada | Sem reserva e sem tentativa Telegram |
| Preço alterado ou item indisponível após aprovação | Reserva cancelada sem envio; nenhuma tentativa Telegram |
| Falha do provedor de IA | Fallback Python, sem inventar preço, desconto ou produto |
| Falha de conexão na tentativa Telegram | Sem sucesso declarado; política conservadora mantém `incerta`, mesmo que o mock saiba que nada foi aceito |
| Timeout após possível aceitação | `incerta`, sem confirmação ou métricas novas e sem reenvio automático |
| Resposta sem `message_id` válido | Não é recibo de sucesso; mantém `incerta` sem confirmar |
| Erro após INSERT do histórico, antes do commit | Rollback da confirmação e `incerta`; registros anteriores preservados em DELETE e WAL |
| Reinício após aceitação e antes da confirmação | `enviando` persiste; reconciliação explícita converte para `incerta` sem reenviar |
| Repetição ou concorrência | Uma confirmação e exatamente uma tentativa autorizada |
| Trigger introduzido durante consulta comercial ou IA | Gravação bloqueada na transação; históricos anteriores preservados |

A integração não transforma uma tentativa HTTP em prova de não envio. A
distinção comprovada antes do transporte permite `cancelada_sem_envio`; depois
de uma tentativa inconclusiva, continua necessária reconciliação humana.

## Execução isolada no Windows

Somente o ciclo integrado:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_ciclo_completo.py -b -v
```

Travas operacionais e caminhos alternativos, também inteiramente sintéticos:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_triagem_operacional.py -b -v
```

Regressões aprovadas e ciclo, sem descobrir os scripts operacionais/manuais:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -c "import sys, unittest; loader=unittest.TestLoader(); suite=unittest.TestSuite(loader.discover('tests', pattern=p) for p in ('test_migracao*.py', 'test_barreira_publicacao.py', 'test_publicacao*.py', 'test_ciclo_completo.py')); result=unittest.TextTestRunner(verbosity=1, buffer=True).run(suite); sys.exit(not result.wasSuccessful())"
```

## Limites para homologação

O perfil de item reconhecido exige BRL, preço positivo finito, identidade de
produto/item/vendedor consistente, status ativo, estoque comprovado e nenhuma
variação não selecionada. Além da revalidação legada de identidade, a triagem
exige vendedor ativo com reputação `5_green`, evidências atuais e histórico
comparável em dois dias separados por pelo menos 24 horas, dentro de 30 dias,
com queda frente ao menor preço anterior. Perfis de variação desconhecidos são
bloqueados para revisão, sem adivinhar a escolha do comprador.

Ainda precisam de homologação os formatos/permissões reais do Mercado Livre,
o gerador de afiliados Edge/CDP, o SDK e os provedores reais, a autorização do
canal Telegram e seus resultados reais. WhatsApp e Linux não foram homologados.
O banco operacional não foi inspecionado nem migrado. Permanece a impossibilidade
de uma única transação entre a API externa e SQLite; commits de resultado incerto
ou alterações de esquema exigem tratamento conservador e revisão manual.
