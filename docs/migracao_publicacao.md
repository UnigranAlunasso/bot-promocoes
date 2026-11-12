# Migração operacional da publicação

Esta migração é deliberadamente explícita. Ela nunca é executada durante uma
importação, coleta, geração de copy ou publicação. Antes de iniciar, interrompa
os publicadores e reconciliadores e mantenha o caminho absoluto do banco de
produção fora de comandos copiados para ambientes de teste.

## Pré-verificação

Use somente uma cópia ou um banco de teste para ensaiar o procedimento. No
ambiente operacional, a pré-verificação é somente leitura:

```powershell
python app/migrar_publicacao.py --banco C:\caminho\absoluto\promocoes.db
```

Ela confere `integrity_check`, duplicidades históricas, valores nulos, as
colunas `id`, `item_id` e `data_operacional`, a definição de
`UNIQUE(item_id, data_operacional)` e os `CHECKs` de `controle_publicacao`.
O diagnóstico distingue o índice ausente, válido ou incompatível. A ausência
de `ux_fila_item_data` é permitida somente com a fila e os dados válidos: a
criação fica pendente da aplicação explícita. Índice incompatível, parcial,
por expressão ou nome ocupado por outro objeto continua bloqueando a aplicação.
Não remova linhas nem recrie tabelas para contornar o diagnóstico.

Os CHECKs de controle_publicacao são extraídos do CREATE TABLE por análise
léxica e de parênteses, ignorando comentários, defaults e identificadores que
apenas contenham a palavra CHECK. Suas expressões completas são comparadas ao
contrato reconhecido de estados, token e confirmação. Não são aceitas
tautologias, restrições adicionais desconhecidas nem ausência do vínculo.
O analisador nunca executa as expressões do catálogo para provar equivalência.

São preservadas variações de caixa ASCII, espaços, comentários, aspas de
identificadores, ordem de IN/AND/OR, parênteses e equivalências reconhecidas
de negação de nulidade. Os CHECKs podem estar combinados. O vínculo canônico
já implica o enum, portanto um CHECK separado com os estados é opcional.
estado precisa impedir SQL NULL, por NOT NULL ou CHECK equivalente reconhecido.
token_hash e confirmacao_hash precisam permitir NULL nas operações legítimas;
NOT NULL nessas colunas contradiz o contrato e é rejeitado antes do DDL.
Outras expressões exigem revisão manual; não se presume sua compatibilidade.
`estado` exige comparação BINARY, compatível com os valores exatos usados no
Python. NOCASE, RTRIM e collations desconhecidas são rejeitadas. Modificadores
explícitos COLLATE BINARY nos CHECKs são aceitos; outros são bloqueados. A
collation efetiva é conferida por EXPLAIN, sem executar a comparação; o cookie
do esquema evita reutilizar opcodes anteriores a uma mudança de definição.

A classificação estática de todo o esquema main precede integrity_check e as
consultas aos registros. CHECKs fora de controle_publicacao, colunas geradas,
tabelas virtuais, índices de expressão, collations desconhecidas e defaults
fora do perfil de literais/CURRENT_TIMESTAMP/CURRENT_DATE/CURRENT_TIME exigem
revisão manual. Índices comuns e predicados parciais simples, sem funções ou
operadores não classificados, continuam permitidos; não são removidos.
Views e triggers não são avaliados pelo integrity_check; as tabelas esperadas
e os triggers continuam sujeitos aos validadores específicos existentes.

Essa barreira também é aplicada à origem e ao snapshot do backup, à entrada
da migração e aos consumidores. SAVEPOINTs de leitura fixam o esquema durante
classificação e consultas, inclusive em WAL, sem confirmar ou descartar trabalho
do chamador. As validações finais permanecem na transação anterior ao único
COMMIT da migração. Não se usa quick_check como substituto da classificação.
Se o esquema não puder ser classificado, o diagnóstico informa integridade=None
(não verificada), acompanhado do erro de esquema; isso nunca significa sucesso.
A contagem compartilhada de dados inconsistentes inclui estado IS NULL e os
demais campos obrigatórios e também é exigida pelos consumidores.

## Tipos e contratos mínimos

`contratos_sqlite.py` valida as colunas usadas por fila, geração/edição de
mensagem, prova de afiliado, reserva, confirmação, auditoria e desempenho.
Isso inclui as seis tabelas da publicação e, quando presentes, `cupons` e
`cupom_aplicabilidade`. A migração não cria nem habilita essas tabelas opcionais.
`offers` e `trends` pertencem à coleta e não fazem parte deste contrato de
publicação; os testes funcionais devem verificar seus consumidores separadamente.

IDs próprios exigem INTEGER PRIMARY KEY como alias real de rowid, com ou sem
AUTOINCREMENT. INT PRIMARY KEY, PK composta, INTEGER PRIMARY KEY DESC na coluna,
WITHOUT ROWID e defaults que substituam a geração automática são bloqueados.
Os vínculos internos exigem coerção inteira e células `typeof(...)='integer'`.
INTEGER/INT/BIGINT e a afinidade NUMERIC clássica (inclusive DECIMAL) são aceitos:
nas operações usadas, `7`, `'7'` e `'007'` convergem para o mesmo inteiro. TEXT,
REAL e ausência de afinidade são rejeitados para essas chaves. O tipo ANY em
tabela STRICT é tratado especialmente: preserva `'007'` como texto e não é
considerado NUMERIC. Nenhuma célula existente é convertida pelo validador.

Canal, destino, estado, hashes e demais identidades exatas exigem TEXT/BINARY
quando textuais. As collations comerciais da fila continuam preservadas pelo
contrato já existente de `item_id`/`data_operacional`. Valores numéricos e datas
têm afinidades e tipos armazenados conferidos, sem substituir validações de
conteúdo, autorização ou regras de negócio.

NOT NULL é exigido nos campos obrigatórios; os campos que o Python grava como
NULL precisam continuar admitindo NULL. `estado` conserva a alternativa de
CHECK equivalente reconhecido. Defaults omitidos pelos INSERTs, como datas de
auditoria/envio e zeros de métricas/flags, são conferidos estaticamente. São
aceitas equivalências demonstradas, como FALSE/0 e parênteses sobre constantes.
UNIQUEs completos são exigidos nas identidades da publicação, desempenho e
cupons; UNIQUEs adicionais que restringem operações legítimas são bloqueados.
Colunas adicionais NOT NULL sem default utilizável também bloqueiam a migração.

FKs declaradas nos quatro vínculos obrigatórios precisam apontar para o pai e
chave esperados; destinos implícitos na PK são permitidos quando comprovados.
FKs adicionais não previstas nos contratos são bloqueadas, pois podem impedir
INSERTs legítimos mesmo com todos os registros atuais referencialmente válidos.
Legados sem essas declarações continuam sujeitos às consultas referenciais
explícitas. As políticas ON DELETE/ON UPDATE não são alteradas. Auditoria e
carryover mantêm referências opcionais, inclusive a IDs históricos sem pai
atual quando não há FK declarada. NULL e ausência legítima continuam distintos
de objetos incompatíveis, como uma VIEW ocupando o nome de tabela.

As verificações ocorrem na pré-verificação, novamente dentro da transação antes
do primeiro DDL, antes do backfill e nas validações finais anteriores ao COMMIT.
Os consumidores da fila, métricas e cupons reutilizam a barreira de expressões
e os contratos aplicáveis antes de utilizar a estrutura. Apenas as oito colunas
de características da copy já previstas para desempenho podem faltar no perfil
legado aditivo; outros campos obrigatórios ausentes exigem revisão manual.
Isso pode bloquear bancos antes aceitos pela verificação parcial. O diagnóstico
não apaga registros, não reconstrói tabelas e não tenta completar esquemas.

A pré-verificação nunca cria o índice. A aplicação revalida colunas, dados e
o nome do índice dentro de `BEGIN IMMEDIATE`, antes do DDL, e desfaz a transação
em caso de falha. A verificação posterior e os consumidores operacionais
continuam exigindo o índice presente, único e não parcial nas duas colunas
esperadas.

Os quatro triggers de proteção da fila e do controle têm tabela, momento,
evento, colunas de UPDATE, condição completa e ação conferidos por um analisador
restrito de SQL. A validação não executa o SQL encontrado no catálogo. Ausências
legítimas são permitidas na pré-verificação: a migração cria essas proteções e
confere as quatro definições antes do backfill e novamente antes do commit.
A cada validação também confere o catálogo TEMP e rejeita seus triggers,
identificando os nomes. Erros ou metadados desconhecidos desse catálogo bloqueiam
a operação; a verificação não depende apenas da proteção inicial da conexão.
A função garantir_tabelas_seguranca também exige esses triggers dos bancos
utilizados pelos seus consumidores operacionais.

Comentários, caixa ASCII, identificadores entre aspas, parênteses redundantes,
BEFORE implícito, FOR EACH ROW, ordem dos termos AND/OR e dos estados em IN
podem ser equivalentes. A prova compara as estruturas completas e mantém a
ação RAISE(ABORT) e sua mensagem. Definições existentes equivalentes são
preservadas; nenhuma definição incompatível é removida ou substituída.

O DML direto do backfill grava em controle_publicacao. A análise também inclui
tabelas alcançadas transitivamente por CASCADE, SET NULL ou SET DEFAULT das FKs:
uma constraint legada com REPLACE pode provocar exclusões e essas ações indiretas.
Nenhuma FK ou política é alterada. Triggers adicionais nas tabelas alcançáveis
exigem a mesma prova de equivalência a uma guarda canônica; SQL não classificável
bloqueia a migração com indicação de revisão manual. Triggers de tabelas não
alcançadas são preservados; um nome canônico na tabela errada é sempre rejeitado.
Essa verificação não constitui auditoria dos efeitos de triggers em outras
operações do bot. Gramáticas equivalentes não reconhecidas também são
bloqueadas, em vez de presumidas seguras.

O contrato de `fila_publicacao.id` exige `INTEGER PRIMARY KEY` como alias real
de `rowid`, em tabela comum. São aceitas as variantes com e sem `AUTOINCREMENT`,
inclusive `STRICT` e a chave declarada como restrição da tabela quando mantêm
esse comportamento. O SQLite garante unicidade, não nulidade e geração do ID
nesses casos, mesmo quando `table_info` informa `notnull=0`. `INTEGER UNIQUE`,
`INT PRIMARY KEY`, chave composta, `WITHOUT ROWID` e a variante de coluna
`INTEGER PRIMARY KEY DESC` não atendem ao contrato. Nenhum ID é corrigido ou
renumerado para adequar um banco incompatível.

As collations de `item_id` e `data_operacional` são preservadas. O índice deve
usar as mesmas regras das comparações `coluna = ?` e do `GROUP BY` dessas
colunas: `BINARY`, `NOCASE` ou `RTRIM`, conforme o esquema existente. Isso vale
tanto para índice herdando a collation quanto para declaração explícita.
Divergências em qualquer sentido bloqueiam o uso; o índice não é recriado.

A verificação compartilhada usa `sqlite_master`, `table_xinfo`, `table_list`,
`index_list` e `index_xinfo`. Como os PRAGMAs de coluna não expõem collations,
ela também compila comparações com `EXPLAIN`, sem executar a consulta nem ler
registros. Se uma versão do SQLite produzir metadados não reconhecidos, ou
uma collation personalizada não puder ser classificada, a operação é bloqueada
para revisão manual. As mesmas verificações ocorrem antes da migração, dentro
da transação e nos consumidores operacionais; não fazem DDL nem reparos.

Nomes SQL são comparados sem distinção de caixa apenas para letras ASCII,
como no SQLite. `ID` e `id` são equivalentes; semelhanças Unicode não são.
Isso também vale para os nomes das collations e do índice canônico: uma
collation personalizada como `NOCAſE` não é reconhecida como `NOCASE`.

Índices adicionais não são removidos. Índices não únicos são permitidos.
Um UNIQUE adicional é compatível quando sua unicidade já é garantida pelo
`id` direto ou pelas duas chaves de deduplicação com comparações equivalentes
ou mais discriminantes. Por exemplo, um índice adicional BINARY é redundante
quando o canônico usa NOCASE; o inverso pode rejeitar candidatos distintos e
é bloqueado. A ordem das chaves adicionais e predicados parciais não impedem
essa prova quando as chaves suficientes estão presentes. Restrições
independentes, expressões ou predicados cuja compatibilidade não é comprovada
exigem revisão manual. O diagnóstico identifica o índice que bloqueou o uso.

Cada chamada pública de aplicação exige caminho absoluto explícito para um
banco existente. O CLI resolve seu caminho configurado uma vez, na entrada.
A operação mantém uma única conexão à origem para pré-verificação, backup,
aplicação e pós-verificação, sem modificar `seguranca.CAMINHO_BANCO`. Funções
operacionais sem argumentos mantêm sua configuração anterior; a migração
sempre injeta caminho e conexão. A abertura usa `mode=rw`, nunca cria uma
origem ausente e rejeita conexão com origem diferente, anexos ou objetos TEMP.

A identidade de arquivo (`st_dev`, `st_ino`) é capturada antes da abertura e
conferida nas etapas, dentro de `BEGIN IMMEDIATE` e antes do commit. Identidade
indisponível, arquivo substituído ou divergência de conexão bloqueiam a operação.
Por padrão, uma conexão injetada com transação pendente é rejeitada sem
descartá-la. A chamada direta de `aplicar_migracao_publicacao` continua
iniciando e concluindo sua própria transação, sem fechar uma conexão fornecida.
O wrapper `aplicar_migracao` inicia a transação após o backup e chama a aplicação
com `gerenciar_transacao=False`. Esse modo exige uma conexão com transação ativa:
o chamador assume as validações finais e o COMMIT/ROLLBACK, sem confirmação ou
descarte implícito pela função interna.
O retorno de sucesso exige as tabelas completas, o índice obrigatório válido,
ausência de erros e diagnóstico ligado ao mesmo caminho. Todas essas verificações
e a conferência final de identidade usam a mesma conexão, antes de um único
COMMIT. A chamada direta também faz as validações finais antes de confirmar.
BEGIN, COMMIT e ROLLBACK são SQL explícito, inclusive para conexões fornecidas
com `autocommit=True`. A pré-verificação isolada continua aceitando um legado
válido ainda sem o índice.

## Backup e aplicação

Após a pré-verificação aprovada, escolha um destino novo e absoluto para o
backup. A API de backup do SQLite produz uma cópia consistente inclusive quando
o banco usa WAL; não copie somente o arquivo `.db` com o processo ativo.

```powershell
python app/migrar_publicacao.py --banco C:\caminho\absoluto\promocoes.db --aplicar --backup C:\backup\promocoes-antes-publicacao.db
```

O comando faz a pré-verificação de novo, cria o backup, abre uma transação de
migração e realiza as verificações finais antes de confirmar. Falhas de DDL,
preenchimento histórico, integridade, diagnóstico ou identidade anteriores ao
commit desfazem a transação inteira; o backup já criado permanece disponível.
A migração repetida é segura quando o esquema já é compatível. Se uma verificação
final falhar, preserve o diagnóstico e o backup para análise.

## Checagem e restauração

Valide o backup e o banco migrado com `PRAGMA integrity_check` em uma cópia ou
por meio da pré-verificação. Para restaurar, pare todos os processos que usam o
banco e restaure o snapshot com a API `sqlite3.Connection.backup` para um novo
arquivo, valide-o e só então faça a troca operacional segundo o procedimento
de backup aprovado. Nunca apague automaticamente o banco atual, arquivos WAL
ou históricos.

## Estados incertos

`reservada` e `enviando` são recuperados somente pela reconciliação explícita:
uma reserva antiga que não iniciou envio torna-se `cancelada_sem_envio`; um
envio interrompido torna-se `incerta`. `incerta` e `confirmada` não são
reativadas automaticamente. A equipe deve reconciliar manualmente o destino
externo e, diante de qualquer dúvida, manter o bloqueio — nunca reenviar uma
promoção incerta.

Uma nova tentativa após `cancelada_sem_envio` exige nova confirmação humana; a
frase digitada e a identidade do operador não são gravadas. A confirmação é
vinculada ao item, canal, destino e hash da mensagem dentro da mesma transação
que cria a reserva.

## Constraints e triggers no caminho de publicação

Os contratos das tabelas usadas pelo bot também inspecionam os tokens do SQL
de criação: `index_list` não informa o algoritmo de conflito das constraints.
Somente ABORT implícito ou explícito é comprovadamente compatível. REPLACE
pode apagar o registro anterior; IGNORE, FAIL e ROLLBACK também alteram a
semântica esperada dos consumidores. Essas políticas são bloqueadas, inclusive
em PRIMARY KEY e NOT NULL, sem reconstruir tabelas nem normalizar registros.
Comentários, identificadores entre aspas e literais não são tratados como
cláusulas de conflito.

A migração mantém seu alcance de DML em `controle_publicacao`. O caminho de
publicação valida separadamente os triggers de controle, fila, históricos,
auditorias e métricas, além de efeitos transitivos de FKs. Triggers TEMP são
bloqueados. O diagnóstico nunca executa o SQL dos triggers para testar sua
equivalência. Definições não comprovadas exigem revisão manual.

Reserva, início do envio, confirmação e reconciliação revalidam o contrato na
própria conexão, sob `BEGIN IMMEDIATE`, antes das gravações. Isso também vale
para inserção de candidatos e gravação de métricas, com seus respectivos
conjuntos de tabelas. A trava SQLite impede DDL concorrente até o fim dessas
transações, em DELETE e WAL. Validar com conexão fornecida não confirma nem
descarta trabalho do chamador.

Não se mantém uma transação de escrita durante a chamada ao provedor. Portanto,
um administrador ainda pode alterar o esquema durante o envio externo. A
revalidação posterior bloqueia a confirmação sobre um esquema incompatível.
Se o mesmo risco impedir gravar `incerta`, mantém-se `enviando`, sem afirmar
que a mensagem não foi enviada. Ambos os estados bloqueiam reenvio automático;
é necessária reconciliação manual do destino e do banco. Nenhuma dessas
verificações torna atômicos o SQLite e a API externa ou elimina a incerteza
de uma confirmação de disco cujo resultado não possa ser comprovado.

As suítes de publicação usam somente bancos temporários, dotenv e transportes
simulados. Sua barreira bloqueia conexões externas (inclusive ATTACH e o driver
direto), rede, navegador e arquivos sensíveis. Processos Python de teste são
explicitamente controlados e recebem a barreira antes dos imports da aplicação.
Não execute descoberta irrestrita de todos os testes como substituto dessas
suítes isoladas.
