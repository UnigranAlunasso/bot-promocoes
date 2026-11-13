# Homologação de uma única mensagem técnica no Telegram

Este procedimento é futuro e exige autorização expressa para uma execução.
Não testa nem libera promoções. A mensagem é fixa e não contém ofertas.
O modo padrão mantém canais de teste e produção diferentes. Há uma exceção
específica, descrita abaixo, para o canal existente ACHADINHOS CLUB e @DrizvBot;
ela foi autorizada somente para preparação e testes offline, não para envio real.

## Preparação privada pelo usuário

1. **Modo padrão:** no aplicativo oficial do Telegram, preparar um bot exclusivo de testes e um
   canal privado exclusivo de testes. Adicionar o bot como administrador com
   permissão de publicar mensagens. Conferir manualmente em Configurações do
   canal que o tipo é **Privado**, sem username público. Não adicionar o bot
   de testes ao canal de produção. O perfil aceita canais, não grupos/DMs.
2. No modo padrão, ter os IDs numéricos canônicos dos canais de teste e produção (`-100...`).
   Não usar `@alias`. O programa exige referências distintas e confere o ID
   real do destino consultado. Se esses IDs ainda não forem conhecidos, parar;
   sua obtenção é uma preparação separada, sem executar scripts legados às cegas.
3. Guardar o token somente de forma privada. Não enviar ao Codex, não colocá-lo
   em argumentos, comandos, arquivos, logs ou `.env`. O comando abaixo limpa a
   variável de token de teste apenas deste terminal, para usar o prompt mascarado.
4. Usar um PowerShell novo e dedicado no VS Code, sem executar o bot operacional
   nesse processo. Fechar esse terminal ao concluir descarta suas configurações.

## Execução posterior, somente após autorização

O usuário executa pessoalmente, no terminal integrado do VS Code:

```powershell
Set-Location -LiteralPath 'C:\Users\hugok\Downloads\BOT PROMOÇÕES'
$env:PYTHON_DOTENV_DISABLED = '1'
$env:MODO_SIMULACAO = 'true'
$env:PUBLICACAO_ATIVA = 'false'
$env:TELEGRAM_TESTE_ATIVO = 'true'
$env:TELEGRAM_TESTE_BOT_TOKEN = $null
$env:TELEGRAM_TESTE_CHAT_ID_AUTORIZADO = $null
$env:TELEGRAM_CHAT_ID_AUTORIZADO = $null
.\.venv\Scripts\python.exe -X utf8 -B app\testar_envio_telegram.py --enviar-tecnico
```

Essas atribuições alteram somente o ambiente do terminal, não arquivos ou as
configurações persistentes do Windows. Não use `setx` nem edite o `.env`.

O programa solicita os dois IDs localmente e o token em prompt mascarado.
Não há fallback para entrada do token com eco se o terminal protegido falhar.
Antes da confirmação, mostra destino e mensagem fixa. Digitar `ENVIAR_TESTE`
autoriza somente aquela execução; qualquer outra resposta cancela sem HTTP.

## Exceção específica: canal principal ACHADINHOS CLUB / @DrizvBot

O usuário decidiu usar o canal e o bot existentes, mesmo se esse canal também
for o destino de produção. Não é necessário criar outro bot nem outro canal
para este modo. A confirmação visual de privacidade e Post Messages informada
pelo usuário não substitui as verificações de identidade/permissão na execução.

Pré-requisito: o usuário precisa conhecer o ID numérico real do ACHADINHOS CLUB.
Esse ID não foi informado ao Codex, não foi inferido pelo nome e não é lido de
arquivos operacionais. Se ainda não o conhecer, parar antes da execução real.

**Somente depois de nova autorização expressa**, em PowerShell novo e dedicado:

```powershell
Set-Location -LiteralPath 'C:\Users\hugok\Downloads\BOT PROMOÇÕES'
$env:PYTHON_DOTENV_DISABLED = '1'
$env:MODO_SIMULACAO = 'true'
$env:PUBLICACAO_ATIVA = 'false'
$env:TELEGRAM_TESTE_ATIVO = 'true'
$env:TELEGRAM_TESTE_BOT_TOKEN = $null
$env:TELEGRAM_TESTE_CHAT_ID_AUTORIZADO = $null
$env:TELEGRAM_CHAT_ID_AUTORIZADO = $null
.\.venv\Scripts\python.exe -X utf8 -B app\testar_envio_telegram.py --enviar-tecnico --autorizar-achadinhos-club
```

1. Informar o ID numérico exato do ACHADINHOS CLUB no prompt. Nesse modo ele é
   declarado como o canal principal autorizado para a mensagem técnica. IDs de
   destino herdados, se presentes, precisam coincidir; divergência bloqueia.
2. Informar pessoalmente o token de @DrizvBot no prompt mascarado. A exceção
   sempre pede esse token; não lê nem reutiliza token herdado do ambiente e
   nunca consulta `TELEGRAM_BOT_TOKEN` ou `.env`.
3. Conferir o ID, a mensagem fixa e o aviso de envio ao **canal principal**.
   Confirmar no aplicativo que o canal continua privado. Digitar exatamente
   a frase exibida, substituindo `<ID>` pelo ID numérico do próprio canal:

   ```text
   ENVIAR_TESTE ACHADINHOS CLUB <ID> PRIVADO
   ```

   `ENVIAR_TESTE` sozinho não autoriza essa exceção; ID diferente ou ausência de
   `PRIVADO` cancela antes de HTTP. O token nunca faz parte da frase.
4. A execução confere o ID do bot com o prefixo do token e exige username
   `DrizvBot`; confere o ID retornado por `getChat`, tipo `channel`, título
   exato `ACHADINHOS CLUB`, ausência de indícios públicos e Post Messages para
   aquele bot. Nome do canal sozinho nunca é suficiente. Discordância bloqueia
   sem tentativa `sendMessage`, sem consultas alternativas ou repetição.
5. Conferir uma única mensagem fixa no canal. Em resultado incerto, não repetir
   o comando; revisar o canal e obter nova autorização antes de qualquer ação.

A autorização é local, de uso único no processo e criada somente pelo caminho
excepcional da CLI. Não há flag genérica de ambiente nem autorização persistida.
A entrada padrão `enviar_teste` continua bloqueando produção. Os publicadores
operacionais não recebem essa autorização e suas guardas não foram alteradas:
`MODO_SIMULACAO=true` e `PUBLICACAO_ATIVA=false` continuam impedindo promoções.
Outra execução manual teria nova confirmação; não existe bloqueio durável entre
processos, pois o armazenamento técnico permanece descartável.

## Efeitos e resultado

- No máximo quatro POSTs HTTPS para `api.telegram.org`: `getMe`, `getChat`,
  `getChatAdministrators` e uma única tentativa `sendMessage`.
- Confere identidade do bot, canal retornado e permissão antes de enviar.
  Rejeita `username`/`active_usernames` não vazios e metadados desses campos
  com tipos desconhecidos. A ausência desses indicadores não comprova que o
  canal é privado: a verificação manual anterior continua obrigatória.
  Não segue redirects, não usa proxies/configuração de ambiente do HTTPX e
  não repete chamadas. Timeout de 15 segundos por requisição; não é um prazo
  global rígido para todo o processo.
- Respostas são limitadas a 64 KiB, JSON com chaves únicas e números finitos.
  Compressão inesperada é rejeitada; é solicitada codificação `identity`.
  Corpos, URLs de autenticação e exceções remotas não são impressos. Logs de
  bibliotecas e `SSLKEYLOGFILE` ficam desabilitados durante a operação técnica.
- A barreira de `.env` é verificada também pela aplicação antes de chamar
  `load_dotenv`, sem depender do suporte da versão instalada à variável de
  desativação. Não é necessário substituir globalmente funções do dotenv nem
  copiar/restaurar variáveis de credenciais de produção. A cadeia de imports
  foi inspecionada; não há abertura automática de SQLite ou de credenciais.
- O SQLite é criado automaticamente em diretório temporário novo. Contém
  apenas `auditoria_teste_tecnico` e `sqlite_sequence`; reutiliza o esquema,
  INSERT, hash e validações existentes. Não cria fila, histórico de promoções
  ou armazenamento OAuth. Não é necessário migrar um banco operacional.
- A auditoria registra preparação, início da tentativa e confirmação ou
  incerteza, com canal/destino/ação/hash/data. Nunca armazena o token. O arquivo
  é fechado e descartado ao terminar normalmente, inclusive após falha tratada.
- Sucesso exige recibo com `message_id` inteiro positivo e ID do chat correto,
  além da gravação local. Conferir no canal uma única mensagem técnica.

Se a falha acontecer antes de `sendMessage`, o programa informa que não iniciou
o envio da mensagem. Se houver timeout, resposta inconclusiva, interrupção ou
falha local depois do início da tentativa, informa resultado incerto. **Não
repetir o comando**: conferir primeiro o canal e decidir o próximo passo com
autorização separada. `Ctrl+C` não desfaz uma mensagem possivelmente aceita.

A auditoria é descartável e não impede uma segunda execução manual independente.
Em encerramento abrupto, a limpeza pode não ocorrer; o resíduo não contém token.
O destino configurado e a conta do bot ainda precisam de homologação real.
Não se lê token de configuração de produção para comparação. No modo padrão,
a exclusividade do bot é preparação privada do responsável; na exceção, usa-se
@DrizvBot mediante fornecimento manual do token, mantendo o `.env` inacessível.

## Verificação offline

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_telegram_tecnico_isolado.py -b -v
```

Os testes instalam a barreira contra SQLite externo, `.env`, rede, navegador
e subprocessos. Usam somente token fictício e `httpx.MockTransport`; não
simulam sucesso da validação de auditoria ou da confirmação dos recibos.

## Revisão do material externo `claude.zip`

Comparação com a implementação local em 12/11/2026, Python 3.14.5,
python-dotenv 1.2.3 e HTTPX 0.28.1. Os dois arquivos do ZIP foram somente lidos;
nenhum código extraído foi executado ou usado para sobrescrever arquivos.
Esse registro corresponde à revisão do modo padrão; a decisão posterior do
usuário permite exclusivamente a exceção técnica descrita na seção anterior.

| Recomendação/achado do material | Classificação e decisão |
| --- | --- |
| Adiar imports, bloquear `.env`, usar banco técnico mínimo e conferir efeitos da cadeia | Já resolvido no caminho local; cadeia completa reinspecionada. |
| Tornar a proteção independente da versão do dotenv (A1/A2/A4) | Correção necessária para essa independência: guarda direta antes de `load_dotenv` na aplicação; teste com carregador antigo simulado, só em memória. Não foi necessário monkeypatch de funções globais da biblioteca. |
| Restaurar todo `os.environ` e adicionar alarme de import (A3/A4) | Sugestão desnecessária para a cadeia atual, sem outras mutações no import. Evita-se copiar valores herdados de credenciais; mantidas restauração das opções usadas e proteção de `SSLKEYLOGFILE`, ausente no trecho proposto. |
| Rejeitar canal público (A5) | Correção necessária: bloqueio por username ativo e por tipos desconhecidos nesses campos. Ausência de username não é prova de privacidade. |
| Falta de fluxo completo e teste de `.env` na suíte técnica enviada | Já resolvido na versão local: os 19 testes anteriores já percorrem imports reais, HTTP simulado, SQLite, logs, configuração, cancelamento e incerteza. |
| Asserção de transporte em `test_scripts_manuais_isolados` falha pela configuração | Correção necessária de cobertura: removido somente o bloco obsoleto; mantidos os testes técnicos reais com configuração válida e MockTransport. |
| Copiar todo `app/` e adicionar integralmente o arquivo de testes do ZIP | Sugestão desnecessária. Reutilizada a barreira existente e incorporados apenas os cenários novos pertinentes, sem cópia do projeto ou leitura de `.env` isca. |
| Timeout, HTTP 500, recibo divergente, ausência de retry/redirect, sanitização | Já resolvido; acrescentado caso explícito HTTP 500 no envio ao teste existente. |
| Alterar `registrar_teste_tecnico` operacional ou o leitor geral de booleanos | Sugestão desnecessária nesta etapa. O perfil usa auditoria isolada e leitor estrito próprio; regras comerciais e APIs operacionais preservadas. |
| Bot exclusivo, privacidade manual, não repetir estado incerto, limpeza abrupta | Risco residual documentado; mantida a conferência humana e reforçada a instrução de não adicionar o bot de teste à produção. |
| Extrair o ID diretamente de uma URL do Telegram Web | Não adotado como procedimento garantido: não foi demonstrada a equivalência desses formatos. Permanecem necessários IDs numéricos previamente conhecidos pelo responsável. |

Um terminal PowerShell interativo integrado ao VS Code é suficiente. A CLI
exige TTY e entrada mascarada; não é necessário impor terminal externo nem
usar Run/Debug ou instalar dependências para esta homologação.
