# Configuração

Tudo é definido por variáveis de ambiente. As opções `--modelo`, `--revisor` e `--demo` têm prioridade sobre elas. `--modelo` sozinho vale para os dois papéis, mesmo que `CONTRATO_LENS_REVIEW_MODEL` esteja definido.

| Variável | Padrão | Uso |
|---|---|---|
| `CONTRATO_LENS_MODEL` | nenhum | Modelo principal, `FORNECEDOR/MODELO` |
| `CONTRATO_LENS_REVIEW_MODEL` | o principal | Modelo do segundo revisor |
| `CONTRATO_LENS_BASE_URL` | nenhum | Endereço do fornecedor `custom` |
| `CONTRATO_LENS_API_KEY` | nenhum | Chave do fornecedor `custom`, se ele exigir |
| `CONTRATO_LENS_JSON_MODE` | `schema` | `object` para modelos que não aceitam esquema JSON; `text` para servidores que recusam os dois formatos |
| `CONTRATO_LENS_EFFORT` | o do fornecedor | Esforço de raciocínio, se o modelo aceitar |
| `CONTRATO_LENS_REVIEW_EFFORT` | o de cima | O mesmo, para o segundo revisor |
| `CONTRATO_LENS_MAX_TOKENS` | `32000` | Limite de tokens por resposta. Reduza se o modelo aceitar menos |
| `CONTRATO_LENS_DEMO` | `0` | `1` equivale a `--demo` |
| `CONTRATO_LENS_PLAYBOOK` | política de exemplo | YAML com a política da empresa |
| `CONTRATO_LENS_AUDIT_RATE` | `0.1` | Fração dos campos aceitos sorteada para conferência |
| `CONTRATO_LENS_DB` | `contrato_lens.db` | Banco SQLite. A demonstração usa outro arquivo |
| `CONTRATO_LENS_CACHE` | `.cache/contrato-lens` | Cópia local dos índices do Banco Central |

## Chaves

Para não deixar a chave no histórico do terminal, grave-a em um arquivo `.env`, que o git ignora:

```text
CONTRATO_LENS_MODEL=FORNECEDOR/MODELO
OPENAI_API_KEY=<SUA_CHAVE>
```

```bash
uv run --env-file .env contrato-lens analisar
```

Use a variável do fornecedor escolhido, listada no [README](../README.md#com-o-seu-modelo). Sem arquivo, `analisar` usa um contrato de exemplo.

## Outro fornecedor

`openai`, `google`, `ollama` e `custom` usam o mesmo adaptador, que fala Chat Completions. Para um servidor compatível:

```text
CONTRATO_LENS_MODEL=custom/NOME-DO-MODELO
CONTRATO_LENS_BASE_URL=https://ENDERECO/v1
CONTRATO_LENS_API_KEY=<SUA_CHAVE>
```

O endereço precisa ser `https`, ou `http` na própria máquina: um contrato não deve atravessar a rede sem criptografia. Só há um servidor `custom` por execução.

O suporte a esquema JSON varia de modelo para modelo. Se o fornecedor recusar o pedido, use `CONTRATO_LENS_JSON_MODE=object`: o esquema vai no texto do prompt. Se ainda recusar, use `text`. Em todos os casos a resposta é validada de novo pelo programa. O adaptador `anthropic` ignora essa variável: se a API recusar o esquema por ser grande demais, ele passa sozinho para o texto do prompt.

Trocar de modelo muda a qualidade. Os prompts são os mesmos para todos, então repita a [avaliação](avaliacao.md) antes de confiar no resultado.

## Lote

Com `anthropic` nos dois papéis, o lote usa a API de lotes do fornecedor e pode ser retomado se o processo cair. Com os demais, os contratos são analisados em paralelo, por chamadas diretas, sem retomada.
