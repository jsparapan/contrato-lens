# Arquitetura

```text
src/contrato_lens/
  contract/    texto do contrato: leitura, localização de citações, máscara de dados
  analysis/    extração, validação, política, segundo revisor, roteamento, relatório
  llm/         contrato com o modelo, adaptadores de fornecedor, demonstração
  sources/     Banco Central e PNCP, com uma única saída para a internet
  web/         API e interface
  adjustment.py, store.py, cli.py
  data/        política, contratos de exemplo e roteiros da demonstração
```

Todo contrato segue o mesmo caminho, venha de arquivo, texto colado ou PNCP.

## Etapas

1. **Extração.** O esquema dá ao modelo saídas honestas: ausente, ambíguo, valor nulo, outro com detalhe.
2. **Validação.** Cada citação precisa existir no texto. Números, datas e nomes precisam aparecer na citação. Datas e somas precisam fechar.
3. **Repetição.** O modelo recebe os erros, não uma ordem genérica para tentar de novo. São no máximo três respostas, e a etapa para antes se o mesmo erro se repetir.
4. **Política.** Limites e listas são comparados em código. As regras que exigem leitura vão para o modelo.
5. **Segundo revisor.** Recebe conclusões e citações, sem as explicações nem a confiança da primeira leitura. Uma contestação leva o campo a uma pessoa.
6. **Fila humana.** Cada item mostra por que está ali. A correção passa pela mesma validação, e as regras em código são reavaliadas. As regras lidas pelo modelo mantêm a conclusão anterior.

`analysis/pipeline.py` é um gerador que entrega uma etapa por vez e nunca chama um modelo. A interface e a avaliação executam as etapas pelo mesmo caminho. A política de repetição fica só em `analysis/steps.py`.

## Fornecedores de modelo

A análise conhece apenas `LLMRequest`, `LLMResult` e `LLMError`, definidos em `llm/__init__.py`. Nenhum formato de fornecedor passa desse limite.

- `chat_completions.py` atende qualquer servidor que fale Chat Completions, sobre HTTP e sem SDK.
- `anthropic_client.py` é opcional. Existe porque a API nativa oferece cache de prompt e troca automática de modelo em caso de recusa, que o formato comum não oferece.
- `factory.py` escolhe o adaptador pelo nome do modelo. Cada etapa pode usar um fornecedor diferente.

Um teste percorre o código e falha se outro módulo importar um SDK de fornecedor.

Um gateway de terceiros cobriria mais fornecedores sem código próprio, mas traria uma dependência grande para um uso pequeno: uma chamada, com saída em JSON. O adaptador tem cerca de 200 linhas.

## Decisões e o que elas custam

- **Repetir só o que tem conserto.** Um campo dado como ausente por engano não é corrigido sozinho. Para reduzir isso, o código procura termos relacionados no texto e avisa quem revisa.
- **Achado sem prova não existe.** Se a citação não é comprovada, a regra aparece como lacuna. Quando o modelo não encontra uma cláusula, o relatório diz isso, sem afirmar que ela não existe. O relatório fica menos completo e mais confiável.
- **Busca literal, não aproximada.** O localizador tolera só espaços e variações tipográficas. Uma busca aproximada aceitaria paráfrases, que é o erro a detectar.
- **Enums com "não informado" em vez de nulo.** Os fornecedores limitam de formas diferentes o esquema que aceitam. Manter poucos campos opcionais deixa o esquema portátil.

## Cálculo do reajuste

Os índices vêm do Banco Central e a conta é feita em decimal, sem modelo. As taxas mensais são aplicadas em cadeia a partir do mês em que o ciclo começa, com arredondamento para centavos a cada ciclo. É uma convenção: o contrato pode definir outra defasagem, piso ou base, e por isso os meses usados aparecem no resultado. Mês não publicado deixa o ciclo sem valor.
