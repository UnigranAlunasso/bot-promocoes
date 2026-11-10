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

Ela confere `integrity_check`, duplicidades históricas, valores nulos, a
definição exata de `UNIQUE(item_id, data_operacional)` e os `CHECKs` de
`controle_publicacao`. Qualquer divergência bloqueia a aplicação; não remova
linhas nem recrie tabelas para contornar o diagnóstico.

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
