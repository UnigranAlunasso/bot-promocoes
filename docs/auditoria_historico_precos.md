# Auditoria técnica do histórico de preços

Base examinada: `main`, commit `8c2985c`. O diagnóstico original abaixo foi
produzido em uma rodada sem alterações de produção. Na rodada posterior, os
três defeitos foram corrigidos localmente e as caracterizações foram convertidas
em regressões do comportamento correto. Consulte o adendo ao final e
`docs/radar_autonomo.md` para a implementação atual.

## Escopo e limites da conclusão

Foram examinados os caminhos pertinentes de `radar_autonomo.py`,
`persistencia_observacoes.py`, `ofertas_catalogo.py`, `perfil_coleta.py`,
`radar_mercadolivrre.py`, `modalidades_radar.py`, `revisao_manual.py`,
`persistencia_revisao.py` e `homologar_coleta.py`, além das barreiras e testes
relacionados. Isso não constitui uma nova auditoria geral dos arquivos.

Não foram abertos `.env`, credenciais, sessões, registros OAuth, bancos
operacionais, o banco real do radar ou o banco real de revisão. Não houve HTTP,
coleta, publicação, commit ou push. Todos os bancos utilizados nos testes foram
criados em diretórios temporários sob as barreiras existentes.

Assim, a gravação e a consulta estão comprovadas em cenários sintéticos. A
quantidade, idade, identidade e integridade das capturas reais não foram
verificadas. Os defeitos abaixo podem explicar o resultado observado, mas não
permitem afirmar qual deles ocorreu na operação do usuário.

## Conclusão

O armazenamento consegue acumular observações e reconhecer uma queda de preço
observada para a mesma identidade, inclusive após reabrir o banco em outros
processos. Os quatro campos negativos apresentados pelo usuário não comprovam,
isoladamente, ausência de gravação.

Foram reproduzidos três defeitos: consulta ancorada em ficha antiga, seleção por
produto que pode esconder outro anúncio com histórico suficiente e perda da
fase de importação pendente em um caminho de erro posterior ao commit das
capturas. A agenda também não garante acompanhamento recorrente do mesmo
anúncio: realiza descoberta com exclusão temporária de produtos recentes.

Nenhum desses defeitos foi corrigido em produção nesta etapa. Os testes de
caracterização que os demonstram passam ao confirmar o comportamento atual;
isso não significa que o comportamento tenha sido reparado.

## Fluxo completo e separação dos bancos

1. `modalidades_radar.coletar_modalidade` seleciona a categoria e usa os caminhos
   existentes de descoberta, detalhe de produto e ofertas.
2. `radar_mercadolivrre.encontrar_produto` aplica a exclusão de produtos recentes.
   As ofertas filtradas chegam a `perfil_coleta.observar`.
3. `perfil_coleta.observar` normaliza IDs, preço, vendedor, moeda, variação e
   instante de captura UTC. O resultado limitado é devolvido pelo worker.
4. Depois do worker, `RadarAutonomo._salvar_pendente` projeta os campos públicos,
   valida cada captura com `criar_observacao_preco` e grava todas as ofertas no
   histórico, junto de `recentes` e do pacote de importação. Essa gravação usa
   uma transação `BEGIN IMMEDIATE` no banco dedicado do radar.
5. A diversificação escolhe somente uma oferta por produto para a revisão,
   respeitando a ordem de preferência de vendedor recebida do perfil. Isso não
   reduz o conjunto de capturas gravadas no histórico.
6. `_importar_pendente` importa esse pacote na fila de revisão e só depois limpa
   o checkpoint. São dois bancos e duas transações, com recuperação local por
   pacote persistido, não uma transação SQLite única entre os arquivos.

| Armazenamento | Responsabilidade | Referência |
| --- | --- | --- |
| `radar_autonomo/radar.sqlite3` | Observações OBSERVADO, produtos recentes, cursor, próxima execução, bloqueios e pacote pendente | `app/radar_autonomo.py:73`, `:149`, `:289` |
| Banco dedicado de revisão | Fichas, decisões, links e contexto da revisão | `app/persistencia_revisao.py`, `app/revisao_manual.py` |
| Banco operacional `data/promocoes.db` | Fluxo operacional distinto; não é a fonte da comparação observada do radar | Não foi acessado |

A abertura dedicada valida marca e identificação do armazenamento. O radar
proíbe promoção de sua persistência a evidência comercial e não instala um
fornecedor operacional de provas. Aprovar uma ficha não altera esse contrato.

Há outro caminho de entrada: `homologar_coleta.main`, com importação opcional
para revisão, chama diretamente `fila.adicionar_coleta`. Ele não alimenta o
histórico do radar (`app/homologar_coleta.py:212–218`). O teste confirmou revisão
preenchida e histórico vazio nesse caminho simulado. Caso seja esse o comando
usado na operação, trata-se de uma explicação possível; o uso real não foi
inspecionado. O worker deve continuar sem persistência operacional.

## Identidade, tempo e deduplicação

### Identidade histórica

`_identidade` e `_consultar` exigem:

`item_id + product_id + seller_id + variation_id + BRL + grau_verificacao`.

Referências: `app/persistencia_observacoes.py:25–35`, `:134–153`.

- Vendedores e variações diferentes não compartilham preços de referência.
- O Product ID também participa da chave. Uma mudança de associação ao catálogo
  fragmenta o histórico; não se deve juntar automaticamente produtos diferentes.
- `variation_id IS ?` diferencia NULL de um identificador concreto. Duas
  capturas com NULL podem ser comparadas como observações da identidade
  disponível, mas isso não comprova que a opção/cor real seja a mesma.
- A consulta separa OBSERVADO de COMERCIAL_VERIFICADO. A presença de dados de
  reputação não promove automaticamente a captura ao segundo grau.

### Horários e comparação

`_instante` exige timezone e normaliza para UTC. A captura rejeita instantes
futuros e antigos além da janela de frescor permitida para registro. A data
armazenada é a da captura, não a de um replay posterior.

Referências: `app/ofertas_catalogo.py:141`, `:212–244`;
`app/perfil_coleta.py:610–629`.

`comparar_observado` busca somente observações anteriores à atual, dentro de
30 dias. Exige pelo menos duas anteriores, em dois dias UTC distintos, com
intervalo de pelo menos 24 horas entre os extremos. Datas civis diferentes
com somente uma hora de intervalo não bastam.

Referência: `app/radar_autonomo.py:136–147`.

| Capturas da mesma identidade | Resultado na comparação atual |
| --- | --- |
| Dia 1, 12h: R$ 150; dia 2, 12h: R$ 100 | Insuficiente: existe apenas uma captura anterior |
| Dia 1, 12h: R$ 150; dia 2, 12h: R$ 130; dia 2, 18h: R$ 100 | Suficiente; menor anterior R$ 130; queda observada |
| Mesmo histórico, preço atual R$ 130 ou maior | Suficiente; sem queda em relação ao menor anterior |

Consequências dos campos do relatório:

- `historico_observado_suficiente=false`: o conjunto anterior à ficha consultada
  não atende aos critérios; não significa necessariamente banco vazio.
- `menor_preco_observado=null`: o mínimo fica oculto enquanto não há suficiência.
- `queda_observada=false`: inclui ausência de referência e preço sem queda.
- `desconto_comercial_comprovado=false`: é deliberadamente constante nesse
  comparador. Acumular observações não pode convertê-lo em desconto comprovado.

Os limites de 30 dias, de exclusão da própria captura e de microssegundos foram
exercitados. O relógio da máquina continua sendo uma dependência operacional:
normalizar timezone não corrige um relógio incorreto. Não há evidência de que
timezone ou relógio expliquem o caso real.

### Deduplicação

O identificador deriva da identidade e do instante UTC normalizado, sem incluir
o preço (`app/ofertas_catalogo.py:151`). A inserção compara integralmente o
registro já existente (`app/persistencia_observacoes.py:91–104`).

- Replay idêntico não cria outra observação.
- Mesmo instante expresso em outro offset não cria outra observação.
- Mesmo identificador de captura com preço diferente falha com
  `observacao_conflitante`; o preço original é preservado.
- Nova captura em outro horário é armazenada, mesmo com o mesmo preço. Isso é
  necessário para demonstrar continuidade temporal.
- Categoria não participa da chave. A mesma captura reapresentada em outra
  categoria não duplica; outra captura posterior pode acumular histórico.

## Reinicialização, categorias e frequência real

O cursor, o próximo horário, as observações e os produtos recentes são
persistentes. Os testes reabriram o armazenamento e também usaram três processos
de teste sucessivos: as contagens foram 1, 2 e 3 e a terceira captura reconheceu
a queda, sem conceder comprovação comercial.

Quando a importação da revisão falha com `PENDENTE_IMPORTACAO` preservado, a
próxima execução recupera o pacote local sem chamar novamente o coletor. Uma
interrupção em `EM_COLETA` bloqueia com `interrupcao_incerta`, em vez de repetir
silenciosamente a operação. Há, porém, a exceção de recuperação descrita adiante.

Com oito categorias e intervalo global de 900 segundos:

- Uma categoria é iniciada por intervalo, não todas as oito.
- A volta ideal à mesma categoria leva `8 × 900 = 7.200 segundos`, ou duas horas.
- O modo contínuo verifica a agenda a cada 30 segundos; isso não corresponde a
  uma coleta a cada 30 segundos.
- Os últimos 20 produtos vistos nas seis horas anteriores são enviados como
  exclusão global antes das consultas individuais. A exclusão vale entre
  categorias também (`app/radar_autonomo.py:210–214`).
- Com rankings estáveis e poucos produtos, uma mesma identidade pode só voltar
  a ser capturada após seis horas. Mais produtos podem deslocá-la da lista de
  20, e mudanças no ranking, vendedor ou anúncio podem impedir sua volta.
- Backoff, negativas de acesso e bloqueios por interrupção aumentam os tempos
  ou suspendem o ciclo. Não há garantia de revisita do mesmo anúncio.

A simulação de 121 ciclos, a cada 900 segundos, com um produto estável por
categoria, produziu capturas às 0h, 6h, 12h, 18h, 24h e 30h. A comparação ainda
era insuficiente às 24h porque as anteriores iam somente de 0h a 18h; tornou-se
suficiente às 30h. Esse é um exemplo sintético, não um prazo garantido para os
dados reais. A ausência de uma lista explícita de acompanhamento por identidade
é uma lacuna para a finalidade de histórico contínuo.

## Problemas confirmados

### BLOQUEADOR de recuperação confiável — checkpoint pendente pode perder sua fase

Arquivo: `app/radar_autonomo.py:177–183`, `:232–245`.

Depois que `_salvar_pendente` confirma capturas e pacote como
`PENDENTE_IMPORTACAO`, a atualização separada do backoff pode lançar uma
exceção. O `except` redefine incondicionalmente a fase para `PRONTO`, embora o
JSON pendente continue armazenado. A recuperação só reconhece o pacote pela
fase `PENDENTE_IMPORTACAO` (`:199`). Uma coleta posterior pode sobrescrevê-lo.

Reprodução específica: coleta sintética parcial com oferta válida e timeout;
falha SQLite injetada somente no UPDATE de backoff depois do commit. Resultado:
captura preservada, ficha não importada, pacote presente e fase PRONTO. Outro
teste demonstra o pacote anterior sendo substituído no ciclo seguinte.

Efeito: não apaga o histórico já confirmado, mas perde o caminho de recuperação
da revisão e torna incompleto o conjunto mostrado por `oportunidades`. Não há
evidência de que esse erro tenha ocorrido no banco real.

Correção proposta: preservar a fase/checkpoint já confirmados no tratamento de
erros; recuperar importações pendentes antes de nova coleta e impedir sua
sobrescrita. Testar falhas antes e depois de cada commit sem repetir chamadas
de resultado desconhecido nem desbloquear negativas de acesso.

### IMPORTANTE — oportunidades consulta o instante e o preço de uma ficha antiga

Arquivo: `app/radar_autonomo.py:258–265`.

O comando itera a revisão e usa o `observado_em` da ficha como limite superior
do histórico. Não consulta a captura mais recente da identidade no radar.

Reprodução: revisão mantém R$ 150 em t0; histórico contém t0/R$ 150,
t+24h/R$ 140 e t+30h/R$ 100. A comparação direta da última captura detecta queda;
`oportunidades` mantém R$ 150 e histórico insuficiente, pois corta a consulta em
t0. A seleção de somente uma oferta por produto para a revisão pode deixar
outras fichas antigas mesmo quando novas capturas continuam sendo gravadas.

Correção proposta: avaliar a observação mais recente da identidade exata,
separando-a explicitamente da versão revisada/aprovada. Nunca atualizar uma
aprovação silenciosamente ou usar a mudança como autorização de envio.

### IMPORTANTE — diversificação pode ocultar um anúncio com referência suficiente

Arquivo: `app/radar_autonomo.py:271–275`.

A ordenação considera gift card nominal e queda observada; depois mantém
somente a primeira ficha por Product ID. Suficiência e frescor não desempataram
duas fichas sem queda.

Reprodução: anúncio A antigo tem histórico insuficiente; anúncio B do mesmo
produto, outro vendedor, tem histórico suficiente sem queda. A entra primeiro e
elimina B da apresentação. O resultado mostra somente insuficiência, embora B
tenha uma referência válida. Nenhum preço de vendedores distintos é misturado.

Correção proposta: selecionar o representante por critérios explícitos de
frescor e cobertura histórica ou apresentar as alternativas por identidade,
mantendo a diversificação e a política de vendedor. Não comparar A com B como
se fossem o mesmo anúncio.

## Lacunas e hipóteses para o caso real

As seguintes explicações dependem de inspeção futura autorizada; não estão
confirmadas na operação:

- Operação recente, ainda sem duas capturas anteriores separadas por 24 horas.
- Ranking ou escolha de vendedor/Item ID variáveis, sem revisita da identidade.
- Uso da homologação direta com importação só para a revisão.
- Ficha desatualizada, apesar de capturas mais recentes no radar.
- Seleção por produto ocultando outra identidade com mais histórico.
- Uso de diretórios dedicados diferentes entre coleta e consulta.
- Pausas, backoff ou bloqueios que interromperam o acompanhamento.

O comando atual não informa contagens, primeira/última captura, amplitude
temporal, idade da ficha nem motivo de insuficiência. Portanto, os mesmos
false/null representam situações muito diferentes. A consulta também limita
o resultado a 1.001 linhas e falha conservadoramente quando ultrapassa 1.000;
esse motivo deve ser distinguido de histórico ausente.

Não foi encontrado indício sintético de perda de capturas após fechamento
normal, mistura de vendedor/variação ou promoção automática a comprovação
comercial.

## Plano de correção em etapas pequenas

1. **Recuperação do checkpoint:** converter as caracterizações de falha posterior
   ao commit em regressões da recuperação correta. Preservar a importação
   pendente e a idempotência entre os dois bancos. Exercitar DELETE/WAL,
   reinício e falhas antes/depois da confirmação. Não alterar dados reais.
2. **Diagnóstico somente leitura:** expor por identidade contagens total e
   anterior elegível, primeiro/último UTC, intervalo em horas, data da ficha,
   captura mais recente e motivo de insuficiência. Sem URLs, credenciais ou
   promoção de grau. Um diagnóstico do banco real exigirá autorização própria.
3. **Consulta de oportunidades:** usar a última captura da mesma identidade;
   separar contexto atual do contexto aprovado e corrigir a escolha do
   representante por produto. Testar que a aprovação antiga permanece inválida
   para dados alterados e que vendedores continuam isolados.
4. **Caminho único de ingestão:** definir explicitamente quais comandos alimentam
   histórico e revisão após encerrar o worker. Reutilizar as persistências
   existentes, sem segunda base de histórico e sem escrita oculta operacional.
5. **Acompanhamento contínuo:** separar descoberta de revisita por identidade
   conhecida, com estado persistente e orçamento compartilhado. Reservar parte
   do orçamento existente para acompanhamento somente por meios autorizados.
   Não aumentar limites nem repetir automaticamente 401/403/429. Priorizar
   cobertura temporal, diversidade e vendedor, sem chamar popularidade de
   desconto. Validar oito categorias, falhas de rede e reinício sinteticamente.
6. **Homologação futura:** somente após revisão das correções e autorização,
   inspecionar metadados sanitizados do histórico dedicado e acompanhar a mesma
   identidade por mais de 24 horas. A comprovação comercial e a publicação
   continuam em seus fluxos separados.

Otimização de índice composto por identidade/tempo pode ser avaliada depois,
com medição sintética. Não é uma causa comprovada dos false/null nem justifica
alterar retenção ou apagar registros.

## Validação offline desta rodada

Foram aprovados **245 testes distintos**, sendo **23 novos**:

| Arquivo/padrão | Testes |
| --- | ---: |
| `test_auditoria_historico_precos.py` | 23 |
| `test_radar_autonomo.py` | 25 |
| `test_persistencia_observacoes.py` | 23 |
| `test_historico_ofertas.py` | 35 |
| `test_revisao_persistente.py` | 34 |
| `test_*coleta.py` | 89 |
| `test_modalidades_radar.py` | 16 |

A suíte completa anterior de 1.055 testes não foi repetida. As regressões
direcionadas cobrem identidade, persistência, histórico, coleta e revisão.

Comando para reproduzir os 23 testes novos a partir da raiz do projeto:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_auditoria_historico_precos.py -b
```

Os testes reutilizam as barreiras existentes antes dos imports: ambiente
fictício, bloqueio de rede e de conexões externas, bancos temporários. O teste
com processos filhos usa o bootstrap protegido da infraestrutura existente.
Nenhum script de coleta real é executado.

Cobertura nova: duas capturas totais insuficientes; duas anteriores mais a
atual; preço igual/maior; vendedor; variação/NULL; Product ID; replay e conflito;
offset; timezone ausente/futuro; datas com menos de 24h; janela de 30 dias e
microssegundos; reabertura; persistência de todas as ofertas; entrada de
homologação sem histórico; categoria cruzada; ficha antiga; diversificação;
falha após commit; recuperação local; falha SQL específica de backoff; rotação
de 30 horas; três processos sucessivos.

As alterações desta rodada ficam locais, sem commit ou push. A primeira
correção recomendada é preservar o checkpoint confirmado em todos os caminhos
de erro, seguida da transparência diagnóstica e da atualização do contexto da
consulta de oportunidades.

## Adendo — implementação das correções

O corpo acima preserva o diagnóstico da auditoria inicial; descrições de
defeitos e números de testes dessa seção se referem àquela etapa.

Os três defeitos foram reproduzidos antes da correção com quatro falhas
esperadas e agora têm regressões aprovadas:

1. **Checkpoint durável:** o pacote pendente impede nova gravação; erros após
   commit preservam a fase de importação. A recuperação também reconhece pacotes
   antigos com fase PRONTO. Importação e limpeza são idempotentes, sem coleta
   adicional nem perda da decisão humana em um replay idêntico.
2. **Captura recente:** oportunidades usa o último registro da identidade
   `item_id + vendedor + variation_id`. Uma mudança de Product ID inicia uma
   série separada na comparação, sem juntar os preços dos dois produtos.
   A ficha e a aprovação originais não são alteradas pela consulta.
3. **Diversificação:** suficiência e frescor participam da seleção do anúncio
   representante do produto, depois da prioridade de queda observada e da
   despriorização de gift card nominal.

Foi acrescentado diagnóstico agregado com contagem total, datas UTC, dias,
intervalos, mínimo bruto, preço atual e cobertura da janela anterior. Insuficiência
tem motivo explícito e não é apresentada como constatação de ausência de queda.
As agregações não carregam um histórico ilimitado na memória e mantêm o bloqueio
conservador acima de 1.000 observações anteriores na janela.

O acompanhamento persistente agenda uma identidade conhecida em lugar da
descoberta quando sua revisita está vencida. Mantém o cursor das oito categorias,
o intervalo global, os tetos de 12 GETs/60 segundos/três produtos/três ofertas,
e o bloqueio após negativas de acesso. Reutiliza os endpoints de catálogo e o
cliente protegido, sem /items, bulk, scraping, fallback ou aumento de limites.
Se o anúncio não aparecer na lista recebida, não inventa uma observação.

O esquema dedicado v2 acrescenta apenas a tabela de acompanhamento. A atualização
da v1 reconhecida é transacional, inclui o preenchimento das identidades antigas
e valida o estado antes do commit. Não altera capturas, revisão, retenção, bancos
operacionais ou credenciais. Nesta rodada, só bases temporárias foram abertas.

Limitações mantidas: a cobertura depende das respostas autorizadas de catálogo;
NULL não comprova variação/cor; as revisitas compartilham o orçamento com a
descoberta e não têm prazo garantido sob carga ou bloqueios; o relógio deve estar
correto. Pacotes que já tenham sido sobrescritos pela versão antiga não são
recriados automaticamente a partir de dados incompletos; suas capturas, quando
existentes, continuam disponíveis para comparação. O caminho CLI de homologação direta continua importando somente para a
revisão: a persistência permanente e o acompanhamento pertencem à agenda do
radar. Não há comprovação comercial ou autorização de publicação nesta etapa.

Foram acrescentados 30 testes em `tests/test_historico_continuo.py`, além da
conversão dos testes de caracterização da auditoria em regressões. Os cenários
cobrem falha em cada gravação, commits antes/depois da confirmação, DELETE/WAL,
reinício, replay, atualização aditiva/rollback, identidade, contexto humano,
diagnóstico, revisita e limites do transporte simulado. A execução da suíte
completa terminou com **1.108 testes aprovados**, em 424,767 segundos, sem falhas
ou testes ignorados: 1.055 anteriores, os 23 da auditoria e 30 novos de histórico
contínuo. Os testes direcionados também passaram. `git diff --check` e a checagem
de espaços dos arquivos novos passaram. Tudo permanece local, sem commit/push.

## Adendo — intenção durável e snapshot consistente

A revisão final identificou duas lacunas remanescentes no fluxo alterado. Os
resultados e o esquema v2 descritos no adendo anterior são históricos; a versão
atual do armazenamento é v3, com atualização aditiva das bases v1/v2 reconhecidas.

### Causas reproduzidas antes da correção

- **Perda do bloqueio:** após 401/403/429, uma falha no UPDATE de `bloqueio`
  deixava a fase EM_COLETA já confirmada. O tratamento genérico podia sobrescrevê-la
  como PRONTO sem bloqueio. Os testes sintéticos reproduziram ADIADO indevido nos
  três status, em DELETE e WAL. A conclusão não depende de dados reais.
- **Leituras de momentos diferentes:** o SELECT da última captura e os SELECTs
  dos agregados eram independentes. Um escritor concorrente confirmava R$ 90
  depois da leitura de R$ 100: preço e data/mínimo retornados pertenciam a
  capturas diferentes. O defeito foi reproduzido em DELETE e WAL.

### Correção do bloqueio

A fase existente EM_COLETA foi reforçada como intenção durável, evitando um
journal paralelo de execução. Cursor, fase e horário são confirmados por uma
transação explícita antes de invocar qualquer coletor, provedor ou worker.
Falhas de UPDATE/commit não chegam ao callback; uma confirmação de commit
perdida também termina antes de iniciá-lo.

O bloqueio explicativo é gravado separadamente, mas sua falha não pode resolver
a intenção prévia. A reinicialização bloqueia diretamente pela fase EM_COLETA,
sem depender de uma segunda escrita para registrar interrupcao_incerta. O
tratamento genérico só permite retomar uma falha local após resultado conclusivo;
não apaga bloqueios nem presume conclusão de exceções do coletor.

401/403/429, término de worker não confirmado, timeout e falha de comunicação
incerta ficam bloqueados para reconciliação. Resultados parciais válidos podem
ser importados localmente quando o bloqueio foi confirmado, sem liberar outra
consulta externa. HTTP 5xx conclusivo mantém o backoff conhecido. Nenhum teto de
requisições, prazo, aprovação ou validação comercial foi afrouxado.

A intenção não resolvida tem precedência sobre um pacote de importação. Mesmo
na presença dos dois, nenhuma importação pode limpar EM_COLETA: primeiro ocorre
a reconciliação explícita, mantendo o pacote íntegro; só depois ele pode ser
importado localmente, sem nova coleta.

A liberação agora exige decisão e contexto explícitos, além da confirmação
REVALIDAR_RADAR. Uma decisão antiga não pode liberar uma intenção posterior.
O INSERT em `reconciliacoes` e a liberação da agenda ficam na mesma transação;
o registro contém UTC, fase/bloqueio anteriores e um código fechado de declaração
humana. Não é evidência independente da API e não autoriza publicação. O
procedimento está em `docs/radar_autonomo.md`; não foi executado em dados reais.

### Correção da leitura

`oportunidades` passa a ler a captura recente e todos os agregados em uma única
transação de leitura. O diagnóstico público também fixa seu snapshot. Uma
transação já aberta pelo chamador não é confirmada nem descartada pelo helper.
Os filtros de anúncio/vendedor/variação, Product ID da série, BRL, grau OBSERVADO,
UTC e janela de 30 dias permanecem. A ficha aprovada continua intacta.

No teste WAL, o escritor confirma durante a leitura, que continua vendo os três
registros originais. No teste DELETE, o primeiro commit do escritor é bloqueado
pela leitura; a gravação local ocorre depois de fechar o snapshot. A consulta
seguinte vê R$ 90. As duas modalidades retornam preço/data/mínimo coerentes e
preservam a aprovação. Não há HTTP nos testes, inclusive no escritor.

### Testes e limites

Os 20 testes de `tests/test_radar_intencao_snapshot.py` cobrem intenção confirmada
vista por outra conexão, zero chamadas em falha anterior, commits incertos,
401/403/429 com falha SQLite e reinício sem nova chamada, worker não encerrado,
falha no tratamento genérico, reconciliação/rollback/contexto antigo, atualização
v2 → v3, precedência sobre o pacote pendente, concorrência DELETE/WAL, identidade
e transação do chamador. Os 20 passaram na execução direcionada. A suíte completa
do código final passou com **1.128 testes**, em 388,508 segundos, sem falhas ou
testes ignorados (1.108 anteriores + 20 novos). `git diff --check` e as checagens
separadas de whitespace nos arquivos novos passaram. Nenhum commit/push foi feito.

As regressões anteriores foram preservadas. O cenário de falha no UPDATE de
backoff após capturas confirmadas usa agora HTTP 500 conclusivo: timeout incerto
não é mais elegível à retomada automática. Os testes de timeout preservam as
capturas parciais, mas exigem reconciliação para novas consultas.

Limitações: registro local não comprova resultado remoto; a reconciliação depende
de conferência humana e não pode contornar permissões. Falhas já ocorridas em
versões antigas, sem intenção/bloqueio remanescente, não podem ser inferidas
automaticamente. DELETE pode atrasar o escritor durante a leitura; grandes
históricos ainda precisam de medição específica. Nenhum banco real foi aberto
ou atualizado, e nenhuma chamada externa/publicação foi executada.
