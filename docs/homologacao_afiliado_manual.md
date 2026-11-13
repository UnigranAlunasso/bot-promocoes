# Homologação isolada de um link de afiliado

Preparação offline. Nenhum link real foi gerado por este procedimento nesta
etapa. A geração manual futura exige autorização separada do responsável.

## O que existe

`afiliado.py` revalida um candidato da fila, abre Edge/CDP com perfil separado
autenticado, observa a chamada do gerador ao clicar Compartilhar e compara
`short_url`, `origin_url`, `tag` e `id`, quando disponíveis. A confirmação SALVAR
e nova revalidação antecedem a gravação da prova. A triagem comercial permanece
obrigatória; homologar o gerador não autoriza uma promoção.

Os validadores de URL/identidade/resposta foram movidos para `links_afiliado.py`,
sem rede, banco, dotenv ou navegador. `afiliado.py` mantém os nomes e wrappers
existentes, sua configuração operacional e o modo de prova do fluxo existente.
A conferência isolada não importa o módulo operacional nem usa a etiqueta
legada configurada nele. Nenhum critério comercial foi alterado.

Foram corrigidas aceitações reproduzidas com dados fictícios: `long_url` de
outro anúncio ou domínio era ignorado; links com credenciais e origem HTTP
passavam. IDs em fragmentos ou parâmetros alheios também podiam parecer seleção
de anúncio. Agora são consideradas somente posições estruturais reconhecidas;
destinos contraditórios/inseguros são rejeitados.

## Escolha deste perfil: geração manual na ferramenta oficial

O programa **não gera nem resolve links**. A geração fica com o usuário na
ferramenta oficialmente disponibilizada e permitida à sua conta. O código não
prova que essa conta tem acesso ao programa de afiliados. Se a ferramenta não
estiver disponível, parar; não chamar endpoints internos ou tentar contornar
restrições. Não usar `afiliado.py`, `diagnosticar_afiliado.py` ou scripts antigos
de API como se fossem entradas isoladas: eles dependem de estado operacional,
navegador ou autenticação e não são este procedimento.

O perfil recebe um único produto/anúncio e compara o material declarado pelo
usuário. Não lê `.env`, variáveis de credenciais, perfis, cookies, journals ou
SQLite. Não chama Mercado Livre, Telegram, IA, afiliados ou OAuth; não grava
arquivos e não atualiza a fila.

## Procedimento futuro exato, somente após autorização

1. Escolher um único anúncio conhecido e conhecer seus Product ID e Item ID.
   Preço observado e situação comercial pendente não impedem testar o gerador.
2. Em terminal PowerShell interativo do VS Code, na raiz do projeto, executar:

   ```powershell
   Set-Location -LiteralPath 'C:\Users\hugok\Downloads\BOT PROMOÇÕES'
   .\.venv\Scripts\python.exe -X utf8 -B app\homologar_afiliado.py --homologacao-manual
   ```

3. Informar os dois IDs. O programa mostra a URL canônica da **origem do
   anúncio**, construída pela função existente; isso não é um link afiliado.
4. Somente com autorização para a geração real, o próprio usuário abre uma
   sessão temporária dedicada no navegador e entra na ferramenta oficial da
   conta autorizada. Não reutilizar perfis Edge/CDP do bot, cookies exportados
   ou sessões operacionais. O programa não abre nem controla esse navegador.
5. Usar aquela origem para gerar exatamente um link na interface oficial.
   Conferir a seleção do produto/anúncio e a etiqueta disponível. Se a operação
   falhar, informar FALHOU no terminal; o código não tentará gerar novamente.
6. Se o link foi recebido, informar `GERADO_NA_FERRAMENTA_OFICIAL`. Essa é uma
   declaração humana, não autenticação da resposta pelo programa. Nos prompts
   visíveis, fornecer o link curto, a URL social intermediária (se observada) e
   a URL da página posterior visitada. Se o percurso terminar no perfil social,
   esse pode ser informado como destino, deixando a etapa intermediária vazia.
   Somente informar URLs públicas efetivamente observadas manualmente em sessão
   descartável sem credenciais; o programa não visita nenhuma delas.
   Não fornecer URL contendo tokens ou parâmetros de autenticação. Se o
   destino não for conhecido ou identificado, deixar vazio e manter pendente.
7. Informar a etiqueta esperada e, **somente se a ferramenta os disponibilizar**,
   os dados reduzidos reais em JSON: `short_url`, `origin_url`, `tag` e, se
   retornados, `id` e `long_url`. Não preencher campos copiando o que o programa
   esperava encontrar. Não inventar `origin_url`, etiqueta ou resposta JSON.
   Não é necessário obter todos esses campos para registrar a pendência.
8. Se esses dados não forem exibidos/exportáveis pela ferramenta, pressionar
   Enter. Não abrir HAR, copiar headers/Authorization, cookies ou sessões para
   completar o teste. Nunca enviar dados de autenticação ao Codex. O parser
   limita JSON a 8 KiB e rejeita chaves duplicadas, números não finitos e campos
   adicionais, sem imprimir o conteúdo bruto.
9. Ler o diagnóstico. Não publicar o link, não chamar `registrar_verificacao_link`
   e não inserir oferta na fila a partir deste resultado.

## Interpretação e limitações

- `REJEITADA`: geração declarada como falha, link inválido, troca do link,
  identidade divergente, etiqueta divergente ou destino informado inesperado.
- `PENDENTE_VERIFICACAO`: faltam metadados da ferramenta/atribuição ou URL final
  com identidade explícita. Um destino `/social/...` pode ser legítimo, mas não
  prova sozinho o produto/anúncio; o programa não faz scraping para completá-lo.
- `COMPATIVEL_NA_CONFERENCIA_MANUAL`: os dados **declarados** são coerentes entre
  si, a URL observada identifica produto/anúncio e a etiqueta coincide. Não é
  prova independente de procedência, garantia de atribuição ou comissão.

### Percurso link curto → perfil social → página do produto

O ensaio aceita `pagina_social_observada` e `destino_observado` separadamente,
sem novas consultas, navegação automática ou persistência. O CLI pede ambos em
entradas visíveis. `geracao_oficial_declarada` registra somente a declaração
`GERADO_NA_FERRAMENTA_OFICIAL`; não autentica que o link veio da ferramenta.

Uma página `/social/...` pode reunir várias recomendações. Seu caminho,
parâmetros de rastreamento ou IDs inseridos nela não comprovam produto exclusivo,
anúncio, vendedor ou comissão. Só a página posterior declarada pode indicar
compatibilidade com o Product ID. Essa compatibilidade não é transferida
automaticamente ao Item ID esperado.

Exemplo de diagnóstico para um percurso declarado que chega ao produto correto,
mas cuja página posterior não identifica o anúncio específico:

```json
{
  "estado": "PENDENTE_VERIFICACAO",
  "procedencia": "DECLARADA_PELO_USUARIO",
  "geracao_oficial_declarada": true,
  "percurso_declarado": ["LINK_CURTO", "PERFIL_SOCIAL", "PAGINA_PRODUTO"],
  "produto_declarado_compativel": true,
  "anuncio_declarado_compativel": false,
  "anuncio_especifico_comprovado": false,
  "atribuicao": "DESCONHECIDA",
  "comissao_comprovada": false,
  "publicacao_autorizada": false
}
```

O relatório contém tipos de etapas e diagnósticos estruturados; não devolve
links, perfis sociais, etiquetas ou URLs completas com tracking. As entradas
ficam somente na memória do processo. `etiqueta_informada` significa que o
usuário forneceu uma etiqueta esperada, sem exibir seu valor. A comparação
declarada de etiquetas, quando possível, continua separada de `atribuicao`,
que permanece `DESCONHECIDA` porque este ensaio não a autentica.

### Visibilidade durante a entrada

Product ID, Item ID, confirmações, link curto, URL social, URL posterior,
etiqueta pública e JSON público reduzido usam `input()`: o terminal mostra o
texto digitado ou colado antes de Enter. A URL original `origin_url`, quando
disponibilizada pela ferramenta e informada no JSON público, também fica
visível. A referência calculada a partir dos IDs continua sendo apresentada
separadamente e não comprova o destino real do link.

Essa visibilidade é somente a entrada interativa. O programa não imprime os
valores novamente no relatório, em logs ou em arquivos. Antes dos prompts,
orienta a fornecer somente dados públicos, sem senhas, tokens, cookies, códigos
ou URLs de retorno OAuth, chaves API, headers ou respostas completas. Não cole
credenciais nesses campos visíveis: a validação posterior não pode desfazer
o eco do terminal. Se um material contiver segredos ou houver dúvida, não o
cole aqui; use o fluxo protegido correspondente ou mantenha a informação ausente.

Nos módulos relacionados, os tokens do Mercado Livre e do Telegram continuam
com entrada oculta. A URL de retorno OAuth também continua oculta por conter
código de autorização. IDs e confirmações públicas desses módulos já eram
visíveis e não foram alterados.

### Rejeição estrutural antes de reconhecer a página posterior

Uma página HTTPS reconhecida com `/p/<Product ID>` e
`pdp_filters=item_id%3A<Item ID>` já permite reconhecer os dois IDs declarados,
mesmo sem `wid`. Isso não é confirmação independente do anúncio, vendedor,
preço ou comissão. Sem dados de atribuição, o resultado continua pendente.
O contrato operacional de `origin_url` não mudou: continua exigindo seus
parâmetros de seleção e `offer_type=BEST_PRICE`.

Se a URL posterior foi informada nesse campo e `redirecionamento_incompativel`
vier acompanhado apenas das etapas `LINK_CURTO` e `PERFIL_SOCIAL`, sua checagem
estrutural ocorre antes de extrair os IDs. Não se deve concluir que o Item ID
divergiu somente por esse relatório. O diagnóstico agora
inclui um código fechado para distinguir formato, HTTPS, caracteres internos,
credenciais na URL, porta, domínio e limite de tamanho. Uma divergência de IDs
após interpretar a página é identificada por `destino_identidade_divergente`.
Nenhum desses códigos devolve a URL recebida ou valores de autenticação.

O ensaio remove somente espaços ASCII, tabulações e quebras de linha nas
bordas das URLs social e posterior, para tolerar ruído externo de colagem.
Não remove aspas, caracteres internos ou parâmetros; não infere protocolo,
domínio ou IDs; não trunca URLs. O limite original de 4096 caracteres continua
aplicado inclusive antes dessa limpeza. URLs com credenciais ou destinos
incompatíveis continuam bloqueadas, e todos os campos públicos seguem visíveis.

Uma reprodução com espaços externos demonstra um defeito de colagem, mas não
prova que essa foi a causa de uma execução anterior cujo texto integral não
foi inspecionado. Para esclarecer um caso remanescente, basta a conferência
local da URL pública já observada e o novo código sanitizado; não é necessário
visitar o link novamente nem compartilhar URLs completas com tracking.

`anuncio_declarado_compativel` só indica que a URL posterior declarada contém
o Item ID esperado em posição estrutural reconhecida. Mesmo nesse caso,
`anuncio_especifico_comprovado` permanece `false`: dados declarados não são
evidências independentes. IDs em fragmentos ou parâmetros alheios não contam.
Produto ou anúncio divergente e etapas com domínio/estrutura incompatíveis
são rejeitados. Se faltar Item ID, o resultado permanece pendente, ainda que
metadados declarados do gerador pareçam completos.

O próximo passo mínimo depende da ferramenta ou orientação oficial disponibilizar
um vínculo verificável entre o link gerado e o anúncio específico. Na futura
conferência autorizada, verificar se esse vínculo é realmente preservado; não
adicionar `wid`, `item_id` ou dados esperados artificialmente às URLs. Se a
ferramenta permitir apenas vincular o produto/perfil social, registrar a limitação
e pedir orientação oficial, mantendo o bloqueio. Vendedor, preço e atribuição
não ficam comprovados apenas por chegar ao produto esperado.

`comissao_comprovada` e `publicacao_autorizada` são sempre `false`, inclusive no
resultado compatível. A resposta não contém o modo de prova aceito pela fila
nem promove flags a evidências. Não deve ser entregue como autorização ao bot.
O perfil não visita meli.la, não verifica redirects reais ou páginas de checkout
e não comprova estoque, reputação, variação ou desconto. Diferença de preço não
participa desta homologação. Comissão efetiva depende das condições da conta,
anúncio e registro da plataforma; não será presumida pelo domínio ou pela tag.

O formato inicial reconhece um link HTTPS `meli.la/<identificador>` sem query,
fragmento ou credenciais. Formatos diferentes exigem análise, não normalização
automática. A compatibilidade de um link real e os campos realmente disponíveis
na conta ainda precisam de homologação manual autorizada. Automação Edge/CDP
real não foi homologada por este perfil nem habilitada nesta etapa.

## Testes offline

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_homologacao_afiliado.py -b -v
```

São usados apenas dados fictícios, funções puras e a barreira de isolamento
existente. Testes de integração reutilizam o ciclo completo com SQLite
temporário e provedores falsos, comprovando que a conferência manual não
substitui a triagem nem a aprovação humana.
