# Dados e segurança

## O que sai da sua máquina

| Destino | O que é enviado | Quando |
|---|---|---|
| Fornecedor de cada modelo | Texto integral do contrato | Em cada análise. Se o segundo revisor for de outro fornecedor, os dois recebem. Com modelos locais do `ollama`, fica na sua máquina |
| Banco Central | Código da série e duas datas | Ao calcular um reajuste |
| PNCP | Período de busca ou número de controle | Ao listar ou baixar contratos públicos |

Dados pessoais de um contrato seu não são mascarados antes do envio ao modelo, porque isso quebraria a conferência das citações. Verifique base legal, contrato e retenção do fornecedor antes de usar dados reais.

## O que fica guardado

Contratos, relatórios e decisões ficam em SQLite, **sem criptografia**. O botão de exclusão apaga os três. O diário do lote guarda só hashes e identificadores. Os logs não registram o texto do contrato e mascaram CPF, CNPJ e e-mail.

## Proteções

- O servidor escuta em `127.0.0.1` e recusa outros nomes de host. **Não há autenticação**: para uso em equipe, coloque um proxy com login na frente. O nome de quem revisa é declarado, não verificado.
- O contrato é tratado como dado: vai delimitado no prompt, o modelo não tem ferramentas e a saída é presa a um esquema. A triagem de texto suspeito é uma rede extra e deixa passar casos sutis.
- A interface monta todo o conteúdo como texto, nunca como HTML, sob uma política que só aceita recursos locais.
- Fontes públicas: só HTTPS e dois endereços fixos; redirecionamento para outro lugar é recusado. PDF tem limite de 10 MB, 200 páginas e 400 mil caracteres.

## Fontes públicas

| | Banco Central (SGS) | PNCP |
|---|---|---|
| Conteúdo | Variação mensal do IPCA (433), IGP-M (189) e INPC (188) | Registro e PDF de contratos públicos |
| Cadastro | Não exige | Não exige para consulta |
| Termos | O [portal de dados abertos](https://dadosabertos.bcb.gov.br) publica séries do SGS sob ODbL; não localizamos a página das três séries usadas. O IGP-M é calculado pela FGV: confira os termos dela antes de uso comercial | O [portal](https://www.gov.br/pncp/pt-br/pncp/perguntas-e-respostas) declara acesso público, gratuito e aberto a reutilização |
| Atualização | Mensal, com cópia local por 24 horas | A cada consulta |

Se uma fonte falha, o programa informa qual e não mostra valor. São no máximo três tentativas, respeitando o tempo de espera pedido pelo servidor.

Dos contratos do PNCP, o programa descarta o nome e o documento do fornecedor no registro, recusa contratos com pessoa física e mascara CPF, CNPJ e e-mail no texto antes da análise. **Nomes escritos no PDF não são mascarados** e podem aparecer nas citações.
