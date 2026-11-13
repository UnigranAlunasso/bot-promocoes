# Auditoria local de componentes não confidenciais

## Situação: parcial, não encerrada

Inventário inicial: 135 arquivos permitidos (95 módulos em app/, 32 arquivos Python
em tests/, 8 documentos). Os 127 arquivos Python passaram por parsing AST, sem
importar ou executar a aplicação. Foram levantados imports, funções, tamanho e
chamadas no corpo do módulo, inclusive dentro de guardas; essa varredura não é
uma revisão semântica integral nem prova ausência de efeitos no import.

Também foram inspecionados requirements.txt e .gitignore; o utilitário de correção
na raiz foi identificado e teve trechos lidos, não executados. Não foram lidos
arquivos de segredos, dados, logs privados, backups, perfis ou artefatos OAuth.
A existência de um arquivo Python não autoriza sua execução: scripts app/testar_*
são entradas manuais, não a suíte offline em tests/.

A tabela final identifica exatamente os arquivos que ainda exigem revisão
integral. Mesmo os marcados como leitura dirigida tiveram trechos/contratos
avaliados, e não uma certificação de todas as linhas. Não se declara concluída
a auditoria de segurança de todo o projeto. Os testes completos são regressão,
não homologação dos serviços reais nem cobertura total desses módulos.

## Fluxo existente e evidência disponível

- O perfil protegido de coleta reutiliza executar_radar e normaliza ofertas com
  preço observado, produto, item e vendedor. Por relato do usuário, catálogo e
  vendedores foram homologados; esta auditoria não refez nem comprovou chamadas.
- ofertas_catalogo.py contém triagem e comparação
  conservadora. validacao_comercial.obter_evidencias_confiaveis retorna None:
  publicação comercial continua bloqueada sem fonte independente.
- persistencia_observacoes abre somente armazenamento dedicado sob temporários.
  Não é uma configuração de persistência operacional. historico_preco e
  detectar_queda_preco consultam offers e comparam observações sem o contrato
  atual de duas datas, 24 horas, mesma identidade e provas comerciais. Servem
  como análise legada, não devem comprovar desconto da nova revisão.
- FilaRevisao é sessão em memória, separada de fila_publicacao. Seu adaptador
  recebe ofertas já coletadas; o ensaio CLI só produz uma ficha fictícia. Não há
  entrada única ligando coleta autorizada, armazenamento durável e revisão.
- Fluxo operacional antigo: fila, revalidação, afiliado, mensagem, confirmação
  específica, reserva, envio e registro. tests/test_ciclo_completo.py o exercita
  com provedores falsos; a triagem permanece obrigatória.
- O teste técnico Telegram foi homologado segundo o usuário. Isso não homologa
  publicação de promoções nem libera reservas comerciais. O publicador existente
  tem autorização específica, estados incertos e confirmação de recibo. Seu
  transporte operacional e logs ainda merecem revisão integral; o teste técnico
  isolado não é automaticamente o mesmo transporte.
- IA tem fallback Python e roteamento, demonstrados no ciclo sintético. Não há
  homologação real de Gemini/Groq demonstrada por esta auditoria.
- WhatsApp, coleta de grupos via navegador e Linux continuam fora de homologação.

## Prioridade: afiliado automático

Em app/afiliado.py, gerar_link_afiliado_automatico exige validar_fila, busca a linha
operacional e compara produto/item e melhor_item_id. requisitar_link_afiliado_no_edge
abre perfil separado com CDP, observa a chamada do gerador da interface e clica em
Compartilhar. A rota observada é /affiliate-program/api/v2/stripe/user/links.
Há também montar_js_gerar_afiliado, que contém um POST via fetch; não foi encontrada
chamada Python interna a essa função na busca dirigida. Não se deve reativá-la
como suposta API pública. A autorização/estabilidade dessa interface não foi
confirmada por documentação oficial nesta auditoria.

O gerador não é uma API pura independente: importa configuração e módulos
operacionais. Não deve ser importado pelo ensaio de revisão. Não foi executado
com navegador, conta ou link real. Os testes usam respostas fictícias; o relato
anterior do usuário comprova geração MANUAL na barra, não automação CDP estável.

links_afiliado valida formato, origem e identidade declarada; domínio meli.la e
etiqueta não comprovam comissão. homologar_afiliado distingue percurso declarado
social/produto, compatibilidade de IDs e ausência de prova independente. O perfil
social pode conter vários produtos. O cadastro operacional e o fluxo manual têm
contratos diferentes e não devem trocar seus resultados como autorizações.

Integração mínima implementada nesta rodada: anexar_link_declarado na revisão
reutiliza avaliar_link_manual. Guarda somente o link curto validado, origem de
declaração, estado e códigos. Não chama gerador, não lê configuração, não grava
banco e não promove a evidência. Um link novo invalida a decisão anterior e
alterações na ficha descartam seu vínculo. Ainda não existe prompt de link no
ensaio CLI; a integração é uma API local testada. Não há geração automática
habilitada pela revisão, nem promessa de atribuição ou comissão.

## Defeito reproduzido e corrigido

A exceção de automação em afiliado.py interpolava texto livre do erro no resultado.
Um navegador falso lançou uma mensagem fictícia representando dado confidencial,
e o teste comprovou sua exposição. Agora o retorno usa somente
o código automacao_afiliado_falhou. Não foram alterados sucesso,
validações comerciais, mecanismo de geração ou política de publicação.

## Outros achados confirmados / pendências

- O .gitignore cobria os bancos principais, mas não seus arquivos WAL/SHM/journal.
  A lacuna foi demonstrada com git check-ignore sobre nomes fictícios e corrigida
  para os sufixos db, sqlite e sqlite3. Não houve acesso a nenhum banco real.
- llm_router.py e llm_router_multi_ia.py são idênticos por SHA-256; também são
  idênticos llm_router_contextual.py e llm_router_com_groq.py. Não houve exclusão:
  uso manual externo e diferenças entre as duas famílias ainda precisam ser
  revisados antes de escolher uma implementação única.
- main.py é um diagnóstico de configuração, não o ponto de entrada do pipeline.
  orquestrador tem loops de radar/processamento e pode renovar OAuth; não serve
  para ensaio offline e não integra a fila manual em memória.
- Vários módulos antigos carregam dotenv no import (incluindo afiliado,
  publicador_telegram, llm_router e buscar_produtos). Nunca importá-los fora de
  barreiras de teste ou ambiente operacional explicitamente autorizado.
- buscar_produtos imprime corpo de erro; mercadolivre e scripts antigos precisam
  de revisão específica de sanitização. Não foram executados ou liberados.
- A primeira rodada identificou descrição livre de erro e proxy herdável no
  transporte Telegram. A rodada SQLite/OAuth/Telegram abaixo reproduziu e
  corrigiu esses problemas sem habilitar publicações.
- Não foi feita auditoria de vulnerabilidades de dependências nem certificação
  de compatibilidade Linux; requirements fixado não fornece essa garantia.

## Plano em grupos pequenos

CRÍTICO para o próximo MVP de revisão:
1. Definir fonte/transportador de geração permitido à conta; só depois extrair
   a geração do acoplamento com a fila comercial, preservando validações e
   mantendo o publicador intocado. Primeiro provar o contrato com mocks.
2. Entrada local para ofertas coletadas e persistência dedicada da revisão,
   com cópia da ficha aprovada, decisões e vínculos, antes de revisar ofertas
   reais entre reinícios. Não reutilizar banco operacional nesta preparação.
3. Revisão integral dos transportes antes de qualquer publicação, incluindo
   erro sanitizado, proxies, redirects, recibo e resultado incerto. Publicação
   depende ainda de autorização e revisão das regras do programa/canal.

IMPORTANTE:
4. Unificar seleção de entrypoints e documentar quais app/testar_* são operacionais.
5. Completar revisão semântica dos arquivos listados abaixo, com ênfase em logs,
   imports, caminhos e dados legados; vincular achados a regressões concretas.
6. Consolidar roteadores de IA somente após provar equivalência dos contratos;
   nenhum texto de anúncio observado deve ganhar desconto inventado.

MELHORIA FUTURA:
7. Painel remoto autenticado, múltiplos canais e implantação Linux, sem alterar
   o caráter declarado das conferências humanas.

## Rodada seguinte — SQLite, OAuth, Telegram e importações legadas

Situação global continua parcial. REVISÃO INTEGRAL significa leitura semântica
do arquivo e dos caminhos relevantes, não certificação de ausência de bugs,
homologação real ou revisão integral de todas as dependências transitivas.

### Arquivos examinados integralmente

- caminhos.py: resolução de origem absoluta e validação de main/anexos/TEMP.
- migrar_publicacao.py: CLI, backup consistente inclusive WAL, identidade,
  pré-verificação, BEGIN IMMEDIATE, validações na mesma conexão, COMMIT e rollback.
  Reutiliza segurança_publicacao, cuja revisão integral permanece pendente.
- expressoes_sqlite.py: classificação de CHECK/defaults/índices e snapshot antes
  do integrity_check; rejeita estruturas desconhecidas sem tentar avaliá-las.
  Os parsers auxiliares ainda precisam da revisão integral registrada na tabela.
- persistencia_observacoes.py: identidade completa, graus separados, replay,
  histórico anterior à captura e contexto temporário; não habilita persistência
  operacional. Não autentica provas recebidas: é fronteira de chamador confiável.
- credenciais_oauth.py: permissões de arquivos, lock compartilhado, parsing,
  preservação dos demais bytes, journal antes de POST, recuperação, validação
  de rotação e expiração, gzip limitado e diagnósticos fechados.
- renovar_token.py: wrappers, três resultados da verificação e CLI explícita.
- trocar_token.py: state/code únicos, origem/porta/caminho/query do redirect,
  PKCE, lock e conjunto de credenciais antes da troca. A referência circular
  de CLI é um import local, não reinicia OAuth automaticamente.
- oauth_mercadolivre.py: geração PKCE/state em memória, navegador apenas na
  chamada explícita, prompt protegido e vínculo à configuração inicial.
- publicador_telegram.py: consultas, travas, confirmação específica, reserva,
  revalidação, transporte, recibo, estados incertos e métricas secundárias.
- main.py, mercadolivre.py e buscar_produtos.py: entradas legadas de diagnóstico;
  não são o pipeline de revisão. Os dois últimos continuam exigindo correção de
  configuração no import, corpos/erros livres e parsing antes de novo uso real.

### Revisão parcial adicional

seguranca_publicacao.py: caminho de migração com transação externa, pré-verificação
e validação final. Não foram lidas integralmente suas aproximadamente 3.800 linhas.
Foram examinados fixtures/cenários de test_migracao_atomicidade,
test_publicacao_operacional, test_scripts_manuais_isolados e test_oauth_seguranca;
execução desses testes não muda sua classificação para revisão integral.

### Correções reproduzidas offline

1. criar_backup_sqlite aceitava conexão do chamador em transação e chegava à API
   backup, que não deve ser chamada com trabalho de escrita pendente na origem.
   O teste interceptou essa entrada, sem iniciar uma possível espera infinita.
   Agora rejeita QUALQUER transação pendente antes de criar o destino. O chamador
   precisa encerrá-la explicitamente; nenhuma confirmação, rollback ou fechamento
   de sua conexão é feito pelo helper. Trabalho alheio preservado em DELETE/WAL.
2. O transporte Telegram aceitava corpo ok=true sem exigir HTTP externo 200 e
   podia propagar texto livre de erro/JSON/rede. Agora confere o status externo,
   usa erros fechados com contexto suprimido, não ecoa description e desabilita
   proxy de ambiente e redirects explicitamente. Um POST, sem retry.
3. Logs convencionais são suprimidos durante transporte/parsing e seu nível
   anterior é restaurado em finally. A supressão é global ao processo durante
   essa chamada; não é um filtro para execução concorrente não cooperativa.
4. main.py carregava configuração e imprimia Redirect URI no import. Agora só
   executa diagnóstico quando chamado explicitamente e imprime apenas presença.

### Riscos e limitações restantes

- SQLite: os testes cobrem rollback antes do COMMIT, mas falha de confirmação
  após possível efeito continua exigindo inspeção/reconciliação. Esta rodada
  não promete rollback de um commit já efetivado. Parsers, triggers e contratos
  têm regressões, mas sua revisão semântica integral ainda não foi concluída.
- Backup: destino é verificado antes da abertura, sem reserva exclusiva contra
  concorrência externa; esse cenário precisa de reprodução específica antes de
  uso concorrente. Não se afirma que um snapshot existente foi sobrescrito.
- OAuth: pendente/incerto ou recuperação disponível bloqueiam refresh; PKCE
  explícito pode substituir tentativa incerta quando não há recuperação, mantendo
  listas de referências usadas. Não existe reconciliação local automática.
- POSIX: substituir_atomico faz fsync do arquivo, mas não do diretório após
  replace. A durabilidade da entrada em queda de energia Linux não foi comprovada;
  corrigir/testar antes de alegar essa garantia na VPS. Nenhum artefato real foi
  inspecionado e nenhum estado OAuth real foi inferido.
- Telegram: resposta ainda é materializada pelo helper HTTPX sem teto específico
  de bytes. Endurecimento de streaming fica pendente. A aprovação manual de
  candidatos continua insuficiente para o publicador; critérios não mudaram.
- Legados: mercadolivre.py/buscar_produtos.py são reaproveitáveis como diagnósticos,
  mas não devem ser importados sem isolamento nem usados como transporte novo.

Próximo grupo: revisão integral de seguranca_publicacao.py, contratos_sqlite.py,
checks_publicacao.py, esquema_fila.py e triggers_publicacao.py; em seguida,
endurecimento dos dois diagnósticos legados e limite de resposta Telegram.
IA, grupos e WhatsApp não foram ampliados nesta rodada.

### Validação desta rodada

- 92 testes direcionados de auditoria inicial, atomicidade, publicação, ciclo e
  scripts isolados passaram; os 8 novos testes de contrato passaram na versão final.
- 18 testes de segurança de migração/publicação passaram após completar dois
  fixtures com status_code=200. A primeira suíte completa falhou nesses fixtures,
  que antes representavam só JSON e não uma resposta HTTP completa. Nenhuma
  exigência de produção foi relaxada para fazê-los passar.
- Reexecução completa final: 774 testes aprovados (766 anteriores + 8 novos).
- git diff --check aprovado. Não houve operação externa ou acesso a dados reais.
- Arquivos modificados nesta rodada: app/main.py, app/migrar_publicacao.py,
  app/publicador_telegram.py, tests/test_migracao_seguranca_publicacao.py e este
  relatório. Novo: tests/test_auditoria_sqlite_telegram.py. Melhorias anteriores
  de afiliados, revisão humana e segurança permanecem locais.
- Cobertura acumulada da tabela: 13 REVISÃO INTEGRAL, 30 REVISÃO PARCIAL,
  97 PENDENTE. O total de 140 inclui os 135 itens iniciais, o relatório,
  o novo teste e os três arquivos de raiz anteriormente identificados.

## Rodada crítica — segurança SQLite e publicação

### Cobertura semântica efetiva

REVISÃO INTEGRAL nesta rodada, sem presumir revisão das dependências transitivas:

- app/seguranca_publicacao.py: configuração e abertura de conexões; diagnóstico
  referencial; tabela versus VIEW e metadados; índices e inconsistências; classe
  BloqueioPublicacao e seus helpers; aplicar_migracao_publicacao, pré-verificação,
  garantir_tabelas_seguranca/garantir_seguranca_operacional; auditoria comum e
  técnica isolada; hashes e confirmação humana; validação de status, mensagem,
  links, prova de afiliado e destinos; consulta de duplicatas/limite; reserva,
  início, autorização final, cancelamento, incerteza, confirmação, reconciliações,
  wrapper registrar_envio_confirmado, validar_publicacao_real e entrada de teste.
  Foram examinados todos os blocos do módulo, incluindo DDL e backfill, e não
  somente as funções tocadas pela correção.
- app/contratos_sqlite.py: todos os perfis de colunas, nulabilidade e defaults;
  afinidades, valores efetivamente armazenados, rowid/PK gerada, collations,
  políticas ON CONFLICT, unicidade, relações obrigatórias/opcionais, tabelas
  legadas e wrappers de validação. Não cria tabelas nem corrige dados.
- app/esquema_fila.py: identificadores ASCII, alias de rowid, exceção PK DESC,
  collation obtida por EXPLAIN, unicidades adicionais e índice item/data completo.

REVISÃO PARCIAL: tests/test_triagem_operacional.py, com foco no fixture do ciclo,
  reserva, revalidação, contexto aprovado, bloqueio antes de transporte e cinco
regressões acrescentadas. Os demais testes executados não foram promovidos a
revisão integral apenas pela execução.

PENDENTE neste grupo: app/checks_publicacao.py e app/triggers_publicacao.py.
Foram consideradas suas interfaces e regressões existentes, mas os respectivos
parsers e todos os caminhos não foram examinados semanticamente nesta rodada.
Não se declara a auditoria global concluída.

### Defeitos reproduzidos e correções

1. Após reservar, desligar PUBLICACAO_ATIVA, ligar MODO_SIMULACAO, revogar
   ML_TELEGRAM_AUTORIZADO ou trocar o destino autorizado não bloqueava novamente
   o início/autorização final. Os testes demonstraram a autorização indevida e
   tentativas no transporte falso. _validar_chaves_publicacao agora reutiliza as
   mesmas travas na reserva e no contexto reservado, antes do início e antes do
   transporte. A conformidade ML também é reconsultada. O ambiente consultado é
   o do processo atual; não se lê nem monitora .env. Antes do início, mantém
   reservada; após início, mantém enviando e nunca presume que nada foi enviado.
   Cancelamento e reconciliação continuam explícitos; não se libera nova tentativa.
2. A normalização para validar canal/destino era diferente da chave gravada no
   SQLite. O teste criou reservas adicionais com Telegram, espaços no canal e
   a mesma publicação/destino, apesar da reserva canônica já existente. Agora
   novas reservas/autorização exigem canal canônico e destino sem espaços nas
   bordas. Casos equivalentes no destino também são rejeitados. A regressão
   adicional demonstrou que um controle legado com alias também era ignorado por
   uma reserva canônica nova. Agora, dentro de BEGIN IMMEDIATE, a reserva procura
   identidades equivalentes antigas em controle_publicacao/publicacoes_enviadas
   e bloqueia para revisão manual. A comparação em Python trata também tabs e
   outros espaços reconhecidos pelo validador antigo. Não há UPDATE de
   normalização nem remoção: o teste preserva o registro legado literalmente.
3. validar_link_afiliado aceitava credenciais embutidas, porta incompatível,
   caractere de controle e caminho raiz. Agora reutiliza o validador estrutural
   puro de links_afiliado com a mesma lista de domínios configurada. Domínio
   válido continua sem comprovar atribuição, comissão ou identidade de anúncio.

### Atomicidade e limites da conclusão

- Migração valida estrutura/referências antes do DDL, revalida após criação e
  backfill e respeita a conexão/transação do chamador. O wrapper externo continua
  sendo responsável pelo único COMMIT quando gerenciar_transacao=False.
- Reserva usa BEGIN IMMEDIATE, índices de unicidade, token não persistido em
  claro e confirmação ligada a mensagem/canal/destino. A elegibilidade comercial
  é novamente conferida na transação e no envio. Declaração da revisão manual
  continua sem satisfazer essa fonte independente de fatos comerciais.
- Confirmar publicação grava histórico, status e auditoria na mesma transação.
  Não revalidar fatos comerciais depois de um envio é intencional: expiração
  posterior não pode apagar um recibo nem provocar reenvio. Estado incerto e
  interrupções ficam bloqueados até reconciliação explícita.
- A contagem de reservas é consultada sob bloqueio de escrita; parâmetros de
  valores são vinculados. SQL dinâmico usa nomes internos fixos ou identificadores
  escapados, não dados comerciais interpolados em instruções.
- Falha de COMMIT pode ter resultado incerto. Não se presume que rollback desfez
  uma confirmação já efetivada; reserva/enviando/incerta/confirmada persistidos
  devem ser reconciliados, e não transformados automaticamente em nova tentativa.

Riscos/pontos ainda abertos, sem correção silenciosa:

- A prova legada de afiliado ainda possui parser próprio de origem e procura o
  link na mensagem por substring. O novo validador estrutural não substitui essa
  análise inteira. Reproduzir seletores ambíguos e links com sufixos antes de
  consolidar os contratos com links_afiliado; não presumir prova de comissão.
- A consulta de prova fecha sua conexão no caminho normal, mas não usa finally
  para fechamento em erro SQLite. Pode reter recurso até coleta de lixo; é
  pendência de tratamento de erro, não autorização de publicação.
- A autorização de baixo nível em enviando é uma consulta repetível. O fluxo
  atual chama o transporte uma vez e bloqueia resultados incertos; uso direto
  repetido desses helpers precisa de teste específico antes de alegar garantia
  universal de exatamente um envio. Não foi implementado mecanismo novo nesta
  rodada nem foi comprovado envio duplicado real.
- _referencias_declaradas confere origem/destino e dados, mas não é isoladamente
  uma validação completa de políticas ON DELETE/UPDATE. A análise das ações
  indiretas depende do validador de triggers, pendente de revisão integral.
- Erros operacionais que mencionem esquema devem ser tratados como diagnóstico,
  sem alegar compatibilidade de esquemas desconhecidos ou garantia contra código
  Python hostil. A segurança de CHECKs e triggers precisa da próxima rodada.

Próximo grupo: revisão integral de checks_publicacao.py e triggers_publicacao.py,
depois consolidação da prova de afiliado/fechamento em erro e os testes de helpers
de baixo nível. Nenhuma regra comercial foi flexibilizada e nenhum dado real foi
lido, migrado ou publicado.

### Validação da rodada crítica

- As falhas foram reproduzidas com provedores falsos, confirmação simulada e
  bancos temporários. A barreira existente bloqueia rede, arquivos operacionais,
  sessões e SQLite fora do diretório sintético antes dos imports da aplicação.
- 102 testes direcionados de triagem/publicação/afiliado passaram após os
  ajustes iniciais. A versão final da triagem passou com 23 testes, incluindo
  os cinco novos métodos de regressão desta rodada.
- Suíte completa intermediária: 778 aprovados. Após acrescentar o cenário de
  alias legado e seu bloqueio, a suíte completa final passou com 779 testes
  (774 anteriores + 5 novos). Nenhum resultado intermediário substitui esse final.
- git diff --check aprovado. Os únicos arquivos alterados nesta rodada são
  app/seguranca_publicacao.py, tests/test_triagem_operacional.py e este relatório.
  Os demais módulos revisados não precisaram de edição.
- Totais atuais, sem remover entradas: 140 arquivos, sendo 16 REVISÃO INTEGRAL,
  30 REVISÃO PARCIAL e 94 PENDENTE. Auditoria global continua parcial.

## Rodada de CHECKs e triggers — revisão semântica

### Revisão integral concluída nesta rodada

- app/checks_publicacao.py: tokenização completa e limites, comentários/aspas/
  identificadores ASCII SQLite, _negar e _juntar, todos os métodos de _Analisador,
  precedência e consumo integral em _expressao, remoção restrita de COLLATE BINARY,
  _extrair_checks, _validar_collation_estado e validar_checks_controle.
- app/triggers_publicacao.py: as quatro definições canônicas, tokenização e
  _logica, todos os métodos de _Analisador e o contrato completo de tabela/evento/
  colunas/WHEN/corpo; _conferir_colunas, fechamento transitivo das ações de FKs
  em _tabelas_alcancadas_por_escritas e validar_triggers_publicacao.

Não foram repetidas as revisões integrais de seguranca_publicacao.py,
contratos_sqlite.py ou esquema_fila.py. Seus contratos previamente examinados
foram considerados; dependências/fixtures foram lidos só para compreender
integração e isolamento. Nenhum módulo de afiliados foi alterado.

### Conclusões de comportamento

- CHECKs: reconhecem o vínculo estado/token/confirmacao, enum redundante e
  proteção efetiva de estado contra NULL. Hashes permanecem nullable nos estados
  terminais. OR 1, restrições excessivas, funções/colunas desconhecidas e SQL
  incompleto não são tratados como equivalentes. As simplificações booleanas
  admitidas preservam a lógica SQL com NULL dentro da gramática reconhecida.
- A comparação de estado exige BINARY efetiva, compilada por EXPLAIN, e a versão
  do esquema força a recompilação do diagnóstico. COLLATE desconhecida ou não
  BINARY na expressão é rejeitada. A validação não executa o SQL do catálogo.
- Triggers canônicos: são quatro guardas BEFORE INSERT/UPDATE. Guardam item/data
  obrigatórios da fila e nulidade/confirmação de reservas ativas. Não existem
  triggers canônicos DELETE; isso não é promessa de impedir toda exclusão por
  quem tem acesso direto ao arquivo SQLite.
- Homônimos, tabela/evento/condição/ação divergentes e ações extras são rejeitados.
  RAISE(ROLLBACK) não é equivalente a ABORT: um deles descartaria trabalho alheio.
  Triggers TEMP são rejeitados. Metadados indisponíveis/inesperados falham fechados.
- Triggers adicionais de INSERT/UPDATE/DELETE sobre tabelas gravadas ou alcançadas
  por CASCADE/SET NULL/SET DEFAULT, inclusive transitivamente, precisam ser outra
  instância comprovada da guarda canônica; não se executam para testar equivalência.
  Triggers em tabelas não alcançadas podem ser preservados e serão reavaliados
  quando o chamador informar outro conjunto de tabelas escritas.
- Ausência canônica é aceita no diagnóstico pré-migração para permitir criação
  normal, e rejeitada quando exigir_todos=True. Esses validadores são somente
  leitura e não fazem COMMIT, ROLLBACK, DDL ou reparos. Isolamento de esquema,
  transação e revalidação antes das escritas/commit pertencem aos chamadores.
- Duplicações são impedidas pelos contratos/índices únicos da fila e controle,
  além das transações e locks da aplicação. CHECKs e guardas de campos não são,
  isoladamente, uma implementação de deduplicação ou máquina de transições.

### SQL direto e aprovação manual: fronteira explícita

Não foi encontrado defeito novo comprovado nos dois módulos que exigisse edição.
Não se promete impedir SQL arbitrário de um administrador do banco. Quem pode
escrever diretamente pode inserir estados estruturalmente válidos; CHECKs não
autenticam o operador, não consultam estoque/histórico nem provam comissão.
O vínculo com fatos comerciais, mensagem/destino e confirmação individual continua
na camada Python. A segurança não deve ser descrita como autorização comercial
inteiramente implementada por triggers ou como proteção contra Python hostil.

Acrescentada uma regressão em tests/test_triagem_operacional.py: SQL com o estado
APROVADO_MANUALMENTE é rejeitado pelo CHECK. SQL com enviando e hashes fictícios
estruturalmente válidos é aceito, mas autorização/transporte são bloqueados pela
ausência do contexto aprovado em memória. O teste fornece evidências comerciais
fictícias válidas e confere esse motivo exato, evitando passar por erro anterior.
Não há HTTP, envio, alteração de histórico ou promoção de declaração a evidência.
Os testes de revisão manual já existentes continuam comprovando a mesma separação.

### Cobertura parcial e riscos remanescentes

tests/test_migracao_checks.py e tests/test_migracao_triggers.py receberam revisão
PARCIAL de fixtures e cenários de equivalência, NULL, metadados, bloqueio antes de
DDL, rollback e efeitos de FKs. Os dois arquivos foram executados integralmente,
mas isso não foi usado para promovê-los a revisão semântica integral.
tests/test_triagem_operacional.py e tests/test_revisao_manual.py continuam PARCIAIS.

Não foi identificado novo bloqueador nesses dois parsers. Permanecem as pendências
anteriores: prova legada de afiliado por substring (etapa separada, intocada aqui),
fechamento em erro dessa consulta, uso repetido de helpers de baixo nível, teto de
resposta Telegram e limitações de confirmação/durabilidade já documentadas.
Nenhuma publicação comercial foi autorizada por esta conclusão.

Próxima rodada recomendada: consumidores SQLite fila_publicacao.py, desempenho.py,
banco.py e cupom_hunter.py, seguindo o inventário. O risco de afiliados não deve
ser misturado silenciosamente à revisão desses consumidores.

### Validação final da rodada de CHECKs/triggers

- 108 testes direcionados existentes passaram (CHECKs, triggers, expressões,
  revisão manual e triagem). Após a nova regressão, os 24 testes de triagem
  operacional passaram. Há sobreposição entre esses grupos; não são somados.
- Suíte completa final: 780 testes aprovados (779 anteriores + 1 novo).
- git diff --check aprovado. Apenas tests/test_triagem_operacional.py e este
  relatório foram alterados nesta rodada; os dois módulos examinados permaneceram
  idênticos por SHA-256 ao inventário anterior. Nenhum módulo de afiliados mudou.
- O inventário mantém 140 entradas: 18 REVISÃO INTEGRAL, 32 REVISÃO PARCIAL,
  90 PENDENTE. Restam 122 entradas sem revisão integral, incluindo as parciais.
- Nenhuma requisição externa, leitura de segredo/dado operacional, publicação,
  commit ou push foi realizada. A auditoria global permanece parcial.

## Rodada da prova legada de afiliado — identidade e recursos

Escopo dirigido, sem repetir a revisão integral dos módulos SQLite. Não foram
lidos segredos, bancos operacionais, artefatos OAuth, backups ou logs privados.
Não houve chamadas reais, geração autenticada de links ou publicação.

Caminhos efetivamente examinados:

- seguranca_publicacao.validar_prova_afiliado_fila: leitura da prova, comparação
  dos IDs com a fila, origem, modo registrado, link e mensagem; chamadores
  validar_publicacao_real e _validar_publicacao_para_reserva; revalidações em
  reservar_publicacao, _validar_contexto_comercial_reservado,
  iniciar_envio_publicacao e validar_autorizacao_envio.
- processar_prontos.validar_afiliado: consulta, estado pronto_publicar, parser
  duplicado da origem e consumo por processar_item. Restante do módulo continua
  PARCIAL; buscar_metadados_titulo não recebeu correção de recursos nesta rodada.
- links_afiliado: leitura do arquivo e análise dirigida de url_https_segura,
  normalizar_ml_id, host_mercado_livre, classificar_url_ml,
  validar_origin_url_afiliado, validar_destino_afiliado e seus consumidores.
  Normalização, sanitização e resposta do gerador não receberam certificação
  semântica integral adicional. O arquivo permanece PARCIAL.
- tests/test_homologacao_afiliado.py: nova classe ProvaAfiliadoLegadaTest e
  conferência dos cenários manuais/operacionais relacionados; barreiras e
  fixtures de ciclo completo inspecionados antes da execução. O arquivo de
  testes continua PARCIAL quanto à revisão acumulada.
- publicador_telegram.enviar_para_telegram e enviar_wpp.enviar_mensagem_preparada:
  somente os pontos que consomem validar_autorizacao_envio, sem executar canais.

Defeitos confirmados por regressões sintéticas e corrigidos:

1. Em seguranca_publicacao, a busca de ITEM_ID dentro de pdp_filters era por
   substring. Em processar_prontos, a busca era ainda mais ampla, apenas o ID.
   Um Item ID com dígito extra ou dentro de texto arbitrário passava; o regex
   de produto também aceitava sufixos. wid correto não neutraliza um filtro
   contraditório. Os dois caminhos agora usam o validador central de origem:
   IDs completos, seletores únicos e consistentes, caminho reconhecido,
   HTTPS, origem permitida, ausência de credenciais e porta compatível.
2. A mensagem aceitava o link salvo como prefixo de outra URL. Exige agora o
   token completo separado por espaços/quebras de linha, conforme o texto
   operacional existente. Sufixos de caminho, query e fragmento são bloqueados.
   Formatação não reconhecida é rejeitada, não reinterpretada como prova.
3. Erros de cursor/execute/fetchone podiam deixar conexões abertas; mensagens
   propagavam texto livre da exceção SQLite. As conexões próprias usam closing
   desde a abertura, inclusive para exceções inesperadas, e consultas em
   mode=ro sem criar banco ausente. Erros SQLite têm diagnóstico fixo.
4. Alterar a prova depois da reserva ainda permitia iniciar o envio ou chamar
   o transporte simulado. A prova agora é revalidada no contexto reservado,
   na mesma conexão, antes dessas ações. Falhas preservam reservada/enviando;
   não liberam nova tentativa nem apagam histórico.

Consolidação mínima: processar_prontos mantém sua API de retorno, mas elimina
o parser duplicado e consulta a validação central no mesmo snapshot de leitura.
validar_prova_afiliado_fila aceita opcionalmente conexao: valida sua identidade
e não confirma, desfaz nem fecha transação alheia. A reserva também reutiliza
sua conexão. O normalizador já admitia MLB seguido de dígitos; o classificador
foi alinhado para preservar os IDs legados curtos reconhecidos pelos fixtures,
sempre por igualdade completa, sem atribuir verificação comercial ao formato.

Compatibilidade e limites:

- Preservados /p/PRODUTO, slug/p/PRODUTO, wid, pdp_filters e BEST_PRICE
  consistentes. Caminhos ambíguos e seletores duplicados são rejeitados.
- meli.la, perfil social e produto sem anúncio não bastam como prova de origem.
  A declaração manual continua separada; APROVADO_MANUALMENTE não substitui o
  modo do gerador nem as evidências comerciais e a confirmação específica.
- A checagem comprova consistência de metadados registrados, não o destino
  remoto atual, a autenticidade do gerador ou comissão. Nenhum mecanismo de
  geração automática foi alterado. Não existe autorização comercial derivada
  de domínio, etiqueta ou simples presença de ID.
- A consulta de autorização de baixo nível permanece repetível enquanto
  enviando. Esta rodada comprovou o bloqueio de provas alteradas e a inocuidade
  de repetir a leitura da prova, não uma garantia universal de transporte
  exatamente uma vez. O controle de consumo único dos helpers de transporte
  ainda requer rodada específica, incluindo timeout/reentrada/concorrência,
  antes de liberar uso avulso. Não foi implementado retry ou liberação automática.
- Permanecem os demais riscos já documentados fora deste escopo, inclusive
  teto de resposta do transporte Telegram e dependências operacionais antigas.

Validação desta rodada: 18 regressões novas; 168 testes direcionados aprovados.
Suíte completa offline: 798 testes aprovados em 303,645 segundos
(780 anteriores + 18 novos). git diff --check sem erros. A revisão do diff preservou as mudanças
anteriores, sem alteração no gerador automático, critérios comerciais ou canais.

Cobertura acumulada mantida: 140 entradas, 18 REVISÃO INTEGRAL, 32 REVISÃO
PARCIAL e 90 PENDENTE. Nenhum arquivo foi promovido por execução de testes ou
pela revisão dirigida desta rodada. Restam 122 entradas sem revisão integral.

Próximo grupo recomendado: consumo único/reentrada dos helpers de transporte,
com seus testes de concorrência e resultados incertos; depois concluir a revisão
integral de links_afiliado, homologar_afiliado e processar_prontos. Geração
automática continua sujeita à revisão própria, sem execução autenticada.

## Rodada de consumo único — reserva, autorização e transporte

Auditoria offline dirigida; preservadas as alterações anteriores. Não houve
acesso a credenciais, banco operacional, artefatos OAuth, backups ou logs
privados. Somente SQLite temporário, dados fictícios e transportes simulados.

Caminhos efetivamente examinados, sem repetir revisões integrais anteriores:

- seguranca_publicacao: BloqueioPublicacao, _validar_bloqueio_ativo,
  _carregar_contexto_confirmacao, _validar_contexto_comercial_reservado,
  reservar_publicacao, iniciar_envio_publicacao, validar_autorizacao_envio,
  cancelar_reserva_publicacao, marcar_publicacao_incerta, confirmar_publicacao,
  registrar_envio_confirmado e as duas funções de reconciliação. Incluídos o
  vínculo em memória, hash da confirmação, transações e encerramento de conexões.
- publicador_telegram: publicar e enviar_para_telegram, fronteira HTTP, falhas,
  confirmação e métricas posteriores. Métricas não autorizam nem repetem envio.
- processar_prontos: validar_afiliado e processar_item, apenas o encadeamento
  comercial/prova/texto/persistência; não executa transporte nem consome PUBLICAR.
- fila_publicacao: criar_tabela_fila, candidato_ja_existe e salvar_candidato_fila.
  A consulta prévia não é o árbitro de concorrência: INSERT parametrizado em
  BEGIN IMMEDIATE e UNIQUE(item_id,data_operacional) impedem duplicação diária.
- revalidar_oferta: revalidar_fila, validar_item_catalogo e _marcar_oferta;
  conferência de identidade/preço/vendedor, flags de validade e rejeição de
  mudanças. A revalidação não concede autorização de transporte.
- validacao_comercial: avaliar_contexto e validar_fila, composição do hash
  aprovado a partir de fatos independentes, inclusive vendedor e histórico.
- enviar_wpp: somente enviar_mensagem_preparada e sua chamada de autorização.
  Era o outro consumidor do mesmo helper; recebeu apenas consumir=True, sem
  mudanças no navegador, geração de links, texto ou suporte operacional.
- Testes relacionados: fixtures e barreiras de publicação, suíte de ciclo
  completo, transações/reservas, reconciliação, triagem e nova classe
  ConsumoUnicoPublicacaoTest. Não se certifica integralmente cada teste antigo.

Defeitos reproduzidos antes da correção:

1. BLOQUEADOR corrigido: duas chamadas avulsas a enviar_para_telegram com o
   mesmo token/lock em enviando faziam dois POSTs simulados. Também ocorria com
   duas threads, reentrada e nova chamada após resposta perdida. A autorização
   anterior era apenas uma leitura repetível, sem consumo.
2. BLOQUEADOR corrigido: se a mensagem já contivesse dois links válidos, trocar
   affiliate_url pelo segundo não mudava seu hash. A prova podia continuar
   consistente e a reserva/envio aceitavam o novo link sem aprovação específica.
   Agora o link exato é vinculado à aprovação e comparado durante a confirmação,
   no início e antes do transporte.
3. IMPORTANTE corrigido: um BloqueioPublicacao ativo de outro banco com os
   mesmos fila/canal/destino era aceito. Exige-se agora o namespace do banco
   correto e um arquivo aberto, além dos campos já validados.

Garantias comprovadas nos caminhos revisados:

- A consulta padrão validar_autorizacao_envio continua somente leitura, para
  preservar a API. Os dois helpers de transporte exigem consumir=True. Depois
  das mesmas validações comerciais, o vínculo é retirado sob mutex antes da
  ação externa; apenas um concorrente pode retirá-lo. Não existe restauração
  automática, nem mesmo após falha local anterior ao HTTP.
- O vínculo é limitado ao banco, fila, canal, destino, token, fatos comerciais,
  link e processo que recebeu a confirmação, com validade de 15 minutos. A
  identidade de processo foi testada sinteticamente, modelando vínculo copiado;
  não se declara homologação de fork ou transporte em Linux.
- BEGIN IMMEDIATE e a transição condicional reservada -> enviando continuam
  permitindo apenas um início. O estado enviando é confirmado no SQLite antes
  do transporte. Incerta/confirmada/reserva ativa impedem outra reserva.
- Timeout, recibo inválido e falha local após possível aceitação não provam
  fracasso remoto. O wrapper mantém incerta, ou enviando se não puder registrar
  a incerteza. Em helper avulso, enviando e o vínculo consumido bloqueiam nova
  tentativa. Interrupção/reinício perde o vínculo e exige reconciliação.
- Confirmar um recibo não precisa restaurar autorização consumida: a transação
  de confirmação continua gravando histórico, fila e controle atomicamente.
  Isso foi verificado também em WAL. Nenhuma alteração de esquema foi feita.
- Liberação de uma incerteza requer decisão humana específica e motivo; depois
  ainda exige nova confirmação PUBLICAR e novo token. Aprovação da fila manual
  de revisão não substitui essas condições nem as evidências comerciais.
- Preço, anúncio, vendedor, mensagem, destino e link alterados invalidam o
  contexto antigo. Uma reconsulta dos mesmos fatos não cria nova autorização.

Limites e riscos restantes:

- A garantia é de no máximo uma tentativa pelos helpers revisados por
  autorização, não de entrega exatamente uma vez pelo serviço externo.
  Resultado remoto perdido continua incerto; não se faz retry para esclarecê-lo.
- A validação é pontual. O lock não congela o Mercado Livre nem impede toda
  escrita SQL externa entre a última leitura e os bytes enviados. Dados
  externos podem mudar após a consulta. Não foi introduzida transação SQLite
  longa através da rede nem alegação de atomicidade distribuída.
- O escopo de deduplicação é explícito: fila/canal/destino e identidade diária
  do candidato; não é uma política nova de republicação entre dias/canais.
- Novos transportes deverão usar o consumo obrigatório; o validador somente
  leitura não deve ser tratado como licença para executar I/O avulso.
- Permanecem os riscos fora deste grupo: teto de resposta do HTTP Telegram,
  imports operacionais legados e autenticidade/atribuição do gerador afiliado.
  A fonte operacional de evidências comerciais continua desabilitada; esta
  rodada não libera promoções nem integra a fila manual ao publicador.

Validação: 16 testes novos; 177 testes direcionados aprovados.
Suíte completa offline: 814 testes aprovados em 271,607 segundos
(798 anteriores + 16 novos). git diff --check aprovado. A revisão final preservou
as alterações anteriores; nesta rodada mudaram somente seguranca_publicacao,
o pedido de consumo nos dois helpers de transporte, test_triagem_operacional
e este relatório. Nenhum commit, push ou operação real foi executado.

Inventário preservado: 140 arquivos, 18 REVISÃO INTEGRAL, 32 REVISÃO PARCIAL e
90 PENDENTE. Nenhuma promoção de cobertura por testes ou leitura dirigida.
Os arquivos centrais já integrais mantêm essa classificação; os parciais desta
rodada continuam parciais. Restam 122 arquivos sem revisão integral.

Próximo grupo: concluir links_afiliado, homologar_afiliado e processar_prontos;
depois revisar os transportes/configurações ainda parciais ou pendentes, em
especial limites de resposta e efeitos de importação. Nenhuma operação real
está autorizada por este relatório.

## Rodada integral — links, homologação manual e processamento

REVISÃO INTEGRAL concluída de app/links_afiliado.py,
app/homologar_afiliado.py e app/processar_prontos.py, por leitura semântica de
todos os seus caminhos, não por AST ou somente execução de testes. A auditoria
geral permanece PARCIAL. Não houve acesso a segredos ou dados operacionais,
navegação, HTTP real, geração autenticada de links ou publicação.

Escopo examinado:

- links_afiliado: todos os normalizadores e predicados de URL/host/IDs,
  classificação de caminhos e seletores, sanitização, montagem da referência,
  validação de origem, destino e resposta reduzida do gerador, incluindo erros.
- homologar_afiliado: motivos fechados, limpeza de bordas, classificação de
  rejeições, todos os ramos de avaliar_link_manual, parser JSON limitado e sem
  chaves duplicadas, argumentos, terminal, entradas públicas, saídas e saída
  __main__. Nenhum import operacional neste perfil ou nos validadores puros.
- processar_prontos: imports/configuração, helpers públicos e legados, consulta
  dos títulos, prova de afiliado, processar_item, processar_todos, executar e
  __main__, inclusive exceções, lotes vazios e apresentação dos resultados.
- Dependências dirigidas: gerar_promocao (gerar_texto, salvar_mensagem_final,
  _persistir_mensagem e seu chamador CLI), validacao_comercial, prova central e
  guardas de publicação, além de FilaRevisao.ficha/atualizar/anexar_link_declarado/
  decidir. Imports do LLM router e associação da resposta do gerador também
  foram conferidos nos trechos necessários. Essas dependências PARCIAIS não
  foram promovidas a integrais nesta rodada.

Defeitos reproduzidos e corrigidos:

1. O classificador podia aproveitar somente o primeiro /p/ de um caminho com
   dois produtos e ignorar seletores malformados ao lado de um wid válido.
   Agora reconhece caminhos completos de catálogo (com slug opcional) ou
   anúncio, IDs ASCII completos e seletores únicos; ambiguidades explícitas
   são rejeitadas. Fragmentos, parâmetros arbitrários e páginas sociais não
   comprovam identidade. IDs parcialmente coincidentes não substituem o exato.
2. URL com credenciais podia receber IDs no classificador; controles codificados
   e parâmetros reconhecidos de autenticação passavam pela estrutura HTTPS.
   A validação agora bloqueia esses casos, escapes inválidos e codificação
   inválida. A conferência permanece com input visível e aviso anterior:
   detecção posterior não pode desfazer o eco de um segredo colado pelo usuário.
3. sanitizar_url devolvia a entrada original ao falhar e preservava texto livre
   em pdp_filters; a resposta compatível podia devolver tracking social inteiro.
   Não há mais fallback bruto: entrada insegura resulta em None; resumos mantêm
   apenas seletores reconhecidos e removem tracking social. Sanitização não é
   validação nem prova: os consumidores validam a entrada antes de resumi-la.
4. Metadados parciais podiam esconder id/etiqueta contraditórios como simples
   pendência. Contradições efetivamente fornecidas são rejeitadas mesmo quando
   faltam outros campos. Ausência continua pendência, nunca atribuição inventada.
5. Argumentos desconhecidos podiam ecoar material sensível no erro do argparse.
   O erro agora é fixo. Exceções livres do lote e do fallback de IA também não
   são repetidas. Relatórios manuais continuam sem URLs, etiquetas ou JSON bruto.
6. buscar_metadados_titulo podia criar banco ausente e não fechar em erros.
   Agora exige banco existente, abre mode=ro e fecha por contexto em qualquer
   saída. validar_link_curto delega ao validador compartilhado seguro.
7. O lote podia executar ALTER TABLE através do helper legado antes de validar
   o esquema. Seu helper de compatibilidade agora apenas valida o contrato já
   instalado. O teste confirma esquema incompleto preservado, sem novas colunas.
8. O texto podia ser salvo com preço antigo após mudança comercial durante a
   geração. Houve também reprodução de preço transitório: mensagem de R$110
   persistida quando a fila já voltara a R$100. A gravação agora compara o hash
   comercial e o snapshot completo usado na geração dentro de BEGIN IMMEDIATE,
   revalida a prova do afiliado e só então atualiza a mensagem. Mudanças de link,
   preço, vendedor ou modo da prova bloqueiam essa gravação. O chamador CLI
   existente de gerar_promocao usa o mesmo contrato, sem segunda implementação.

Compatibilidade e autorização:

- Mantidos URLs de anúncio, catálogo /p/PRODUTO e slug/p/PRODUTO, seleção
  pdp_filters=item_id, wid, variantes sintáticas reconhecidas, links meli.la e
  percurso declarado social -> produto. Perfil social pode conter vários
  produtos; nunca recebe identidade exclusiva a partir da query.
- Compatibilidade declarada de produto/anúncio e etiqueta continua distinta
  de prova independente. anuncio_especifico_comprovado, comissao_comprovada,
  publicacao_autorizada e persistencia continuam false no ensaio manual.
- Vendedor, variação, disponibilidade e preço não são comprovados pelo caminho
  de URL. Os fatos comerciais independentes e o contexto aprovado continuam
  obrigatórios na fila operacional. A revisão manual não vira COMERCIAL_VERIFICADO.
- Preparar texto não consome autorização de envio nem executa transporte.
  Foram preservados reserva transacional, lock, confirmação específica, consumo
  único e bloqueio de enviando/incerta. Nenhuma aprovação da nova fila foi
  conectada ao publicador. Schemas, FKs, CHECKs, triggers e retenção não mudaram.

Situação do gerador automático e integração futura (somente documentação):

- afiliado.py continua PARCIAL. Sua automação Edge/CDP e a interface observada
  não foram executadas, reimplementadas ou homologadas nesta rodada. Um relato
  de geração manual oficial não homologa a automação autenticada. Os validadores
  puros conferem consistência de resposta, não comissão ou procedência remota.
- FilaRevisao já recebe o resultado normalizado por adicionar_coleta e admite
  anexar_link_declarado, reutilizando avaliar_link_manual sem importar o gerador.
  Guarda declaração e diagnósticos fechados; alterar oferta/link invalida a ficha
  anterior e exige decisão individual. Essa conexão declarada já existe.
- Para integração automática futura será necessário confirmar o mecanismo
  oficial permitido à conta, autorizar separadamente sua execução e vincular
  a resposta autêntica ao mesmo produto/anúncio e à versão atual da ficha.
  O gerador operacional atual exige fila comercialmente elegível; não deve ser
  chamado para contornar isso em candidatos pendentes. Nenhuma ponte foi criada.
- Até existir essa fronteira revisada, o caminho disponível é anexar o link
  manualmente gerado na ferramenta permitida, como DECLARACAO_HUMANA. ID de
  vendedor/variação declarado em query não é prova desses fatos; faltas ou
  divergências exigem conferência, sem liberação comercial automática.

Riscos e limites restantes:

- processar_prontos é módulo operacional: importa gerar_promocao e llm_router,
  cujas dependências podem carregar configuração e clientes. Não importar fora
  de ambiente operacional autorizado ou dos fixtures isolados. Os dois módulos
  puros de links/homologação permanecem independentes dessas dependências.
- A proteção do snapshot cobre preparação até sua gravação. Escritas SQL
  externas posteriores não são congeladas; novos editores de preço/identidade
  deverão invalidar/regenerar mensagens. A API legada salvar_mensagem_final sem
  snapshot não atesta o significado de texto arbitrário, embora exija triagem
  e prova válidas e não conceda autorização. Revisão integral dessa dependência
  e das suas demais entradas ainda está pendente.
- Permanecem fora deste grupo os caminhos legados de DDL/configuração em
  gerar_promocao, imports e tratamento de erros dos demais provedores, o teto
  de resposta Telegram e o mecanismo autenticado de afiliados. A fonte comercial
  operacional continua ausente; não houve homologação real adicional.

Validação: primeira rodada de 202 testes direcionados aprovada; após endurecer
o snapshot completo, 167 testes direcionados finais aprovados. Foram adicionadas
19 regressões. Suíte completa offline: 833 testes aprovados em 274,775 segundos
(814 anteriores + 19 novos). git diff --check sem erros. Alterados nesta rodada:
links_afiliado, homologar_afiliado, processar_prontos, a dependência dirigida
gerar_promocao, test_homologacao_afiliado e este relatório. As demais alterações
locais foram preservadas. Nenhum commit ou push foi realizado.

Inventário: 140 arquivos, agora 21 REVISÃO INTEGRAL, 29 REVISÃO PARCIAL e
90 PENDENTE. Somente os três arquivos prioritários foram promovidos. Restam
119 sem revisão integral. Próximo grupo recomendado: gerar_promocao.py e
llm_router.py, com as dependências de IA/configuração necessárias; depois
concluir a revisão do gerador afiliado, sem sessão autenticada ou geração real.

## Inventário e cobertura acumulada

Validação da rodada anterior: 60 testes direcionados de revisão/afiliado aprovados;
rechecagem dos 15 de revisão após normalização do link; suíte completa com
766 testes aprovados (762 anteriores e 4 novos). git diff --check aprovado.
Verificação de hashes: 130 dos 135 arquivos iniciais inalterados; alterações
somente em afiliado.py, revisao_manual.py, seus dois arquivos de testes e
docs/revisao_manual.md. Além deles, .gitignore foi endurecido e este relatório
foi criado. Nenhuma operação remota foi executada.

Legenda atual: REVISÃO INTEGRAL = código/caminhos relevantes examinados;
REVISÃO PARCIAL = trechos/contratos selecionados; PENDENTE = sem revisão semântica.
Parsing AST e testes, isoladamente, não atribuem revisão integral. Os 135 itens
iniciais foram preservados e os documentos/testes incrementais estão ao final.

| Caminho | Cobertura nesta rodada |
| --- | --- |
| app/afiliado.py | REVISÃO PARCIAL |
| app/analisar_desempenho.py | PENDENTE |
| app/analisar_grupos_multifonte.py | PENDENTE |
| app/analisar_grupos_telegram_corrigido.py | PENDENTE |
| app/analisar_grupos_telegram.py | PENDENTE |
| app/analisar_grupos_wpp.py | PENDENTE |
| app/atualizar_metricas.py | PENDENTE |
| app/banco.py | PENDENTE |
| app/buscar_produtos.py | REVISÃO INTEGRAL |
| app/cadastrar_cupom.py | PENDENTE |
| app/caminhos.py | REVISÃO INTEGRAL |
| app/caracteristicas_copy.py | PENDENTE |
| app/checks_publicacao.py | REVISÃO INTEGRAL |
| app/classificar_categorias.py | PENDENTE |
| app/contexto_memoria.py | PENDENTE |
| app/contratos_sqlite.py | REVISÃO INTEGRAL |
| app/copy_intelligence.py | PENDENTE |
| app/corrigir_click_telegram.py | PENDENTE |
| app/credenciais_oauth.py | REVISÃO INTEGRAL |
| app/cupom_hunter.py | PENDENTE |
| app/deal_score.py | PENDENTE |
| app/descobrir_chat_id.py | PENDENTE |
| app/desempenho.py | PENDENTE |
| app/detectar_queda_preco.py | REVISÃO PARCIAL |
| app/diagnosticar_afiliado.py | PENDENTE |
| app/diagnosticar_items_bulk.py | PENDENTE |
| app/diagnosticar_telegram_busca.py | PENDENTE |
| app/diagnosticar_telegram_chat_aberto.py | PENDENTE |
| app/diagnosticar_telegram_fluxo.py | PENDENTE |
| app/diagnosticar_telegram_horarios.py | PENDENTE |
| app/diagnosticar_wpp_busca.py | PENDENTE |
| app/diagnosticar_wpp_chat_aberto.py | PENDENTE |
| app/diagnosticar_wpp_resultado_busca.py | PENDENTE |
| app/editar_promocoes.py | PENDENTE |
| app/enviar_wpp.py | PENDENTE |
| app/esquema_fila.py | REVISÃO INTEGRAL |
| app/expressoes_sqlite.py | REVISÃO INTEGRAL |
| app/fila_publicacao.py | PENDENTE |
| app/filtro_comercial.py | PENDENTE |
| app/filtro_tendencias.py | PENDENTE |
| app/gemini_produto_adapter.py | PENDENTE |
| app/gerar_promocao.py | REVISÃO PARCIAL |
| app/grok_adapter.py | PENDENTE |
| app/groq_adapter.py | PENDENTE |
| app/historico_preco.py | REVISÃO PARCIAL |
| app/homologar_afiliado.py | REVISÃO INTEGRAL |
| app/homologar_coleta.py | PENDENTE |
| app/links_afiliado.py | REVISÃO INTEGRAL |
| app/llm_router_com_groq.py | PENDENTE |
| app/llm_router_contextual.py | PENDENTE |
| app/llm_router_multi_ia.py | PENDENTE |
| app/llm_router.py | REVISÃO PARCIAL |
| app/main.py | REVISÃO INTEGRAL |
| app/memoria_comercial.py | PENDENTE |
| app/mercadolivre.py | REVISÃO INTEGRAL |
| app/migrar_publicacao.py | REVISÃO INTEGRAL |
| app/monitor_copy_intelligence.py | PENDENTE |
| app/oauth_mercadolivre.py | REVISÃO INTEGRAL |
| app/ofertas_catalogo.py | REVISÃO PARCIAL |
| app/orquestrador.py | REVISÃO PARCIAL |
| app/pendentes_afiliado.py | REVISÃO PARCIAL |
| app/perfil_coleta.py | REVISÃO PARCIAL |
| app/persistencia_observacoes.py | REVISÃO INTEGRAL |
| app/processar_prontos.py | REVISÃO INTEGRAL |
| app/publicador_telegram.py | REVISÃO INTEGRAL |
| app/publicador.py | PENDENTE |
| app/radar_mercadolivrre.py | PENDENTE |
| app/renovar_token.py | REVISÃO INTEGRAL |
| app/resumo_tendencias.py | PENDENTE |
| app/revalidar_oferta.py | PENDENTE |
| app/revisao_manual.py | REVISÃO PARCIAL |
| app/seguranca_publicacao.py | REVISÃO INTEGRAL |
| app/testar_api_afiliado.py | PENDENTE |
| app/testar_categoria.py | PENDENTE |
| app/testar_detalhe_produto.py | PENDENTE |
| app/testar_envio_telegram.py | PENDENTE |
| app/testar_gemini_copy.py | PENDENTE |
| app/testar_mais_vendidos.py | PENDENTE |
| app/testar_oferta_catalogo.py | PENDENTE |
| app/testar_ofertas.py | PENDENTE |
| app/testar_permalink_produto.py | PENDENTE |
| app/testar_permalink.py | PENDENTE |
| app/testar_permissoes_telegram.py | PENDENTE |
| app/testar_preco_item.py | PENDENTE |
| app/testar_tendencias.py | PENDENTE |
| app/testar_titulos_multi_ia.py | PENDENTE |
| app/testar_trava_confirmadade.py | PENDENTE |
| app/top_categorias.py | PENDENTE |
| app/trend_score.py | PENDENTE |
| app/triggers_publicacao.py | REVISÃO INTEGRAL |
| app/trocar_token.py | REVISÃO INTEGRAL |
| app/validacao_comercial.py | REVISÃO PARCIAL |
| app/ver_fila.py | PENDENTE |
| app/ver_ofertas.py | PENDENTE |
| app/ver_tendencias.py | PENDENTE |
| docs/ciclo_completo_sintetico.md | REVISÃO PARCIAL |
| docs/homologacao_afiliado_manual.md | REVISÃO PARCIAL |
| docs/homologacao_coleta.md | PENDENTE |
| docs/homologacao_telegram_tecnico.md | PENDENTE |
| docs/migracao_publicacao.md | PENDENTE |
| docs/oauth_supervisionado.md | PENDENTE |
| docs/revisao_manual.md | REVISÃO PARCIAL |
| docs/triagem_comercial.md | PENDENTE |
| tests/suporte_publicacao_isolada.py | PENDENTE |
| tests/test_acesso_anuncios.py | PENDENTE |
| tests/test_barreira_publicacao.py | PENDENTE |
| tests/test_ciclo_completo.py | REVISÃO PARCIAL |
| tests/test_diagnostico_items_bulk.py | PENDENTE |
| tests/test_evidencias_coleta.py | PENDENTE |
| tests/test_evidencias_publicas.py | PENDENTE |
| tests/test_historico_ofertas.py | PENDENTE |
| tests/test_homologacao_afiliado.py | REVISÃO PARCIAL |
| tests/test_homologacao_coleta.py | PENDENTE |
| tests/test_homologacao_respostas_grandes.py | PENDENTE |
| tests/test_migracao_atomicidade.py | REVISÃO PARCIAL |
| tests/test_migracao_checks.py | REVISÃO PARCIAL |
| tests/test_migracao_contratos.py | PENDENTE |
| tests/test_migracao_expressoes_seguras.py | PENDENTE |
| tests/test_migracao_indice_fila.py | PENDENTE |
| tests/test_migracao_integridade_referencial.py | PENDENTE |
| tests/test_migracao_isolamento.py | PENDENTE |
| tests/test_migracao_seguranca_publicacao.py | REVISÃO PARCIAL |
| tests/test_migracao_triggers.py | REVISÃO PARCIAL |
| tests/test_oauth_pkce.py | PENDENTE |
| tests/test_oauth_redirect.py | PENDENTE |
| tests/test_oauth_respostas.py | PENDENTE |
| tests/test_oauth_seguranca.py | REVISÃO PARCIAL |
| tests/test_persistencia_observacoes.py | PENDENTE |
| tests/test_publicacao_atomica.py | PENDENTE |
| tests/test_publicacao_operacional.py | REVISÃO PARCIAL |
| tests/test_revisao_manual.py | REVISÃO PARCIAL |
| tests/test_scripts_manuais_isolados.py | REVISÃO PARCIAL |
| tests/test_telegram_tecnico_isolado.py | PENDENTE |
| tests/test_triagem_comercial.py | PENDENTE |
| tests/test_triagem_operacional.py | REVISÃO PARCIAL |
| tests/test_auditoria_sqlite_telegram.py | REVISÃO INTEGRAL |
| docs/auditoria_componentes_nao_confidenciais.md | REVISÃO PARCIAL |
| .gitignore | REVISÃO PARCIAL |
| requirements.txt | REVISÃO PARCIAL |
| corrigir_click_telegram.py (raiz) | REVISÃO PARCIAL |
