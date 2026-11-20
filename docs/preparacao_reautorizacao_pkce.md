# Preparação offline de reautorização PKCE e durabilidade

Esta preparação não autoriza leitura de credenciais reais, navegador, POST,
deploy, coleta ou reconciliação. Nenhum desses passos foi executado.
As alterações anteriores e o esquema do journal foram preservados.

## CLI e armazenamento compartilhado

`oauth_mercadolivre.py --config CAMINHO_ABSOLUTO` agora encaminha esse mesmo
arquivo tanto à criação da autorização quanto à troca PKCE. Sem o argumento,
mantém o `.env` padrão anterior. Não há leitura no import ou parsing da CLI;
caminho relativo ou argumento inesperado falha sem imprimir o valor recebido.
Não colocar tokens, código OAuth ou URL de retorno em argumentos.

O arquivo deve ser exatamente o configurado no radar por `--oauth-config`.
Não criar uma cópia independente do Refresh Token para contornar pendência:
locks e journal ficam ao lado desse mesmo armazenamento. `renovar_token.py`
continua com sua CLI própria; a API Python de autorização não foi alterada.

## Durabilidade POSIX/Linux e erros após substituição

Sequência de cada escrita atômica: temporário privado no mesmo diretório,
escrita/flush, fsync do arquivo, conferência do conteúdo anterior quando exigida,
`os.replace`, abertura do diretório pai e fsync do diretório, fechamento do fd.
Isso se aplica ao journal **antes do POST**, ao candidato de recuperação, às
credenciais e ao journal final. Após remover o candidato, sincroniza o pai
novamente. O programa não remove o arquivo de lock nem muda o formato do journal.

Se falhar fsync do diretório após a troca, a exceção sanitizada
`ErroPersistenciaIncertaOAuth` indica `alteracao_local_realizada=True`.
O arquivo novo pode já estar visível; não há promessa de rollback ou ausência
de escrita. Nenhum dado sensível ou caminho é incluído na exceção.

- Na reserva, retorna `durabilidade_pre_http_nao_confirmada`, sem POST. A reserva
  local que pode ter sido gravada é preservada, sem limpeza ou nova tentativa.
- Após possível POST, retorna `durabilidade_persistencia_oauth_nao_confirmada`.
  Preserva o candidato quando ainda existente e tenta registrar `incerto` no
  journal. Se essa escrita também falhar, a reserva previamente sincronizada
  continua sendo a barreira; não depende de uma segunda gravação salvadora.
- Se os novos tokens já substituíram o arquivo, eles não são sobrescritos pelos
  anteriores. O retorno de erro não significa que nada foi gravado.
- Erros genéricos de persistência, timeout e locks continuam conservadores.

No Windows não há tentativa de fsync de diretório via `os.open`; preservam-se os
flushes de arquivo e as ACLs anteriores. No Linux, filesystem local precisa
suportar fsync de diretório; rejeição não é ignorada. O hardware deve honrar
flushes. Mocks não demonstram resistência física a falta de energia, e a
homologação nativa Linux/armazenamento da VPS ainda é necessária.

## Auditoria estática anterior do callback local

Registro da versão anterior à preparação do callback mínimo. O template descrito
abaixo foi posteriormente substituído **somente no código local**, com headers
restritivos. Estado atual, auditoria complementar, testes e procedimento de
deploy: [callback_oauth_seguro.md](callback_oauth_seguro.md). Nenhum deploy ou
atestado da versão publicada decorre dessa alteração local.

Arquivos encontrados: `public/index.html` e `firebase.json`; a configuração de
Hosting aponta para `public` e reescreve rotas para `/index.html`. A inspeção não
consultou o site publicado, logs, credenciais ou configurações remotas.

Constatações da cópia local:

- É o template padrão de boas-vindas do Firebase, não um callback dedicado.
- O JavaScript inline não lê `code`/`state`, não os altera e não troca tokens.
  Não existe encaminhamento explícito desses parâmetros no código inline.
  A URL permanece na barra do navegador, sem limpeza por `history.replaceState`.
  A reescrita local não implementa um redirecionamento OAuth adicional.
- Não há uso explícito de cookies, localStorage ou sessionStorage pelo inline.
  Não há impressão explícita de code/state; há `console.error(e)` para falhas
  dos SDKs. Não é possível provar o conteúdo dessa exceção sem o SDK executado.
- Carrega vários SDKs desnecessários, incluindo auth, database, firestore,
  messaging, storage, analytics, remote-config e performance, além de
  `/__/firebase/init.js?useEmulator=true`. Chamadas explícitas de analytics e
  performance no template estão **comentadas**, não devem ser descritas como
  telemetria comprovadamente ativa.
- Os SDKs e `init.js` não estão incluídos no código local auditado. Podem ter
  acesso à URL do documento. Não foi demonstrado vazamento, mas não é possível
  atestar ausência de armazenamento, logs ou tráfego por esses componentes.
- Há link para a documentação externa com `target=_blank`, sem política explícita
  de referrer/noreferrer. Não clicar durante o callback. O template não define
  CSP/referrer-policy e o firebase.json não configura esses headers.

Conclusão: preservar a query na barra permite o percurso manual existente,
mas esta página não foi homologada como callback mínimo seguro. Recomenda-se
uma etapa separada para substituir o template por página estática sem SDKs,
telemetria, links ou encaminhamentos externos, com políticas restritivas.
Isso não foi implementado ou publicado nesta rodada. O estado do Hosting já
publicado pode ser diferente; não há comparação remota autorizada.

## Conferência privada da Redirect URI — não executar nesta tarefa

1. Com processos renovadores/radar parados e futura autorização específica para
   leitura, o **usuário** abre privadamente o armazenamento correto e localiza
   somente `MERCADO_LIVRE_REDIRECT_URI`. Não compartilhar o arquivo, screenshots
   com credenciais ou URL contendo `code`/`state`.
2. Comparar o valor literal com o cadastro no DevCenter. O endereço público
   informado nesta etapa foi `https://bot-promocoes-16589.web.app`. Confirmar
   protocolo, hostname, porta, caminho, barra final e eventuais parâmetros fixos.
   Não incluir `code` ou `state` no valor configurado. Não editar automaticamente.
3. O programa envia o valor configurado sem reescrevê-lo tanto à autorização
   quanto ao POST. O callback recebido tolera raiz vazia versus `/`, caixa de
   hostname e porta padrão explícita; demais caminhos e parâmetros fixos são
   comparados rigorosamente. Essa tolerância não substitui a correspondência
   literal com o cadastro exigida na emissão/troca do código pelo provedor.
4. Confirmar que radar, CLI PKCE e demais renovadores usam o mesmo arquivo e
   os mesmos sidecars. Registrar apenas “corresponde” ou “diverge”, sem valores
   privados. Divergência exige correção privada autorizada antes de continuar.

## Reautorização futura — sujeita a autorização expressa separada

Antes: confirmar o callback publicado, a configuração, o término de todos os
renovadores e recuperação privada verificável dos artefatos OAuth. Journal
pendente/incerto não autoriza repetir renovação. Candidato de recuperação
existente bloqueia nova troca até análise. Não apagar nem restaurar artefatos
para forçar execução. Reautorização nova preserva referências já usadas, mas
atualiza o estado corrente do journal; não cria histórico novo de eventos.

```powershell
Set-Location -LiteralPath 'C:\Users\hugok\Downloads\BOT PROMOÇÕES'
.\.venv\Scripts\python.exe -X utf8 -B app\oauth_mercadolivre.py --config 'C:\CAMINHO_PRIVADO\oauth.conf'
```

Substituir somente o caminho pelo armazenamento aprovado. Este comando abrirá
o navegador e poderá fazer um POST real; **não foi executado**. Autorizar no
navegador com a conta correta. Manter o mesmo processo aberto e colar a URL
completa de retorno exclusivamente no prompt mascarado. Não compartilhar a URL,
não passá-la em argv, não reutilizar códigos ou retornos de outra execução.

Exigir `autorizacao_confirmada`. Em erro/timeout/durabilidade incerta, parar sem
retry e preservar artefatos para reconciliação autorizada. Sucesso confirma
tokens locais, não permissões de todos os endpoints e não desbloqueia radar.
Reconciliação do radar exige decisão e contexto explícitos, registro transacional
e autorização separada; a negativa anterior não deve ser “resolvida” por refresh.
Somente depois poderá ser autorizado um teste mínimo de API, sem publicação.

Linux futuro usa `./.venv/bin/python` e caminhos privados absolutos. Não foi
instalado serviço/agendamento nem autorizada operação contínua nesta preparação.

## Testes da preparação anterior

Os números abaixo registram aquela rodada. Os testes adicionais e a suíte da
preparação atual do callback estão em [callback_oauth_seguro.md](callback_oauth_seguro.md).

`tests/test_oauth_preparacao.py` acrescenta 14 testes: CLI explícita/padrão,
erros sanitizados, PKCE com transporte falso, sequência de fsync, fechamento de
descritores, preservação Windows e falhas no journal inicial/final, candidato,
credenciais e remoção do candidato. Todos usam fixtures temporários. O ramo
POSIX é exercitado por syscalls simuladas neste PC Windows, sem alegar ensaio
nativo Linux ou teste físico de queda de energia.

Validação completa desta preparação: **1.187 testes aprovados**, sem falhas ou
testes ignorados, em 430,755 segundos. Os 14 testes novos também passaram
isoladamente antes da suíte completa. Comando executado exclusivamente offline:

```powershell
.\.venv\Scripts\python.exe -X utf8 -X faulthandler -B -m unittest discover -s tests -p 'test_*.py' -b
git diff --check
```

A referência histórica de 308 era um conjunto direcionado, não o total da suíte
atual. A última suíte completa documentada tinha 1.128 testes: os 59 adicionais
incluem 23 de migração v3, 22 de integração OAuth/radar das rodadas anteriores e
os 14 desta preparação. Não são 879 testes novos desta implementação.
`git diff --check` e as checagens separadas dos arquivos novos passaram.
Todas as alterações continuam locais; não houve leitura de credenciais reais,
alteração de banco/journal real, rede, deploy, reautorização, commit ou push.
