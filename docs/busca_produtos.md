# Seleção de produtos com orçamento limitado

## Diagnóstico do caso Logitech G203

O código atual usa o termo em `domain_discovery/search` para obter uma categoria.
Depois consulta seu caminho e `highlights/MLB/category/{id}`: esta é uma lista
de mais vendidos da categoria, não uma pesquisa textual por marca/modelo.
Os IDs dessa lista eram consultados na ordem recebida, sem deduplicação ou
pré-seleção pelos títulos eventualmente disponíveis.

O cenário informado é reproduzível offline: três GETs de preparação e três
GETs de detalhes incompatíveis resultam em seis requisições, três produtos
examinados e zero ofertas. Antes de tentar o quarto produto, o limite interrompe
a coleta. `HTTP 200` e o endpoint final referem-se ao último detalhe recebido;
isso não significa que o nome atendia ao termo ou que houve consulta de ofertas.
Sem os títulos reais, não se pode afirmar quais produtos o Mercado Livre devolveu.

Também foi comprovado que a comparação por substring aceitava G2030/G203X como
G203 e podia dispensar a marca ao alcançar 60% dos termos da consulta.

## Correção

- Tokens inteiros substituem substrings. Consultas com modelo numérico exigem
  todos os tokens significativos da pesquisa; aliases desconhecidos não são
  inventados. É um critério lexical conservador, não prova de identidade comercial.
- Se a listagem contiver `name` textual utilizável, produtos incompatíveis são
  descartados antes do GET. Os compatíveis são ordenados pelo priorizador puro
  já existente e precedem IDs sem título. Não se presume que `name` venha sempre
  na resposta; IDs sem nome continuam elegíveis para consulta limitada de detalhes.
- O detalhe real continua obrigatório: nome da listagem não substitui a validação
  posterior nem comprova marca, vendedor, estoque, variação ou desconto.
- IDs repetidos não consomem novamente o orçamento, inclusive se já consultados
  durante a mesma sessão. O prazo continua sendo verificado na pré-seleção.
- Não houve novos endpoints, chamadas alternativas, retries ou ampliação de limites.
  Permanecem 12 GETs, 60 segundos, uma categoria, até três detalhes de produtos
  e três ofertas, com as proteções de streaming e isolamento existentes.

## Diagnósticos

O resultado acrescenta `busca`, com fonte `ranking_categoria`, contadores de
`descartados_metadados`, `duplicados`, `detalhes_incompativeis` e `conclusao`:

| Conclusão | Significado |
| --- | --- |
| `nao_iniciada` | Seleção ainda não foi executada |
| `em_busca` | Há candidatos a avaliar; uma falha externa pode interromper |
| `produto_compativel` | Um detalhe passou pelo critério textual; ofertas são outra etapa |
| `sem_correspondencia_na_listagem` | Nenhum candidato utilizável permaneceu após a pré-seleção |
| `sem_correspondencia_na_amostra` | Todos os candidatos selecionados foram examinados, sem correspondência |
| `orcamento_esgotado` | Ainda havia candidatos a consultar quando o limite de detalhes foi atingido |

As duas conclusões sem correspondência não significam ausência do produto em
todo o Mercado Livre. Um lote vazio continua `estado=vazia`, `motivo=null` quando
não ocorreu interrupção. Esgotamento continua interrompendo com
`motivo=limite_produtos_atingido`. Um resultado válido já coletado é preservado
em uma interrupção posterior, com suas verificações comerciais pendentes.

## Limitação restante e evolução

Se o ranking trouxer apenas IDs e o modelo estiver depois dos três primeiros
IDs distintos, a coleta continuará limitada e poderá não encontrá-lo. Corrigir
a seleção não torna um ranking de categoria uma busca exaustiva por modelo.
Não foi comprovado offline que o produto G203 aparece no ranking real informado.

Para uma busca textual mais abrangente será necessário confirmar um mecanismo
oficial documentado e acessível à conta e homologá-lo separadamente. Não foi
adicionado um endpoint presumido nem contornada restrição de acesso. Os métodos
continuam recebendo termo e lista como parâmetros, reutilizáveis no fluxo futuro
de várias categorias, mas o perfil atual permanece restrito a uma categoria.

O lote de afiliados e o JSON local `lote-afiliados.json` foram preservados.
Nenhum conteúdo desse arquivo, credencial, sessão ou banco operacional foi lido.

## Validação offline

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_busca_produtos.py -b
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p 'test_*coleta.py' -b
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_ciclo_completo.py -b
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_apresentacao_selecao_mvp.py -b
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p test_afiliados_lote.py -b
git diff --check
```

Os testes usam as barreiras existentes antes dos imports e respostas sintéticas;
nenhuma consulta real ou publicação foi executada. A confirmação do comportamento
real do G203 exigirá nova autorização, fora desta etapa.

Validação desta rodada: **166 testes distintos aprovados**: 12 novos de busca,
89 de coleta/evidências, 30 do ciclo completo simulado, 24 de apresentação/seleção
e 11 de afiliados em lote. A suíte completa anterior de 1.002 testes não foi
reexecutada nesta rodada; este número não deve ser apresentado como uma nova
execução integral. `git diff --check` sem erros. Alterações anteriores preservadas,
sem acesso operacional, publicação, commit ou push.
