# Identidade das publicações do ACHADINHOS CLUB

## Identidades e limites desta correção

- Canal oficial: `@achadinhosclubr`, ID `-1004428293625`.
- Bot oficial: `@DrizvBot`, ID `8986443550`.
- Esses identificadores são públicos. Nenhuma credencial, configuração privada,
  base operacional ou recibo real foi consultado nesta investigação.

O relato de nome e avatar diferentes não permite confirmar a causa da publicação
anterior. Não há prova de destino errado, mudança de autoria ou cache apenas
pela diferença entre `ACHADINHOS CLUB` e `Achadinhos Club`. Não foi feita consulta
ao canal, ao bot ou à mensagem real. A identidade visual precisa ser conferida
pelo usuário no Telegram antes de outra operação autorizada.

Foi comprovada offline uma lacuna de código: anteriormente, a conferência
assistida aceitava qualquer configuração válida de bot/canal, e o recibo ignorava
`sender_chat`, o tipo/username do chat e `author_signature`. Os testes conseguiram
confirmar recibos sintéticos com remetente incompatível. Essas lacunas foram
corrigidas; isso não demonstra qual delas, se alguma, ocorreu na operação real.

## Comparação dos fluxos

| Aspecto | Teste técnico anterior | Publicação assistida |
| --- | --- | --- |
| Operação | `sendMessage` | `sendMessage` |
| Conteúdo enviado à operação | `chat_id` e `text` fixo | `chat_id` e `text` da prévia exata |
| Pré-verificação | `getMe`, `getChat`, `getChatAdministrators` | `getMe`, `getChat`, `getChatMember` |
| Destino | Configuração técnica explícita e declaração de canal privado | Somente o ID oficial e username público oficiais |
| Autoridade | Uma mensagem técnica, confirmação específica | Conferência humana recente, aprovação da prévia e reserva de consumo único |
| Recepção | Conferência de message ID e chat ID | Conferência de destino, remetente opcional, texto, assinatura e persistência do resultado |

O teste técnico não é uma alternativa para publicar promoções. Sua declaração
de canal privado pertence à homologação anterior; o assistido continua exigindo
canal público, próprio e cadastrado no programa de afiliados. As configurações
nunca são lidas do `.env` pelo assistido.

Os dois fluxos não enviam parâmetros `send_as`, `sender_chat`, `author_signature`,
nome ou avatar a `sendMessage`. Esses campos de autoria são metadados de retorno,
não controles de aparência desta operação. A documentação descreve `chat` como
destino, `sender_chat` como remetente em nome de um chat e `author_signature`
como assinatura opcional. `from` pode estar ausente em mensagens de canais.
[Bot API: Message](https://core.telegram.org/bots/api#message),
[sendMessage](https://core.telegram.org/bots/api#sendmessage).

## Proteções implementadas

`app/identidade_telegram.py` concentra a política pública e a validação pura do
recibo. O assistido verifica a identidade oficial ao salvar configuração,
conferir, revalidar a autorização e entrar no transporte. Os três métodos de
pré-verificação continuam conferindo bot, canal público e permissão de postagem.
Não existem exceções por flag, variável de ambiente ou nome visual.

O transporte comercial legado também bloqueia destinos diferentes e tokens cujo
prefixo não pertence ao ID do bot oficial; o prefixo isolado não comprova um
token válido. A autenticação continua sendo responsabilidade do Telegram. Não
foram adicionadas consultas a esse transporte, nem liberada sua política
comercial automatizada. Seus recibos passam pelo mesmo validador.

No recibo, `message_id` precisa ser inteiro positivo; `chat.id` precisa ser o ID
oficial e `chat.type=channel`. Se um username vier no recibo, precisa corresponder
ao oficial; sua ausência é permitida pelo contrato da API, pois a pré-verificação
assistida já exige o username público. Se `sender_chat` estiver presente, seu ID,
tipo e username informado também precisam corresponder ao canal. Se `from`
estiver presente, precisa identificar o bot oficial. Valores nulos ou tipos
inválidos em campos presentes não são tratados como ausência legítima.

A assinatura opcional precisa ser texto limitado a 4096 caracteres por política
local conservadora. Seu conteúdo não é comparado ao título nem persistido:
guarda-se somente se o campo veio no recibo. Sua presença não prova erro de
destino, comissão ou foto correta. IDs, assinaturas ou remetentes ausentes nunca
são inventados. O recibo sanitizado distingue o ID do destino do ID do remetente.

Uma divergência depois do POST deixa a tentativa `INCERTA`, preserva as referências
públicas de mensagem/chat quando válidas e bloqueia outro envio. Um HTTP 200 não
autoriza repetir. `ENVIANDO` e `CONFIRMADA` continuam bloqueando repetição após
reinício, inclusive em DELETE e WAL. Recibos antigos permanecem legíveis e não
são reescritos, reaprovados ou migrados para outro canal. Corrigir a configuração
nunca libera o anúncio já enviado. Não existe reenvio, exclusão, edição remota ou
desbloqueio automático para corrigir aparência.

## Conferência necessária no aplicativo Telegram

1. Abra o canal oficial pelo `@achadinhosclubr`, confira o título e a foto oficial.
   Diferencie o canal de um grupo de discussão, conversa com o bot ou outro canal
   de nome semelhante. Nomes, iniciais e foto não substituem o ID numérico.
2. Em **Editar canal / Administradores**, confira `@DrizvBot` e **Postar mensagens**.
3. Para manter a apresentação do canal, desative **Mostrar perfis dos autores**
   (**Show Authors' Profiles**) e **Assinar mensagens** (**Sign Messages**).
   Os nomes/menus podem variar por cliente. O Telegram documenta que habilitar
   ambas permite apresentação com perfis de autores/outros canais.
   [Super Channels — documentação oficial](https://telegram.org/blog/superchannels-star-reactions-subscriptions#super-channels).
4. Confira manualmente se a publicação comercial anterior está dentro desse
   canal. Se possível, compare no Telegram Desktop e no celular. Divergência
   apenas de um cliente é indício de exibição local, não confirmação de cache.
   Não apagar nem reenviar a publicação para testar essa hipótese.
5. Reabra o terminal assistido com o **mesmo diretório de revisão**. `previa ID`
   mostra estado e, para novos recibos, IDs de mensagem, destino e remetente e
   presença de assinatura, sem nomes pessoais ou respostas brutas. Não pede
   token nem consulta Telegram. Campos antigos ausentes continuam desconhecidos.
6. Se os dados públicos cadastrados divergirem, use `conferir ID` em candidato
   ainda não consumido, escolha `EDITAR`, corrija cada campo e confirme os dados
   oficiais. Isso exige novamente todas as conferências e a prévia individual.
   Não usar o anúncio já publicado para refazer um teste.

A API não oferece nesta operação um parâmetro para impor foto ou selecionar
arbitrariamente um remetente. A configuração de autoria e a foto precisam ser
ajustadas no aplicativo pelo proprietário. Esta alteração de código não muda
automaticamente o canal, o bot nem as mensagens anteriores. A aparência final
não foi homologada nesta rodada: qualquer nova operação exige autorização.

## Testes offline

As regressões usam a barreira existente antes dos imports: rede e arquivos de
segredos proibidos, SQLite exclusivamente temporário e HTTP simulado. Abrangem
destino/bot incorretos, recibos divergentes, campos opcionais, assinaturas sem
vazamento, parâmetros exatos de `sendMessage`, configurações antigas, correção
do formulário, concorrência/consumo único existentes e reinício DELETE/WAL.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p 'test_*assistida.py' -b
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p 'test_*telegram*.py' -b
.\.venv\Scripts\python.exe -X utf8 -X faulthandler -B -m unittest discover -s tests -p 'test_*.py' -b
git diff --check
```

Nenhum desses comandos executa o script de publicação real. Não faça commit ou
push antes da revisão local. As alterações anteriores foram preservadas.

## Validação final — 18/11/2026

- **991 testes offline aprovados**, em 447,814 segundos: 968 anteriores e 23
  regressões novas de identidade, recibos, configurações antigas e não reenvio.
- Após a interrupção anterior, foram reexecutados e aprovados os 23 testes
  novos e os 18 testes do fluxo operacional legado.
- O erro da primeira execução completa foi corrigido preservando `RuntimeError`
  no helper legado; o bloqueio de destino oficial não foi removido.
- `git diff --check` sem erros; os 12 arquivos desta correção também foram
  verificados, incluindo os novos, preservando CRLF onde já existia.
- Nenhum envio real, acesso a credenciais ou base operacional, commit ou push.

A parte de código está validada nos cenários offline. A origem do avatar da
mensagem real anterior continua **não determinada**, pois seu recibo real não
foi consultado e a identidade ao tocar no avatar ainda não foi conferida pelo
usuário. A configuração visual do aplicativo precisa ser verificada conforme
o procedimento acima; não se declara a aparência real homologada só pelos testes.
