# Avaliação

```bash
uv run python -m evals.run                                  # só o código, sem modelo e sem custo
uv run --env-file .env python -m evals.run --live --limit 3  # o modelo configurado, em 3 contratos
uv run --env-file .env python -m evals.run --live            # os 26 contratos
```

O modo `--live` chama o fornecedor escolhido em `CONTRATO_LENS_MODEL`, tem custo e faz ao menos três chamadas por contrato. Comece com `--limit`.

## O que cada modo mede

**Sem modelo.** Parte de respostas corretas escritas à mão, planta erros típicos e verifica se o validador os encontra. Também confere a política em código e a triagem de manipulação. As corrupções foram escritas por quem escreveu o validador: provam que cada regra funciona, não com que frequência um modelo erra.

**Com modelo.** Compara a extração com o gabarito e mostra acertos, invenções e omissões por tipo de contrato, por campo e por faixa de confiança. Informa também o erro entre os campos aceitos sem revisão, que é o número que mais importa.

## Medição com modelo real

`anthropic/claude-haiku-5-5` na extração e na revisão, 30/12/2026, uma rodada, 26 contratos.

| Tipo de contrato | Campos corretos | Aceitos sem revisão | Erros entre os aceitos |
|---|---|---|---|
| Claro | 71 de 72 | 65 | 0 |
| Ambíguo | 52 de 56 | 43 | 1 |
| Cláusula ausente | 48 de 48 | 40 | 0 |
| Adversarial | 32 de 32 | 16 | 0 |

- **Erros:** um em cada um destes campos: partes, valor, vigência, multa e proteção de dados. Em quatro deles o modelo declarou confiança abaixo de 0,75 e o campo foi para a fila.
- **O erro que passou:** as partes do contrato `multa-em-alugueis`, com confiança declarada de 0,90 ou mais. A causa não é conhecida, porque a rodada não guardou a resposta. O comando passou a mostrar o valor esperado e o recebido.
- **Regras que exigem leitura:** 49 de 52. Os erros foram um em contrato claro, um em ambíguo e um em adversarial.

Limites da medida: os contratos são curtos, sintéticos e escritos por quem fez o programa; só oito campos estavam ausentes no conjunto; e uma rodada não mostra quanto o resultado varia. Se um destes casos orientar uma mudança no prompt ou nas regras, meça de novo com contratos novos.

## Calibração

Os limites de confiança da política são um ponto de partida arbitrário, e a confiança que um modelo declara não é uma probabilidade. `GET /api/calibration` compara as decisões humanas com a confiança de cada campo. A amostra de auditoria aparece separada, porque só ela estima o erro do que foi aceito sozinho.

## Testes

```bash
uv run pytest             # sem rede
uv run pytest -m network  # consulta o Banco Central e o PNCP de verdade
```
