# OAuth Mercado Livre: renovação separada da coleta

Este documento descreve o código preparado e os passos para uma operação futura.
Nenhuma renovação, reautorização ou consulta real está autorizada pela tarefa
offline que implementou estas proteções. A leitura e atualização do arquivo de
credenciais original também exigirão autorização explícita na operação futura.

## Implementação e contratos

`renovar_token.py`, `trocar_token.py` e `oauth_mercadolivre.py` reutilizam
`credenciais_oauth.py`. Não há leitura de configuração, HTTP ou navegador no
import. Caminhos temporários absolutos podem ser injetados em todas as entradas.
O arquivo é a fonte dos dados; valores antigos em `os.environ` não o substituem.

As APIs principais conservam os retornos: `renovar_token` e `trocar_token`
retornam `(sucesso, codigo_sanitizado)`, `garantir_token_valido` retorna booleano,
e `verificar_access_token` retorna `True`, `False` ou `None`. As mensagens agora
são códigos internos. A CLI de renovação exige opt-in e caminho explícitos.
`garantir_token_valido` preserva GET `/users/me`, eventual POST `/oauth/token` e
GET de confirmação; um 403 na verificação não desencadeia renovação.

A CLI PKCE aceita `--config CAMINHO_ABSOLUTO`. Omitir mantém o comportamento
padrão anterior; a API `executar(caminho_config=...)` não mudou. Usar exatamente
o armazenamento fornecido ao radar por `--oauth-config`, sem copiar tokens entre
arquivos e sem separar seus locks/journals. Procedimento e auditoria do callback:
[preparacao_reautorizacao_pkce.md](preparacao_reautorizacao_pkce.md).
O callback mínimo e os cabeçalhos estão preparados localmente; sua publicação e
validação dependem de autorização separada, conforme
[callback_oauth_seguro.md](callback_oauth_seguro.md).

O perfil de rotação exige Access Token, Refresh Token novo e `expires_in` inteiro
entre 1 e 31536000 segundos. Não inventa validade nem mantém silenciosamente um
Refresh Token antigo quando a resposta omite o novo. Tokens devem respeitar o
envelope ASCII de Bearer, ter 8–8192 caracteres e não conter espaços/controles.
O perfil de coleta continua com seu envelope mais restrito, inalterado.

## Exclusão mútua e arquivos locais

Um lock de sistema operacional protege leitura, decisão, HTTP, validação e
persistência. Windows usa `msvcrt.locking`; POSIX usa `fcntl.flock`. A espera é
limitada (cinco segundos por padrão). O arquivo de lock permanece; não o excluir
enquanto houver processos envolvidos. O sistema libera o bloqueio quando o
processo fecha o descritor ou termina, inclusive após encerramento abrupto.

Ao lado do arquivo de configuração podem existir:

- `<config>.oauth.lock`: suporte ao lock, sem credenciais.
- `<config>.oauth.estado.json`: versão, estado e hashes SHA-256 das referências
  usadas; nunca contém tokens, códigos OAuth ou Client Secret em texto.
- `<config>.oauth.recuperacao`: cópia candidata protegida, contendo credenciais,
  retida quando a resposta válida não pôde ser completamente confirmada.
- `.tmp_oauth_*`: preparação privada para substituições; removida em falhas
  normais. Um encerramento abrupto pode deixar um temporário protegido.

Esses artefatos são ignorados pelo Git. Recuperação e temporários não devem ser
copiados para backups comuns de código nem compartilhados. No Windows a DACL
permite somente o proprietário e SYSTEM; em POSIX o modo é 0600. As permissões
são aplicadas antes de escrever conteúdo. Usar diretório local confiável, sob
controle do operador. Não usar diretórios compartilhados, sincronizados ou um
filesystem remoto para coordenar renovações.

O journal registra uma reserva ANTES de invocar o transporte HTTP. Essa gravação
contém apenas metadados, não altera credenciais e precisa funcionar para que o
POST seja permitido. Uma resposta válida é preparada em arquivo privado no mesmo
diretório. Os três valores de credenciais são confirmados juntos com um único
`os.replace` do arquivo de configuração, preservando as outras configurações.
Alterações detectadas durante a requisição impedem sobrescrever o arquivo.

Em POSIX, cada substituição sincroniza também o diretório pai **depois** de
`os.replace`, incluindo reserva do journal, candidato e credenciais. Falhar essa
sincronização impede prosseguir; não há fallback que ignore EINVAL/EIO.
A remoção final do candidato também sincroniza o diretório. Em Windows permanece
o mecanismo anterior de flush/fsync do arquivo, substituição e ACL privada;
não se tenta abrir diretório com `os.open` para fsync. Isso não acrescenta uma
garantia de resistência a queda de energia no Windows.

## Estados e falhas

- `access_token_ainda_valido` ou `tokens_ja_atualizados`: nenhuma renovação POST
  foi necessária; o estado atual foi relido sob lock.
- `renovacao_confirmada` / `autorizacao_confirmada`: resposta validada e conjunto
  local confirmado. Não comprovam permissão para todos os endpoints de coleta.
- `refresh_token_rejeitado` / `cliente_oauth_rejeitado`: recusa reconhecida, sem
  repetir a referência. Corrigir a origem com supervisão; não insistir.
- `codigo_oauth_rejeitado`: o código PKCE foi recusado. Não repetir esse código;
  uma rejeição comprovada não invalida por si só os tokens anteriores válidos.
- `timeout_antes_http`, `bloqueio_timeout`, `falha_obter_bloqueio`: não iniciar
  outra tentativa automaticamente. Um timeout comprovado antes do transporte
  não consome a reserva; a decisão de tentar novamente continua sendo humana.
- `resultado_incerto_reconciliacao_obrigatoria`: timeout, perda de conexão ou
  falha após invocar o transporte podem significar rotação já processada.
- `http_<status>_reconciliacao_obrigatoria`: resposta HTTP não 200 recebida,
  sem recusa OAuth reconhecida. Informa somente o status, preserva a reserva
  como incerta e não permite repetir o POST. Um 403 não prova Refresh Token
  inválido. Somente `invalid_grant`/`invalid_client` em 400/401 são classificados
  como as recusas específicas acima; nenhum status não 200 confirma tokens.
- `resposta_invalida_reconciliacao_obrigatoria`: resposta incompleta, tipo,
  expiração, JSON ou rotação incompatíveis após possível processamento remoto.
- `falha_persistencia_reconciliacao_obrigatoria`, `estado_local_desatualizado`:
  não restaurar automaticamente tokens anteriores; verificar journal e candidato.
- `reconciliacao_obrigatoria`: tentativa anterior pendente/incerta ou candidato
  de recuperação existente impede novo POST de renovação.
- `falha_liberar_bloqueio`: o retorno não declara sucesso. Credenciais podem já
  ter sido confirmadas; reler com supervisão, nunca presumir rollback remoto.
- `durabilidade_pre_http_nao_confirmada`: a reserva foi substituída localmente,
  mas não teve a durabilidade confirmada; nenhum POST desta tentativa ocorreu.
  Não interpretar como ausência de journal gravado nem apagar a pendência.
- `durabilidade_persistencia_oauth_nao_confirmada`: uma alteração local já
  ocorreu e seu fsync de diretório falhou. Credenciais/candidato/journal podem
  conter a nova geração. O código não declara rollback nem restaura tokens
  antigos. Após possível POST, mantém o bloqueio para reconciliação.

O journal e o arquivo de credenciais não formam uma transação com o provedor.
Se o servidor rotacionar e a resposta se perder, não há como recuperar os tokens
apenas pela atomicidade local. Se o disco falhar antes de salvar até o candidato,
o novo conjunto também pode não ser recuperável. A pendência impede retry e
exige reconciliação ou nova autorização. Não apagar journal/candidato nem
restaurar versões antigas para desbloquear a operação.

HTTP usa somente POST `/oauth/token` e GET `/users/me`, TLS padrão verificado,
sem redirects, proxies de ambiente ou retries. Negocia somente `gzip, identity`.
No transporte real, a leitura é de bytes brutos: gzip é descompactado com limite
de alocação em cada chamada, sem depender da descompactação automática do HTTPX.
O corpo descompactado tem limite de 16 KiB; o recebido tem limite de 32 KiB.
Gzip truncado, corrompido, concatenado ou com conteúdo adicional e codificações
desconhecidas são rejeitados. O prazo também é verificado durante a leitura.
O JSON exige chaves únicas e rejeita números não finitos. Campos adicionais
podem conter decimais, mas `expires_in` continua exigindo inteiro válido e os
contratos dos tokens e de rotação não mudam. O parser do journal permanece
sem aceitar decimais. Diagnósticos não reproduzem
corpo, headers, descrições livres ou exceções. O orçamento cooperativo padrão é
30 segundos, com timeout individual de no máximo 20 segundos ou tempo restante.
Não é um limite físico contra DNS/I/O bloqueado pelo sistema operacional.

A correção de leitura não reinterpreta nem desbloqueia tentativas anteriores.
Sem resposta válida preservada ou candidato de recuperação, não é possível
reconstruir localmente tokens que possam ter sido rotacionados pelo provedor.
Um novo consentimento PKCE, quando autorizado separadamente, usa o journal
existente sob lock e preserva as listas de referências usadas; atualiza seu
estado ao reservar e concluir a nova troca, sem apagar o histórico de hashes.
Um candidato de recuperação existente continua bloqueando essa troca.

## Correspondência do callback PKCE

O retorno exige exatamente um `code` e um `state`, contando também parâmetros
vazios e nomes percent-encoded. O `state` precisa pertencer à mesma execução.
Esses dois parâmetros são separados dos parâmetros fixos do Redirect URI e
não fazem parte da comparação do endereço de callback.

A comparação verifica protocolo, hostname sem distinção de maiúsculas, porta
efetiva (443 em HTTPS, 80 em HTTP) e caminho. Caminho vazio e `/` representam a
mesma raiz. Nos demais caminhos, barra final, maiúsculas, percent-encoding e
segmentos com ponto e vírgula continuam distintos. Parâmetros fixos precisam
ser preservados, incluindo valores vazios, repetições e ordem; parâmetros extras
além de `code`/`state` não são aceitos se não estiverem configurados. Userinfo,
fragmentos, portas inválidas e caracteres de controle não são aceitos.

O valor original do Redirect URI é enviado na troca, sem reescrever sua origem
ou caminho. A correspondência exata desse valor com o cadastro do provedor
continua sendo necessária. Uma página Firebase Hosting, por si só, não comprova
que o retorno chegou ao caminho configurado ou preservou o `state`.

Para conferir um caso real, o próprio usuário pode comparar privadamente o
valor configurado e o cadastro conhecido com a barra de endereços já recebida:
protocolo, hostname, porta, caminho e parâmetros fixos. Não compartilhar a URL
de retorno, `code`, `state` ou credenciais. Não editar o retorno, reutilizar
códigos nem iniciar outra autorização apenas para fazer essa comparação.

## Procedimento futuro, sujeito a autorização separada

1. Revisar as mudanças e autorizar explicitamente a leitura/atualização do
   arquivo de credenciais e uma única operação OAuth. O 403 anterior da coleta
   não comprova expiração nem autoriza consumir Refresh Token por si só.
2. Manter orquestrador e outros renovadores fora dessa operação. Usar processo
   novo, terminal local e caminho absoluto autorizado, com supervisão humana.
3. O comando abaixo verifica a expiração local e faz no máximo um POST, sem
   GET de coleta. Se o Access Token ainda estiver válido, encerra sem renovar.
   Não executá-lo durante a tarefa offline:

   ```powershell
   .\.venv\Scripts\python.exe -X utf8 -B app\renovar_token.py --renovar-supervisionado --config 'C:\Users\hugok\Downloads\BOT PROMOÇÕES\.env'
   ```

4. Ler somente o código sanitizado. Em timeout/estado incerto, não repetir,
   não remover artefatos e não executar coleta. Encerrar um processo travado
   também torna a tentativa pendente e exige reconciliação.
5. Se o provedor rejeitar o Refresh Token, o fluxo PKCE existente pode iniciar
   novo consentimento em operação separada e autorizada. Verifier e state ficam
   em memória; a URL de retorno vai somente ao prompt mascarado do mesmo
   processo. State, verifier e destino são validados antes da troca. Um candidato
   de recuperação existente exige análise antes de qualquer nova troca.
6. Só após confirmação, fornecer pessoalmente o novo Access Token ao prompt de
   `homologar_coleta.py`, em coleta autorizada separadamente. Nenhum Refresh Token,
   Client Secret ou carregamento de `.env` será adicionado ao worker de coleta.

## Validação offline

Os testes usam configuração `.fixture` temporária, HTTPX `MockTransport` e a
barreira que proíbe toda rede real, banco operacional, `.env` e navegador. Os
filhos de concorrência recebem a mesma barreira antes dos imports OAuth.
Testes cobrem substituição, recuperação, permissões Windows, processos
concorrentes, morte de processo, estado persistente, PKCE e falhas do terminal.
Linux tem implementação POSIX, mas ainda precisa de homologação nesse sistema.
