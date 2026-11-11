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

A pré-verificação nunca cria o índice. A aplicação revalida colunas, dados e
o nome do índice dentro de `BEGIN IMMEDIATE`, antes do DDL, e desfaz a transação
em caso de falha. A verificação posterior e os consumidores operacionais
continuam exigindo o índice presente, único e não parcial nas duas colunas
esperadas.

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
Uma conexão injetada com transação pendente é rejeitada sem descartá-la.
O retorno de sucesso exige as tabelas completas, o índice obrigatório válido,
ausência de erros e diagnóstico ligado ao mesmo caminho. A pré-verificação
isolada continua aceitando um legado válido ainda sem o índice.

## Backup e aplicação

Após a pré-verificação aprovada, escolha um destino novo e absoluto para o
backup. A API de backup do SQLite produz uma cópia consistente inclusive quando
o banco usa WAL; não copie somente o arquivo `.db` com o processo ativo.

```powershell
python app/migrar_publicacao.py --banco C:\caminho\absoluto\promocoes.db --aplicar --backup C:\backup\promocoes-antes-publicacao.db
```

O comando faz a pré-verificação de novo, cria o backup, abre uma transação de
migração e realiza uma nova verificação ao final. A migração repetida é segura
quando o esquema já é compatível. Se uma pré-verificação posterior falhar,
interrompa a operação e preserve o diagnóstico e o backup para análise.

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
