# Configuração

Tudo é definido por variáveis de ambiente. As opções `--modelo`, `--revisor` e `--demo` têm prioridade sobre elas. `--modelo` sozinho vale para os dois papéis, mesmo que `CONTRATO_LENS_REVIEW_MODEL` esteja definido.

| Variável | Padrão | Uso |
|---|---|---|
| `CONTRATO_LENS_MODEL` | nenhum | Modelo principal, `FORNECEDOR/MODELO` |
| `CONTRATO_LENS_REVIEW_MODEL` | o principal | Modelo do segundo revisor |
| `CONTRATO_LENS_BASE_URL` | nenhum | Endereço do fornecedor `custom` |
| `CONTRATO_LENS_API_KEY` | nenhum | Chave do fornecedor `custom`, se ele exigir |
| `CONTRATO_LENS_OLLAMA_HOST` | `127.0.0.1` | Onde está o Ollama. Só aceita esta máquina ou `ollama`, o serviço do `docker-compose.yml` |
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
uv run --env-file .env contrato-lens
```

Use a variável do fornecedor escolhido, listada no [README](../README.md#com-o-seu-modelo).

## Modelo local

A interface lista os modelos do Ollama que rodam na sua máquina; os que rodam na nuvem dele ficam de fora. O modelo escolhido na tela vale para os dois papéis e volta ao configurado quando a página é recarregada. O esforço de raciocínio configurado não se aplica a ele.

O contexto padrão do Ollama pode ser de só 4 mil tokens, o que **não comporta um contrato**: parte do texto pode ser ignorada, e uma cláusula existente aparecer como ausente. O programa não consegue verificar esse limite. O `docker-compose.yml` já usa 16 mil. Sem Docker, defina `OLLAMA_CONTEXT_LENGTH` ou ajuste nas configurações do Ollama, e confira com `ollama ps`. Contratos longos pedem 32 mil ou mais, o que exige mais memória.

### Com Docker

```bash
docker compose up        # interface, Ollama e modelo local
docker compose up app    # só a interface, com o modelo remoto do .env
docker compose down      # desliga; contratos e modelos continuam guardados
```

O compose lê o arquivo `.env`, se existir. Além das variáveis acima, aceita `CONTRATO_LENS_LOCAL_MODEL` (padrão `qwen3:4b-instruct`) e `OLLAMA_CONTEXT_LENGTH` (padrão `16384`). Sem `CONTRATO_LENS_MODEL`, o modelo local é o principal. Os contratos analisados no contêiner ficam em um volume do Docker, separados dos analisados com `uv run`.

Reserve ao menos 6 GB de memória livre para o Docker: o modelo padrão usa cerca de 5 GB. O compose roda só no processador, e isso é lento: um contrato de exemplo levou 13 minutos em um computador sem placa de vídeo. Prefira modelos que respondem direto, como os `instruct`. O `qwen3:4b`, que raciocina antes de responder, não terminou a primeira das três respostas em 10 minutos. O programa espera até 30 minutos por resposta de um modelo local.

A qualidade dos modelos locais não foi medida neste projeto. Rode a [avaliação](avaliacao.md) antes de confiar no resultado.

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
