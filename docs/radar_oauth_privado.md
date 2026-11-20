# OAuth privado do radar — homologação futura, não executada

O provedor é opt-in e não altera a autorização de coleta, reconciliação ou
publicação. O estado real informado EM_COLETA/acesso_negado continua bloqueado.
Não utilizar renovação para tentar resolver 403 ou repetir uma chamada negada.
Antes de uma homologação real, conferir separadamente a conclusão da execução
anterior e as permissões. Somente uma decisão explícita e registrada pelo fluxo
de reconciliação existente poderá liberar o radar. Estes comandos não liberam.

## Contrato e armazenamento

`ProvedorTokenRadar(caminho, renovacao_automatica_autorizada=False)` não faz I/O
na construção/import. Exige caminho absoluto explicitamente autorizado; não
busca `.env` e não lê tokens do ambiente. Utiliza o formato OAuth existente:
`MERCADO_LIVRE_ACCESS_TOKEN`, `MERCADO_LIVRE_REFRESH_TOKEN`,
`MERCADO_LIVRE_TOKEN_EXPIRA_EM` (epoch UTC), `MERCADO_LIVRE_CLIENT_ID` e
`MERCADO_LIVRE_CLIENT_SECRET`. A configuração deve ser preparada privadamente
pelo usuário, sem compartilhar seus valores ou adicioná-la ao Git.

Usar o mesmo armazenamento e os mesmos sidecars para todos os renovadores da
mesma conta. Não criar cópias independentes do mesmo Refresh Token: elas teriam
locks/journals diferentes. Preservar o journal e qualquer recuperação existente;
a integração não arquiva, desbloqueia nem apaga tentativas pendentes/incertas.
O fluxo existente remove o candidato de recuperação apenas ao concluir uma
gravação nova confirmada, como já fazia antes desta integração.

O arquivo não deve ficar no diretório público de configuração, banco ou backup
do radar. Windows: ACL privada para o usuário executor. Linux futuro: usuário
dedicado, pasta 0700, arquivo 0600, disco local com `flock`, relógio UTC
sincronizado. Não usar pasta compartilhada/NFS. Esses cuidados de implantação
ainda precisam ser homologados; não foi criado serviço, tarefa ou cron.

## Sequência segura

1. O radar verifica bloqueios, agenda e importações pendentes antes do provedor.
2. Confirma a intenção EM_COLETA em SQLite antes de qualquer operação externa,
   inclusive um possível POST OAuth. Falha nesse commit impede a chamada.
3. O provedor adquire o lock OAuth existente e relê configuração e journal.
   Pendência, incerteza, recuperação, inconsistência ou falha de leitura bloqueiam.
4. Token com mais de 120 segundos de validade local é retornado sem GET/POST.
   Isso comprova somente validade local; não comprova permissões na API.
5. Na margem de 120 segundos ou expirado, renovar exige tanto a configuração
   `renovacao_automatica_autorizada=True` quanto a chamada
   `permitir_renovacao=True`. A CLI usa a flag específica para essas autorizações.
   Ausência de expiração válida bloqueia; não provoca renovação especulativa.
6. Faz no máximo um POST pelo mecanismo existente, sem retry/redirect/proxy de
   ambiente, com journal reservado antes do HTTP. Sem consulta extra /users/me.
7. Só retorna o novo token após persistência atômica e releitura confirmada.
   Não sincroniza tokens no ambiente. Token retornado com validade menor que a
   margem bloqueia a coleta; não há segunda renovação dentro da chamada.
8. O supervisor recebe o token em memória e o envia ao worker pelo pipe
   existente. O orçamento da coleta permanece 12 GETs/60 segundos/três ofertas.
   O POST OAuth é separado desse orçamento e anterior ao worker (prazo OAuth
   configurado de 30 segundos, lock de até 5 segundos; não é watchdog de I/O).
9. Qualquer erro do provedor bloqueia o radar em `oauth_nao_confirmado`, mantendo
   a intenção até reconciliação. Não há tentativa automática na próxima execução.
   Os erros específicos de OAuth são sanitizados; o radar persiste o bloqueio
   genérico de OAuth, sem copiar credenciais ou exceções livres para SQLite.

Concorrência: o segundo renovador relê a geração confirmada sob o mesmo lock e
reutiliza o token válido. Não mantém cache de tokens entre ciclos. Ainda pode
haver revogação externa entre a liberação do lock e a coleta; uma negativa da API
bloqueia sem repetir ou renovar reativamente. Timeout após possível POST preserva
journal pendente/incerto, mesmo que a gravação do diagnóstico adicional falhe.

## Comandos PowerShell — somente após nova autorização operacional

Não foram executados. Não colocar tokens em argumentos, arquivos de roteiro,
logs ou variáveis de ambiente. A variável abaixo contém **somente um caminho**.
Usar o caminho privado já autorizado, não copiar credenciais para tentar liberar
um journal. Fazer backup privado verificável antes de operar, conforme política
de recuperação OAuth e do banco dedicado.

```powershell
Set-Location -LiteralPath 'C:\Users\hugok\Downloads\BOT PROMOÇÕES'
$ConfigOAuth = 'C:\CAMINHO_PRIVADO\oauth.conf'

# Um ciclo, sem renovar: token precisa ter mais de 120s de validade local.
.\.venv\Scripts\python.exe -X utf8 -B app\radar_autonomo.py executar --diretorio .\radar_autonomo --diretorio-revisao .\revisao_manual --habilitar-agendamento --oauth-config $ConfigOAuth --autorizar-radar-sem-publicacao

# Alternativa: um ciclo com autorização ADICIONAL para até um POST preventivo.
# Não executar as duas alternativas como tentativas consecutivas.
.\.venv\Scripts\python.exe -X utf8 -B app\radar_autonomo.py executar --diretorio .\radar_autonomo --diretorio-revisao .\revisao_manual --habilitar-agendamento --oauth-config $ConfigOAuth --autorizar-radar-sem-publicacao --autorizar-renovacao-oauth
```

Em estado bloqueado, a CLI encerra antes de abrir o cofre, pedir token ou iniciar
worker. Se a agenda ainda não estiver devida, não chama o provedor. Sem a flag
`--autorizar-radar-sem-publicacao`, permanece a confirmação no terminal. Sem
`--oauth-config`, permanece o modo manual com `getpass`, sem renovação. Flags de
autorização não são gravadas para habilitar execuções futuras silenciosamente.

Na homologação futura verificar: uma chamada OAuth **ou nenhuma** conforme a
validade, resultado do ciclo, ausência de token em saída e nenhuma publicação.
Em negativa 401/403/429, timeout ou resultado incerto: parar, conferir o estado
sanitizado e não repetir. Não apagar journal/recuperação/locks para prosseguir.

Linux futuro: substituir o executável por `./.venv/bin/python` e usar caminhos
absolutos privados da VPS. Só depois de homologar um ciclo e reinício, autorizar
separadamente `--continuo --intervalo 900`. Não foi configurada execução contínua.
O modo automático de coleta não autoriza divulgação nem transforma OBSERVADO
em COMERCIAL_VERIFICADO. Aprovação humana e publicadores não foram alterados.

## Validação offline

`tests/test_tokens_radar.py` usa exclusivamente credenciais fabricadas, transporte
HTTPX simulado e barreiras em SQLite temporário. Exercita validade, margem,
expiração, duplo opt-in, concorrência em threads/processos, journal, persistência,
incerteza, reinício, bloqueios HTTP, CLI não interativa e modo manual. As suítes
anteriores de OAuth, migração e intenção durável complementam as regressões.
Nenhuma operação real foi realizada na preparação.

Resultado desta rodada: **321 testes direcionados distintos aprovados**, incluindo
**22 novos** deste provedor/integração. Inclui 170 testes anteriores de radar,
intenção, migração e OAuth, mais 129 de histórico, perfil e modalidades.
A suíte completa não foi repetida. `git diff --check` e as verificações separadas
de whitespace dos arquivos novos passaram.
