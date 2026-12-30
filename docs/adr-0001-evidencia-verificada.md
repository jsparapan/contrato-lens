# ADR 1: evidência verificada em código e repetição só do que tem conserto

Status: aceito

## Contexto

Um relatório de contrato só serve ao advogado se ele puder confiar no que lê. Pedir ao modelo que não invente reduz o problema, mas não o elimina, e não há como saber quando ele falhou. Ao mesmo tempo, pedir de novo até a resposta parecer completa ensina o modelo a preencher lacunas.

## Decisão

1. Todo campo encontrado e todo achado traz citações literais. O código localiza cada uma no texto e guarda posição, linha, página e cláusula.
2. Números, datas e nomes extraídos precisam aparecer nas citações. O modelo não calcula valores.
3. Cada problema de validação declara se é corrigível. Citação errada, data inválida e soma que não fecha voltam ao modelo com o erro específico. Ausência e contradição do próprio contrato não voltam.
4. São no máximo três respostas por etapa. Se os mesmos erros se repetem, a etapa para. Fica a resposta com menos erros.
5. O tipo `Finding` recusa um achado sem citação e sem registro de ausência.

## Alternativas

- **Citações nativas da API.** Dão a posição sem busca, mas são incompatíveis com `output_config.format`, e o esquema é o centro do projeto.
- **Busca aproximada.** Recuperaria citações quase certas, mas aceitaria a paráfrase que muda "poderá" para "deverá".
- **Repetir também o que veio ausente.** Pode recuperar omissões, mas aumenta a pressão para inventar. Em vez disso, o código procura termos relacionados e avisa uma pessoa.

## Consequências

- O validador não percebe a interpretação errada de um trecho verdadeiro. A avaliação offline mostra esse limite, que fica com o segundo revisor e a fila humana.
- Uma citação com erro de digitação do modelo custa uma chamada a mais.
- Contratos com números só por extenso acima de noventa e nove geram revisões desnecessárias.
