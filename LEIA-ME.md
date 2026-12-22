# Check do Pico

Site de previsão de ondas por nome de praia. O GitHub busca a previsão 4 vezes por dia e publica o site sozinho.

## O que tem aqui

| Arquivo | Para que serve |
| --- | --- |
| `.github/workflows/atualizar.yml` | A rotina: horários, busca da previsão e publicação |
| `atualizar.py` | Baixa a previsão da NOAA, monta `site/dados/previsao.json` e os gráficos de `site/dados/horas/` |
| `requirements.txt` | Programas que o `atualizar.py` usa |
| `site/index.html` | O site |
| `seo.py` | Gera as páginas de busca (uma por pico, cidade e estado), o sitemap, o `robots.txt` e o `llms.txt` |
| `site/praias.json` | As 512 praias: nome, cidade, posição e para onde a praia olha |
| `site/capa.jpg` | Imagem que aparece ao mandar o link no WhatsApp |
| `site/icone*`, `site/app.webmanifest` | Ícones, inclusive para a tela inicial do celular |

O `site/dados/previsao.json` não fica no repositório. Ele é criado a cada rodada e vai direto para o ar. O mesmo vale para a pasta `site/dados/horas/`, com um arquivo por ponto de mar (cerca de 4 KB cada), que é o que alimenta o gráfico de hora em hora. O celular só baixa o arquivo do pico que a pessoa abriu.

## Páginas de busca (SEO e GEO)

O `seo.py` roda logo depois do `atualizar.py`, na mesma rotina, e escreve dentro de `site/`:

| Endereço | O que é |
| --- | --- |
| `/previsao-de-ondas/` | Índice do Brasil, estado por estado |
| `/previsao-de-ondas/<estado>/` | Uma página por estado, com as cidades e onde está melhor hoje |
| `/previsao-de-ondas/<estado>/<cidade>/` | Uma página por cidade, com os picos lado a lado |
| `/previsao-de-ondas/<estado>/<cidade>/<praia>/` | Uma página por pico: resposta do dia, 5 dias, de onde a ondulação entra, picos vizinhos |
| `.../<praia>/index.md` | A mesma página em Markdown, para ChatGPT, Claude, Perplexity e outros agentes lerem |
| `/sitemap.xml` | Mapa do site, dividido por tipo de página |
| `/robots.txt` | Libera os buscadores e as IAs de busca |
| `/llms.txt` | Resumo do site, das regras e das fontes, para as IAs de busca |

Nada disso fica no repositório: é criado a cada rodada, como o `previsao.json`.

As páginas mostram os mesmos `DIAS_LIVRES` dias que o site mostra para quem não se cadastrou,
e levam para o check completo. As contas (nota, energia, terral ou maral, swell ou onda de vento)
são as mesmas do `site/index.html`: se mudar a regra lá, mude aqui também.

Praia com `aproximada: true` ganha página, mas com `noindex` e fora do sitemap, para não soltar
300 páginas parecidas de uma vez. Quando a posição for conferida, tire o `aproximada` do
`praias.json` ou rode com `CDP_SEO_TUDO=1`.

Para rodar na mão, depois do `atualizar.py`:

```
CDP_URL=https://checkdopico.com.br python seo.py
```

## Como colocar no ar

1. Crie um repositório **público** no GitHub chamado `check-do-pico`, com a opção **Add README** ligada.
2. Em **Add file > Upload files**, arraste tudo o que está dentro da pasta `subir` e clique em **Commit changes**.
3. Em **Settings > Pages**, no campo **Source**, escolha **GitHub Actions**.
4. Em **Add file > Create new file**, escreva o nome `.github/workflows/atualizar.yml`, cole o conteúdo do arquivo `atualizar.yml` e clique em **Commit changes**. Isso já dispara a primeira atualização.
5. Na aba **Actions**, espere o sinal verde. O endereço é `https://SEU-USUARIO.github.io/check-do-pico/`.

## Quando atualiza

Às 2h37, 8h37, 14h37 e 20h37 de Brasília. O GitHub às vezes atrasa alguns minutos. Para forçar: aba **Actions > Atualizar previsão e publicar > Run workflow**.

Se a busca falhar, nada é publicado e o site continua com a última previsão boa. Depois de 30 horas sem atualizar, a página mostra um aviso. O GitHub também manda email para o dono quando a rotina falha.

## Corrigir ou incluir uma praia

Abra `site/praias.json` no GitHub, clique no lápis, edite e salve. O site se atualiza sozinho. Cada praia é uma linha:

- `id`: não pode repetir
- `nome`, `cidade`, `uf`
- `lat`, `lon`: posição da praia, com ponto decimal
- `olha`: direção do mar visto da areia, em graus (0 norte, 90 leste, 180 sul, 270 oeste)
- `abertura`: 18 números, um a cada 20 graus a partir do norte. 2 é mar aberto, 1 é mar que encontra terra entre 2 e 25 km, 0 é terra logo na frente
- `apelidos`: outros nomes pelos quais ela é buscada
- `aproximada`: `true` quando a posição é aproximada

Para incluir uma praia, copie a linha da vizinha mais parecida e troque `id`, `nome`, `cidade`, `lat` e `lon`.

## Cadastro e dias liberados

- Quem se cadastra vê a previsão completa. O navegador guarda isso e não pede de novo.
- Quem toca em **Não quero me cadastrar** vê 5 dias, contando hoje. A tela de cadastro volta na próxima visita.
- Para mudar o número de dias, altere `DIAS_LIVRES` em `site/index.html` e troque o "5 dias" nos textos da tela de cadastro.
- O limite vale para a tela do site. O arquivo `dados/previsao.json` continua público e completo.

## Domínio próprio

Em **Settings > Pages > Custom domain**, escreva o domínio (exemplo: `www.seudominio.com.br`). No painel onde o domínio foi comprado, crie um registro **CNAME** com nome `www` apontando para `SEU-USUARIO.github.io`. Quando o GitHub liberar, marque **Enforce HTTPS** e rode a rotina uma vez, para a prévia do WhatsApp usar o endereço novo.

## De onde vêm os dados

- Ondas, vento, pressão e temperatura da água: modelos GFS e GFS-Wave da NOAA (Estados Unidos), dados abertos. O site mostra leituras tratadas, não o dado original, e não é um produto da NOAA.
- Segunda opinião de altura e período: ECMWF Open Data, licença CC BY 4.0. O crédito no rodapé é obrigatório.
- Posição e direção das praias: OpenStreetMap, licença ODbL. O crédito no rodapé é obrigatório.
- Parte dos nomes e posições: [Surf Dawn](https://github.com/scgm11/surf-dawn-data). O projeto diz que os dados são públicos, mas não traz uma licença. Peça autorização ao autor antes de divulgar o site.

## Hora a hora

Ao abrir um pico, abaixo da faixa de dias aparecem dois gráficos do dia escolhido: força da onda em metros e força do vento em km/h, com a rajada atrás. Embaixo de cada barra, a seta mostra de onde vem. As barras são de 3 em 3 horas, que é o passo do modelo da NOAA, e a escala é a mesma em todos os dias daquele pico, para dar para comparar de olho ao trocar de dia.

- As horas de noite ficam com fundo cinza. O nascer e o pôr do sol são calculados para a posição da praia, sem tabela nenhuma.
- A linha laranja marca a hora de agora.
- Tocar numa hora troca a ficha inteira: altura, bússola, vento e o recado do WhatsApp.
- Swell separado da vaga, pressão e modelo europeu só existem nas leituras das 9h e das 15h. Quando a hora aberta é outra, a seção diz de qual hora é o dado.

## Limites

- A previsão vai até 16 dias, com leitura às 9h e às 15h de Brasília. Até o 5º dia dá para planejar, do 6º ao 10º é tendência e daí em diante é só indicação.
- O modelo calcula a onda em mar aberto, num ponto a até 35 km da praia. Fundo, pedra, ilha e boca de rio mudam o que chega na areia.
- Cerca de 300 praias têm posição aproximada.
- Não use para segurança no mar. Para isso valem os avisos da Marinha do Brasil.
