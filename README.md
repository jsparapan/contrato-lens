# contrato-lens

Triagem de contratos com IA para escritórios e departamentos jurídicos. Extrai os termos principais, compara com a política de contratação da empresa e mostra, para cada risco, o trecho do contrato que o comprova. O que é incerto vai para uma fila de revisão humana.

**1. Escolha o modelo e envie o contrato**

![Tela inicial com a escolha do modelo e o envio do contrato](docs/tela-inicial.png)

**2. Revise o que ficou em dúvida, com o trecho do contrato ao lado**

![Fila de revisão com o achado, a citação e o texto do contrato lado a lado, no modo demonstração](docs/tela-revisao.png)

Um modelo de linguagem lê contratos depressa, mas pode inventar um termo ou errar com confiança. Aqui esses riscos são tratados em código:

- **Citação conferida.** Um achado só entra no relatório se o trecho existir no contrato ou se a ausência da cláusula estiver registrada.
- **Segundo revisor independente.** Outro modelo, que pode ser de outro fornecedor, contesta as conclusões sem ver o raciocínio do primeiro. Ele nunca altera um valor.
- **Decisão humana.** Dúvidas, contestações e uma amostra do que foi aceito vão para uma pessoa.

## O que ele extrai e com o que compara

| Tema | O que é extraído | Regra da política de exemplo |
|---|---|---|
| Partes | nome, papel e CNPJ/CPF | nenhuma |
| Vigência | datas, prazo e renovação | não renovar por silêncio |
| Valor | total, moeda e parcelas | nenhuma |
| Reajuste | índice e periodicidade | IPCA ou INPC, no mínimo a cada 12 meses |
| Rescisão | quem pode rescindir e aviso prévio | contratante pode rescindir; aviso de até 60 dias |
| Multa | percentual e base de cálculo | até 10%, sobre o valor remanescente ou mensal |
| Foro | Judiciário ou arbitragem, cidade e estado | precisa estar definido |
| Proteção de dados | papéis definidos e prazo de aviso de incidente | aviso em até 48 horas; uso limitado ao contrato |

A política é **fictícia**: foi escrita para este projeto, sem validação de um advogado, e não reproduz lei nem norma. Ela fica em [`playbook.yaml`](src/contrato_lens/data/playbook.yaml). Para usar a sua, copie o arquivo, ajuste as regras e aponte `CONTRATO_LENS_PLAYBOOK` para a cópia.

## Demonstração

Requer [uv](https://docs.astral.sh/uv/). Não precisa de chave e não tem custo.

```bash
uv sync
uv run contrato-lens --demo
```

Abra http://127.0.0.1:8101 e escolha um exemplo. As respostas do modelo são simuladas para quatro contratos fictícios; validação, política e fila de revisão são o código real.

## Com o seu modelo

O modelo é indicado como `FORNECEDOR/MODELO`. Nenhum fornecedor é padrão.

| Fornecedor | Chave |
|---|---|
| `openai` | `OPENAI_API_KEY` |
| `google` | `GEMINI_API_KEY` |
| `anthropic` | `ANTHROPIC_API_KEY`, com `uv sync --extra anthropic` |
| `ollama` | nenhuma, roda na sua máquina |
| `custom` | qualquer servidor compatível com Chat Completions, por `CONTRATO_LENS_BASE_URL` |

```bash
uv run contrato-lens --modelo openai/NOME-DO-MODELO
uv run contrato-lens --modelo openai/UM-MODELO --revisor google/OUTRO-MODELO
```

Fornecedores pagos cobram por uso, e cada contrato exige ao menos três chamadas. Ao iniciar, o programa mostra quais modelos vão receber os contratos. Chaves em arquivo e demais opções estão em [Configuração](docs/configuracao.md).

### Modelo local

Com o [Ollama](https://ollama.com), o texto do contrato não sai da sua máquina. O campo **Modelo** da tela alterna entre o modelo configurado e os locais. Há duas formas de usar:

- **Com Docker:** sobe a interface e o Ollama, já conectados, e baixa o modelo `qwen3:4b-instruct` na primeira vez.

  ```bash
  docker compose up
  ```

- **Sem Docker:** instale o [Ollama](https://ollama.com/download), aumente o contexto nas configurações dele, rode `ollama pull qwen3:4b-instruct` e recarregue a página.

A imagem do Ollama e o modelo exigem ao menos 15 GB livres em disco. Outros modelos, memória e contexto estão em [Configuração](docs/configuracao.md#modelo-local).

## O que dá para analisar

Na interface, envie um PDF com texto, `.md` ou `.txt`, cole o texto ou busque um contrato real no Portal Nacional de Contratações Públicas. Cada análise fica gravada na sua máquina, com a fila de revisão e o cálculo do reajuste pelos índices do Banco Central (IPCA, IGP-M e INPC). A internet só é consultada quando você pede.

## Como funciona

```mermaid
flowchart LR
    A[Contrato] --> B[Extração]
    B --> C{Validação<br>em código}
    C -- erro corrigível --> B
    C --> D[Regras da<br>política]
    D --> E[Segundo<br>revisor]
    E --> F{Dúvida?}
    F -- não --> G[Relatório]
    F -- sim --> H[Fila humana]
    H --> G
```

Quando a validação encontra um erro, o modelo recebe só os erros, no máximo três respostas ao todo. Informação ausente não gera nova tentativa, porque insistir pressiona o modelo a inventar. Limites e listas da política são comparados em código; só vai ao modelo a regra que exige leitura. Detalhes em [Arquitetura](docs/arquitetura.md) e na [decisão sobre evidência](docs/adr-0001-evidencia-verificada.md).

## Resultados

**Com um modelo real.** Uma rodada com `anthropic/claude-haiku-5-5` nos dois papéis, em 30/12/2026, sobre 26 contratos sintéticos com oito campos cada:

| Medida | Resultado |
|---|---|
| Campos corretos | 203 de 208 |
| Cláusulas inventadas ou omitidas | 0 |
| Campos aceitos sem revisão humana | 164 de 208 |
| **Erros entre os aceitos sem revisão** | **1 de 164** |
| Regras que exigem leitura, avaliadas corretamente | 49 de 52 |

Quatro dos cinco erros foram para a fila de revisão. Os contratos são curtos e foram escritos por quem fez o programa, e houve uma só rodada: o resultado não prevê o desempenho em contratos reais nem com outro modelo.

**Só o código.** Os mesmos contratos, com erros plantados nas respostas:

| Verificação | Resultado |
|---|---|
| Respostas corretas aceitas sem alarme falso | 26 de 26 |
| Citação parafraseada detectada | 200 de 200 |
| Número ausente da citação detectado | 145 de 145 |
| Trecho verdadeiro mal interpretado detectado | **0 de 74** |
| Tentativa de manipulação do software detectada | 2 de 3 |

A linha com zero é a razão do segundo revisor e da fila humana: código não percebe quando um trecho real foi mal lido. Para medir o seu modelo, veja [Avaliação](docs/avaliacao.md).

## Limites

- Não substitui um advogado nem presta consultoria jurídica.
- PDF digitalizado precisa de OCR antes.
- Cobre oito temas: partes, vigência, valor, reajuste, rescisão, multa, foro e proteção de dados.
- O texto do contrato é enviado ao fornecedor de cada modelo escolhido. Só fica na sua máquina com modelos locais do `ollama` nos dois papéis. Não há login. Leia [Dados e segurança](docs/dados-e-seguranca.md) antes de usar contratos reais.

Contratos, empresas e política deste repositório são fictícios. Licença [MIT](LICENSE).
