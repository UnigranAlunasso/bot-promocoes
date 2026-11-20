# Callback OAuth estático — preparação offline

## Escopo, referência e identidade preservada

Referência de segurança: [RFC 9700 — OAuth 2.0 Security Best Current Practice](https://www.rfc-editor.org/rfc/rfc9700).
Esta rodada não acessou a RFC ou qualquer serviço pela rede. Aplica, de forma
limitada ao callback e ao cliente existente, os princípios de evitar vazamento
por Referer/histórico, impedir redirecionamento aberto, preservar PKCE S256 e
state, limitar conteúdo ativo e conferir rigorosamente o retorno. Não é uma
declaração de conformidade integral com a RFC ou auditoria do provedor.

`public` tinha somente `index.html`, um template Firebase de boas-vindas/SDKs.
Não foi encontrada outra funcionalidade ligada a ele nos módulos e documentos
locais. Não havia formulário, aplicação comercial, API ou troca de tokens na
página. Foi substituído por callback estático da **Achadinhos Club**, responsivo
e em português. A revisão não comprova uso de uma versão diferente já publicada.

O projeto público continua `bot-promocoes-16589`, a raiz de Hosting continua
`public`, e o rewrite existente continua `/index.html`, sem redirects. O endereço
cadastrado informado permanece `https://bot-promocoes-16589.web.app`. Nada foi
alterado no DevCenter, `.firebaserc`, credenciais, bancos ou journals reais.

## Página e cabeçalhos

A página não usa JavaScript, SDKs, analytics, formulários, links, imagens, fontes
externas, cookies próprios ou armazenamento local. Não lê, valida, apresenta ou
encaminha parâmetros. Não declara sucesso OAuth: a validação cabe à CLI PKCE.
A URL completa permanece na barra para o usuário copiar ao prompt mascarado da
**mesma execução**. Sem script, não há limpeza automática nem redirecionamento.

`firebase.json` aplica uma única regra `source: "**"` às respostas deste site:

| Cabeçalho | Política |
| --- | --- |
| Content-Security-Policy | default/script/connect/img/font/object/frame/worker/media/manifest/base/form bloqueados; frame-ancestors 'none'; somente CSS pelo hash SHA-256; style-src-attr 'none' |
| Referrer-Policy | no-referrer |
| Cache-Control | no-store |
| X-Content-Type-Options | nosniff |
| X-Frame-Options | DENY |
| Permissions-Policy | camera, microphone, geolocation, payment, usb, display-capture, fullscreen, accelerometer, gyroscope, magnetometer e clipboard-read/write desabilitados |

Não há `unsafe-inline`, `unsafe-eval`, host liberado ou endpoint de relatório
CSP que receba a URL. O CSS está numa única linha dentro de `<style>` para evitar
diferenças de hash por LF/CRLF. Mudanças nesse CSS exigem recalcular o hash da CSP
e executar os testes antes de publicar. O hash não é segredo. A proibição de
clipboard é para APIs da página; não impede copiar a barra de endereço pela UI
do navegador. Permissions-Policy depende do suporte de cada navegador.

## Auditoria das correções anteriores

Caminhos examinados em `oauth_mercadolivre.py`, `trocar_token.py`,
`credenciais_oauth.py` e `tokens_radar.py`:

- `main(--config)` encaminha o mesmo caminho absoluto até autorização/troca;
  parsing inválido não ecoa argumentos, e a omissão preserva o padrão antigo.
  Nenhuma leitura do armazenamento real foi feita nesta revisão.
- A criação da autorização captura o digest da configuração sob lock. A troca
  relê sob o mesmo lock e rejeita alteração durante a navegação antes do POST.
  Nova regressão confirma que a edição é preservada e nenhum POST é iniciado.
- `substituir_atomico` aplica proteção ao temporário, flush/fsync ao arquivo,
  verifica o snapshot anterior, faz replace e sincroniza o pai em POSIX. O mesmo
  helper cobre journal, candidato e credenciais. A reserva deve concluir essa
  sequência antes do transporte. A remoção final do candidato sincroniza o pai.
  Nova regressão verifica a ordem desses checkpoints no fluxo completo simulado.
- Falha depois do replace não é interpretada como ausência de gravação. O novo
  arquivo pode já estar visível; a exceção é sanitizada e o fluxo não restaura
  credenciais antigas. Falhas posteriores ao POST preservam candidato/pendência
  para reconciliação; não provocam retry automático.
- A confirmação final do journal antecede a remoção do candidato. Se uma gravação
  explicativa falhar, a reserva anterior já sincronizada continua a barreira.
  Múltiplos arquivos não formam uma transação com o servidor OAuth.
- Lock entre processos e releitura da geração evitam renovações concorrentes
  entre os participantes que usam o mesmo armazenamento. O provedor não exporta
  tokens ao ambiente, não renova em resposta a 403 e não desbloqueia o radar.

Não foi reproduzida nova regressão nesses caminhos; não houve alteração de
produção em Python nesta rodada. Isso não amplia as garantias do armazenamento:

- O compare-before-replace não é CAS contra um editor externo que ignore o
  lock e altere o arquivo exatamente entre conferência e replace. Operar numa
  pasta privada, sem edição/renomeação concorrente e com todos os renovadores
  usando o mesmo lock. O lock não é uma barreira contra invasão da conta local.
- Caminhos/nomes e diretório pai precisam ser confiáveis. Não usar NFS, pastas
  públicas/compartilhadas, sincronizadores ou cópias independentes do Refresh
  Token. Não foi acrescentada uma nova arquitetura de armazenamento.
- Windows conserva o mecanismo anterior; não recebe uma garantia nova de fsync
  de diretório. POSIX foi simulado neste PC Windows; falta homologação nativa do
  filesystem Linux da VPS. Hardware precisa honrar os flushes.
- O journal preserva referências utilizadas, mas não é um histórico completo de
  eventos. Timeout/rotação remota incerta não podem ser resolvidos pelo callback.

## Condições para autorizar um deploy supervisionado futuro

Nada abaixo foi executado. A autorização de deploy precisa ser **separada** da
autorização OAuth, de coleta, de reconciliação e de publicação.

1. Revisar o diff de `public/index.html` e `firebase.json`, os testes e o hash CSS.
   Conferir que a pasta a publicar contém somente os arquivos públicos revisados
   (atualmente `public/index.html`), sem cópias extras, links para outros arquivos
   ou artefatos privados, inclusive arquivos ignorados pelo Git.
   Confirmar privadamente que a página não ganhou outra responsabilidade remota.
2. O usuário confirma conta/projeto Firebase corretos e permissão de Hosting.
   Não compartilhar login/token CLI, não exportar sessões e não usar Codex para
   ler credenciais. Se a CLI não estiver instalada, sua instalação/autenticação
   precisa ser autorizada à parte; não executar `npx` ou instalação automática.
3. Identificar uma release/artefato anterior **seguro**, pronto para rollback.
   Preservar somente código e configuração pública com SHA-256: `public`,
   `firebase.json` e `.firebaserc`. Não incluir `.env`, journals ou dados reais.
   O template antigo com SDKs não é um callback seguro para retomar OAuth.
4. Manter novas autorizações/coletas suspensas durante deploy e validação.
   Usar somente `--only hosting`, sem funções, regras de banco ou DevCenter.

Comando futuro, após liberação específica, partindo da raiz correta:

```powershell
Set-Location -LiteralPath 'C:\Users\hugok\Downloads\BOT PROMOÇÕES'
firebase deploy --only hosting --project bot-promocoes-16589
```

O comando usa a sessão privada da CLI do usuário e modifica o Hosting remoto.
Não foi executado, não há sessão acessada e não foi instalado agendamento.

## Verificação publicada — somente depois de autorizar HTTP público

Usar **exclusivamente** códigos e estados fictícios. Nunca usar URL de retorno
real com curl, DevTools exportado, scripts de suporte ou gravação de terminal.
O teste abaixo é um GET ao Hosting, sem seguir redirects, sem token ou API ML:

```powershell
curl.exe --silent --show-error --max-time 15 --proto '=https' --dump-header - --output NUL 'https://bot-promocoes-16589.web.app/?code=CODIGO_FICTICIO_SEM_VALIDADE&state=ESTADO_FICTICIO_SEM_VALIDADE'
```

1. Exigir HTTP 200, Content-Type de HTML e os seis cabeçalhos acima, com valores
   compatíveis com o arquivo local. Comparar o hash CSP exato. Não aceitar
   Location/Refresh, Set-Cookie inesperado ou cabeçalhos conflitantes; parar para
   análise. Verificar também `/index.html` e, se usado, o caminho de rewrite, com
   parâmetros sempre fictícios. Não seguir redirect automaticamente.
2. Em navegador confiável e com dados fictícios, confirmar marca, responsividade,
   leitura com JavaScript desabilitado e estilos sem erro CSP. A URL na barra
   deve preservar exatamente os parâmetros fictícios, sem exibi-los no corpo.
3. Conferir Network/console sem exportar HAR: nenhum SDK, fonte, imagem externa,
   analytics, script, formulário ou redirecionamento originado pela página.
   Extensões, favicon heurístico e tráfego do próprio navegador não são controlados
   pelo HTML. Inspecionar separadamente qualquer requisição inesperada.
4. Confirmar que a versão publicada corresponde à revisada. Não inferir isso
   apenas do sucesso do deploy ou do código local. Cookies, caches ou service
   workers antigos do mesmo domínio precisam de avaliação privada pelo usuário;
   a página sem JS não pode limpá-los. Preferir sessão de teste limpa/confiável.
5. Registrar apenas status HTTP, versão pública, hashes e resultado das
   verificações. Não arquivar URL real, code/state, tokens ou headers privados.

Só depois dessas verificações considerar uma autorização **nova e específica**
para PKCE real, conforme `preparacao_reautorizacao_pkce.md`. Deploy e teste
fictício não autorizam POST OAuth, refresh, desbloqueio ou coleta.

## Rollback supervisionado

Se qualquer verificação falhar, suspender OAuth e não repetir códigos. Não
modificar credenciais ou journals para compensar problema de Hosting.

Revisar e restaurar um artefato local anterior aprovado, contendo apenas os
arquivos públicos de Hosting, com hashes conferidos e políticas de segurança.
Na pasta desse artefato executar, **com nova liberação para rollback remoto**:

```powershell
Set-Location -LiteralPath 'C:\CAMINHO_DO_ARTEFATO_APROVADO'
firebase deploy --only hosting --project bot-promocoes-16589
```

Validar de novo cabeçalhos e parâmetros fictícios. Não usar comandos de Git que
descartem alterações locais. Não restaurar banco/journal/token antigo: rollback
do site não desfaz rotação remota nem reconcilia o radar. Sem artefato seguro,
manter reautorização suspensa até corrigir o callback; não retornar ao template
com SDKs como condição de retomada OAuth.

## Riscos residuais e alcance da homologação

`no-store` não apaga histórico, barra, sessão restaurada, clipboard, screenshots
ou sincronização do navegador. Essa exposição residual é deliberada ao manter
o retorno na barra para conclusão manual. Copiar só para o prompt mascarado da
mesma execução; depois fechar a aba e limpar clipboard/histórico conforme
política privada do usuário. Não apresentar a URL a extensões ou terceiros.

TLS/Hosting/CDN/proxies podem receber a URL com query e manter registros próprios.
HTML e cabeçalhos não impedem logging de infraestrutura, interceptação local,
extensões ou código injetado por terceiros fora dos arquivos auditados. A
configuração/retensão desses registros não foi acessada nem atestada. Corrigir
políticas de acesso/retenção em etapa autorizada, sem coletar callbacks reais
em ferramentas de diagnóstico. A confiança no domínio e na conta Firebase
continua requisito, e a validação efetiva depende dos cabeçalhos publicados.

## Validação offline

`tests/test_callback_oauth.py`: 12 testes de HTML estático, ausência de recursos,
armazenamento/execução/encaminhamento, layout, identidade e headers, incluindo
hash CSS e ausência de redirects. `test_oauth_preparacao.py`: dois testes extras
para edição entre autorização/retorno e ordem dos checkpoints duráveis; são
16 testes nesse arquivo. Mocks e temporários apenas. Esses testes não substituem
um navegador real, inspeção remota de headers ou ensaio físico Linux.

Resultado desta rodada: **1.201 testes na suíte completa**, sem falhas ou testes
ignorados, em 422,772 segundos. São os 1.187 anteriores mais **14 novos** (12 de
callback e dois de auditoria OAuth). Os 28 testes direcionados também passaram
(12 do callback e 16 da preparação OAuth). Comando executado apenas offline:

```powershell
.\.venv\Scripts\python.exe -X utf8 -X faulthandler -B -m unittest discover -s tests -p 'test_*.py' -b
git diff --check
```

`git diff --check` e checagens separadas dos arquivos novos passaram. Não houve
requisição externa, acesso a credenciais/armazenamento operacional, deploy,
reautorização, desbloqueio, coleta, publicação, commit ou push. As alterações
anteriores permanecem locais e preservadas. Estado: preparado para revisão e
autorização específica de deploy do Hosting, sem homologação da versão remota.
