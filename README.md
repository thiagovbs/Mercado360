# Mercado360

[![CI](https://github.com/thiagovbs/Mercado360/actions/workflows/ci.yml/badge.svg)](https://github.com/thiagovbs/Mercado360/actions/workflows/ci.yml)

**Gestão colaborativa de compras domésticas, offline-first e auto-hospedada.**

Em produção e utilizado em múltiplos dispositivos, o Mercado360 integra planejamento de compras, execução no supermercado e análise de despesas familiares. A PWA mantém a lista disponível sem conexão e sincroniza alterações quando o servidor volta a estar acessível.

A solução combina Lista Base permanente, lista compartilhada, carrinho, importação de NFC-e, conciliação de produtos e análise de gastos e preços. A arquitetura utiliza JavaScript ES5, Service Worker, IndexedDB, Flask, PostgreSQL e Docker Compose, com resolução determinística de conflitos por campo, idempotência e sincronização incremental.

---

## Como subir

No Raspberry Pi com PostgreSQL compartilhado, siga o [guia de implantação e atualização](DEPLOY-RASPBERRY-PI.md).
O `compose.yaml` usa o banco indicado em `DATABASE_URL` e oferece o proxy TLS no perfil `https`.

Para desenvolvimento com um banco isolado, use explicitamente `docker-compose.yml`.
Copie `.env.example` para `.env`, defina `SECRET_KEY` e `POSTGRES_PASSWORD` e
configure `DATABASE_URL` para o serviço `postgres` na porta interna 5432.

```sh
docker compose -f docker-compose.yml up -d --build
```

A API local fica em `http://localhost:8360`. A família usa a mesma origem
HTTPS para instalar e abrir a PWA offline.

### Desenvolvimento sem Docker

```powershell
python -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
backend\.venv\Scripts\python.exe backend\run_dev.py
```

Usa um SQLite em `backend/dev.db` e desliga o cache dos arquivos estáticos.
Serve para mexer no frontend; **não** exercita o lock de linha do PostgreSQL
usado na sincronização, então mudanças no `sync.py` merecem um teste no Docker.

### Testes

```powershell
backend\.venv\Scripts\python.exe -m pytest
```

Os testes cobrem autenticação, isolamento entre famílias, sincronização,
Lista Base, importação fiscal, conciliação e painéis. A suíte usa SQLite por padrão. Para testar
também a concorrência real, defina `TEST_DATABASE_URL` apontando para um
PostgreSQL **descartável**. A suíte cria e remove tabelas nesse banco.

A [CI automática](.github/workflows/ci.yml) roda em pushes e pull requests para `main`: Pytest com SQLite e PostgreSQL 16, sintaxe JavaScript, compatibilidade ES5, teste de resolução de conflitos e build Docker. Os testes de regressão fiscal incluem pagamentos múltiplos, modalidades distintas, código opcional, troco e rejeição de totais divergentes.

Os testes de navegador com Playwright (Chromium e WebKit) ficam em um [workflow E2E manual](.github/workflows/e2e.yml), independente da CI principal. Ambos usam runners Ubuntu 24.04 e são condicionados à visibilidade pública do repositório.

---

## HTTPS na rede de casa

**Sem HTTPS não existe offline.** O Service Worker — que é o que faz a lista
abrir com o servidor desligado — só é registrado pelo navegador em contexto
seguro. Em `http://192.168.40.8:8360` o Safari recusa o registro e a aplicação
vira um site comum: abre com rede, não abre sem.

Nenhuma autoridade pública emite certificado para um IP da rede local, então a
casa tem a sua própria autoridade. São quatro passos, feitos uma vez.

### 1. Fixe o endereço do servidor

No roteador, reserve o IP do Raspberry Pi por DHCP. O certificado é emitido para
endereços específicos; se o IP mudar, ele deixa de valer e tudo precisa ser
refeito.

### 2. Gere a autoridade e o certificado em uma instalação nova

Em uma atualização, reutilize os arquivos existentes em `certs/`. Para uma instalação nova, execute:

```sh
./scripts/make-local-ca.sh 192.168.40.8
```

Passe **todos** os endereços pelos quais a aplicação será acessada. O navegador
compara o que foi digitado na barra com a lista do certificado, e endereço de
fora da lista é recusado mesmo com a autoridade confiada:

```sh
./scripts/make-local-ca.sh 192.168.40.8 mercado360.local
```

Aparecem quatro arquivos em `certs/`. O que vai para os aparelhos é o
**`ca.crt`**; as duas chaves (`ca.key`, `server.key`) não saem do servidor e
estão no `.gitignore` — este repositório é público.

### 3. Suba com o proxy

Descomente `COMPOSE_PROFILES=https` no `.env` e:

```sh
docker compose up -d
```

Entra um nginx que termina o TLS e repassa para o gunicorn. A porta da API
deixa de ser publicada na rede: pela LAN só se chega por HTTPS, e quem digitar
o endereço sem `https://` é redirecionado.

### 4. Instale o `ca.crt` em cada aparelho

No aparelho, abra **`http://192.168.40.8/ca.crt`** no navegador, trocando pelo
IP do seu servidor. O proxy serve esse arquivo em texto claro de propósito: é
circular buscar por HTTPS justamente o certificado que falta para confiar no
HTTPS. O `ca.crt` é a parte pública da autoridade — o segredo é o `ca.key`, que
nunca sai do servidor.

Copiar o arquivo para dentro do aparelho por outros meios (SSH, pendrive) **não
instala nada**: o iOS só adiciona uma autoridade quando o arquivo é *aberto*
por um app do sistema. Se preferir não usar a URL, mande por e-mail e toque no
anexo — tem o mesmo efeito.

**iPhone e iPod (iOS):** abra o arquivo e aceite baixar o perfil. Depois vá em
**Ajustes → Geral → VPN e Gerenciamento de Dispositivo**, toque no perfil e
**Instalar**. Falta o passo que quase todo mundo esquece, e sem ele nada
funciona: **Ajustes → Geral → Sobre → Ajustes de Confiança do Certificado**, e
ligue a chave do "Mercado360 CA Local".

**Android:** **Configurações → Segurança → Criptografia e credenciais →
Instalar um certificado → Certificado CA**. O sistema avisa que a rede pode ser
monitorada; é o aviso padrão para qualquer autoridade instalada à mão.

Feito isso, abra `https://192.168.40.8` no aparelho, entre na conta e use
**Compartilhar → Adicionar à Tela de Início**. Abra uma vez pelo ícone novo
**ainda com rede**: no iOS o atalho da tela de início tem armazenamento
separado do Safari, e é nessa primeira abertura que o Service Worker baixa a
casca para dentro dele. Só depois disso o modo offline está valendo.

### Renovação

O certificado do servidor vale 820 dias — de propósito abaixo do limite de 825
que o iOS 13+ e o Chrome impõem. A autoridade vale 10 anos. Quando o
certificado vencer, rode o script de novo: ele **reaproveita** a autoridade
existente, então ninguém precisa reinstalar perfil nenhum. Basta reiniciar o
proxy.

---

## Como a família usa

1. A primeira pessoa cria a conta. Isso já cria a família e a lista padrão.
2. Em **Ajustes** aparece um código de convite de 6 caracteres.
3. A segunda pessoa cria a conta informando esse código — passa a ver e editar a
   mesma lista.
4. No iPhone/iPod: botão Compartilhar → "Adicionar à Tela de Início". No Android:
   menu do Chrome → "Instalar aplicativo". Antes disso, o `ca.crt` precisa estar
   instalado no aparelho — veja [HTTPS na rede de casa](#https-na-rede-de-casa).

Depois que todo mundo estiver cadastrado, feche o cadastro público trocando
`ALLOW_REGISTRATION=false` no `.env` e reiniciando a API. Quem já tem conta
continua entrando; ninguém novo consegue se cadastrar.

**Adicionar item:** escreva no campo de baixo. Um número no começo vira
quantidade — `3 Iogurte`, `1,5 kg Banana`. Número no meio ou no fim continua
fazendo parte do nome, porque em `Arroz 5kg` o `5kg` é a embalagem, não a
quantidade.

**Lista Base:** mantenha os produtos recorrentes em um catálogo permanente, selecione vários itens e use **Adicionar à lista atual** no início ou no final da listagem. A inclusão evita duplicidades e não remove os produtos do catálogo.

## Notas fiscais e histórico

1. Copie o texto da consulta da NFC-e da SEFAZ-RJ e cole em **Notas**.
2. Toque em **Conferir nota**. A aplicação pré-seleciona a associação reconhecida ou a primeira sugestão disponível, quando houver um item correspondente no carrinho ou na Lista Base. Se o mesmo nome estiver nas duas listas, ambas são selecionadas. Sem sugestão correspondente, a linha permanece sem vínculo.
3. Revise as seleções e ajuste as exceções. **Memorizar associação** é marcado automaticamente quando um vínculo é selecionado, inclusive manualmente, e pode ser desmarcado antes da importação. Ao remover todos os vínculos, a opção é desmarcada e desabilitada.
4. Toque em **Importar nota** para gravar a compra e as associações escolhidas. A mesma chave pode ser importada uma vez por família.
5. Em **Histórico**, abra uma compra para conferir os itens e os vínculos.

### Validação fiscal e pagamentos

O parser de texto (`backend/app/fiscal_text.py`) valida a chave de acesso, o CNPJ, a quantidade de linhas, a soma dos produtos, os descontos, o total líquido, a emissão, o protocolo e os pagamentos. Valores monetários são tratados com `Decimal`.

- Aceita pagamentos com ou sem prefixo numérico, inferindo o código fiscal de modalidades conhecidas quando omitido.
- Preserva múltiplos pagamentos individualmente, inclusive parcelas de uma mesma modalidade e combinações de modalidades diferentes.
- Confere a soma dos pagamentos menos o troco contra o valor líquido da nota. Divergências impedem a importação.
- Preserva linhas repetidas de produtos; cada linha fiscal é contabilizada separadamente.

A validação verifica a consistência dos dados copiados, não a autenticidade da nota junto à SEFAZ.

A importação, o histórico e os painéis precisam de conexão com o servidor.
A lista de compras continua disponível offline.

### Painel de gastos

O painel abre nos últimos 12 meses. Use os campos **De** e **Até** para
filtrar até 36 meses. Os valores por mês e estabelecimento usam o total pago
das notas. O ranking exibe até 20 produtos conciliados e também informa o
valor das linhas sem vínculo. Os descontos gerais entram no total da nota.
O ranking por produto considera apenas descontos discriminados nas linhas.

### Variação de preço por produto

No mesmo período, marque até oito produtos conciliados em **Variação de preço
por produto** e toque em **Comparar preços**. Cada ponto é o valor das linhas
do produto no mês, descontados os abatimentos discriminados, dividido pela
quantidade comprada. Unidades diferentes, como kg e unidade, aparecem em
séries separadas.

Meses sem compra aparecem como lacunas. Com pelo menos dois meses observados,
a legenda mostra a diferença percentual entre o primeiro e o último preço
do período. Em **Ver valores por mês**, consulte os números da série.

---

## Decisões arquiteturais

```mermaid
flowchart LR
    PWA[PWA ES5] --- SW[Service Worker]
    PWA --- IDB[IndexedDB e fila local]
    PWA <-->|HTTPS| N[Nginx TLS]
    N --> API[Flask e Gunicorn]
    API --> PG[(PostgreSQL)]
```

### Política de conflitos: last-writer-wins por campo, exclusão terminal

Está implementada em [`backend/app/merge.py`](backend/app/merge.py) e espelhada
em [`frontend/js/merge.js`](frontend/js/merge.js). **Mudança numa precisa ser
feita na outra** — é a única duplicação proposital do projeto, e existe porque
aparelho e servidor têm que chegar ao mesmo resultado sozinhos.

- Cada campo (`name`, `quantity`, `unit`, `note`, `checked`) carrega seu próprio
  relógio `{t, d}`: instante ISO em UTC e identificador do aparelho que escreveu.
  Só vence quem tem relógio mais novo. Dois aparelhos editando campos
  **diferentes** do mesmo item não se atropelam.
- Empate exato de milissegundo é desempatado pela comparação do `device_id`.
  Arbitrário, mas igual nos dois lados.
- **Exclusão é terminal.** Remover vence qualquer edição concorrente, em qualquer
  ordem de chegada, e o item não ressuscita. Numa lista de compras é o
  comportamento menos surpreendente: quem tirou da lista tirou de propósito. O
  preço é que uma edição feita offline depois da exclusão se perde — a tela avisa
  que o item foi removido.
- **A hora de chegada ao servidor nunca é usada para ordenar.** Vale sempre o
  relógio de quem escreveu. Uma edição feita às 10h e sincronizada às 18h
  continua valendo como 10h.
- O relógio do aparelho pode estar torto. O cliente mede a diferença contra o
  `server_time` de cada sincronização e corrige a partir daí.

### Tratamento dos itens comprados

Marcar um item **não** o tira da lista: ele vai para a seção "No carrinho", onde
todo mundo da família vê o que já foi pego. O botão "Limpar" remove os marcados
de uma vez, e isso é uma exclusão comum — propaga para os outros aparelhos.

Importar uma nota registra a despesa e preserva o estado do carrinho.

### Retenção dos dados locais ao sair

"Sair desta conta" apaga a cópia local inteira do aparelho. Se houver operações
na fila, a aplicação diz quantas são e que elas serão descartadas, e espera a
confirmação.

### Acesso externo: rede local

A aplicação é auto-hospedada e não expõe o serviço à internet. A escolha reduz a superfície de exposição e elimina a dependência de clientes VPN nos dispositivos. O trade-off é a sincronização eventual: fora da rede, a lista permanece utilizável e as operações são enviadas ao retornar à conectividade com o servidor.

---

## Como a sincronização funciona

Um ciclo inteiro cabe numa requisição:

```
POST /api/v1/sync
{ household_id, device_id, cursor, operations: [...] }
->
{ results: [...], changes: { lists, items }, cursor, server_time }
```

- **Fila local.** Toda alteração é aplicada na tela e enfileirada no mesmo passo,
  e só então persistida. A tela nunca espera a rede.
- **Idempotência.** Cada operação tem um `op_id` que o servidor guarda. A
  operação só sai da fila local depois que o servidor confirma esse `op_id`;
  reenviar o mesmo lote (timeout, aba fechada no meio) não duplica nada.
- **Cursor.** Cada família tem um contador monotônico. O aparelho guarda o maior
  número que já viu e pede só o que vier depois — nunca a lista inteira. Tomar o
  lock da linha da família também serializa sincronizações concorrentes.
- **Exclusão lógica.** Nada é apagado de verdade: senão um aparelho offline não
  teria como descobrir que o item sumiu.
- **Quando sincroniza:** na abertura, ao voltar para o primeiro plano
  (`visibilitychange` e `pageshow`), ao recuperar conexão, 1,5 s depois de cada
  alteração e a cada 20 s com a aplicação aberta. Em erro, recuo progressivo até
  60 s.
- **Não existe Background Sync.** O Safari do iOS 12 não tem. Nada aqui depende
  de sincronizar com a aplicação fechada; o que está na fila espera a próxima
  abertura, e a pílula no topo diz quantas alterações estão pendentes.

### Estados que a pílula mostra

| Estado | Significa |
|---|---|
| Em dia | Tudo que foi feito aqui já está no servidor |
| Sincronizando | Enviando ou recebendo agora |
| N pendentes | Alterações salvas aqui, ainda não enviadas |
| Offline | O aparelho está sem rede |
| Sem servidor | O aparelho tem rede, o servidor não responde |
| Entre de novo | Token expirado ou revogado — a fila local continua intacta |

---

## Associação de nota fiscal a item

A nota diz `ARROZ TIO JOAO TP1 5KG`. A lista diz `Arroz`. Ligar os dois é o que
permite saber quanto se gastou com arroz sem obrigar ninguém a cadastrar
produto antes de comprar.

Está em [`backend/app/matching.py`](backend/app/matching.py), separado dos
endpoints de propósito: a regra precisa continuar testável sem subir aplicação
nem banco.

### A regra central

**Sugestão não é confirmação.** O motor distingue evidências aprendidas de similaridade com nomes da lista. A interface pré-seleciona a associação reconhecida ou a primeira sugestão, mas só grava os vínculos quando a pessoa confirma a importação.

O motivo é concreto: `LEITE CONDENSADO` contém `Leite` inteiro e marca 100 em
qualquer medida de similaridade por tokens. Associar automaticamente colocaria
leite condensado na conta do leite para sempre, em silêncio. Separar
`CONDENSADO` (muda o produto) de `TIO JOAO` (é só a marca) exige saber quais
palavras são marca — e isso o sistema não sabe no primeiro uso.

O fluxo combina aprendizado persistente de aliases por família e revisão humana. Quando a opção de memorizar está marcada, a confirmação da importação registra a associação para notas futuras. Assim, a tarefa evolui de associação manual para revisão de exceções, sem depender de serviços externos de IA. Como sugestões por similaridade também podem ser pré-selecionadas, a revisão antes de importar é importante.

### Ordem de evidência

| Evidência | Resultado |
|---|---|
| GTIN já associado | associação reconhecida |
| Código interno + CNPJ da loja | associação reconhecida |
| Descrição idêntica a uma confirmada | associação reconhecida |
| Parecida com uma descrição confirmada (≥ 90, com folga sobre a segunda) | associação reconhecida |
| Parecida com um nome que está na lista | sugestão pré-selecionável, sujeita a revisão |
| Nada acima de 70 | não sugere nada |

O código interno só vale dentro do mesmo estabelecimento: o código 7 de um
mercado não tem relação com o código 7 de outro.

A medida é extraída da descrição **antes** da comparação — `5KG` contra `2KG` é
o mesmo produto em outra embalagem — e devolvida à parte, convertida para kg ou
litro quando a conversão é confiável. Pacote, caixa e dúzia não convertem para
nada, e isso fica explícito em vez de virar um número inventado.

Abreviação só é expandida quando tem uma leitura possível. `LT` (litro ou
lata), `SAB` (sabão ou sabonete) e `COND` (condensado ou condicionador) ficam
como estão: expandir errado apaga o texto original e o erro vira permanente.

### Endpoints

```
POST   /api/v1/households/<id>/match          classifica linhas, não grava nada
POST   /api/v1/households/<id>/aliases        confirma; upsert, então corrigir é o mesmo gesto
GET    /api/v1/households/<id>/aliases        lista o que a família ensinou
DELETE /api/v1/households/<id>/aliases/<id>   esquece uma associação errada
```

### A chave de acesso

`app/access_key.py` lê os 44 dígitos e confere o dígito verificador antes de a
nota virar registro. Serve a duas coisas: pegar erro de digitação na hora —
quem digita 44 dígitos erra — e identificar a nota, já que a chave é única por
documento e é por ela que se descobre que uma nota já foi lançada.

A chave carrega estado, mês, CNPJ do emitente, modelo, série e número, e o
módulo devolve esses campos mesmo quando o verificador não fecha: mostrar
"isso aqui diz nota do RJ, de dezembro" ajuda a pessoa a achar o dígito errado.

O cálculo foi conferido contra os casos de teste da
[`nfelib`](https://github.com/rednaxelbr/nfelib) e contra a implementação do
crate [`dfe`](https://docs.rs/crate/dfe/0.5.1/source/src/nfe/common/chave_acesso.rs).
Sem uma chave sabidamente boa vinda de fora, um validador de dígito verificador
só prova que concorda consigo mesmo.

Uma limitação é deliberada: **chave com letra é recusada.** O CNPJ alfanumérico
mantém as 44 posições, mas muda o cálculo do verificador. Aplicar a regra antiga
declararia inválida uma chave boa, o que é pior que recusar dizendo o motivo.

O fluxo atual recebe o texto já copiado da consulta da SEFAZ-RJ. A PWA
ainda não oferece captura por câmera, consulta a partir do QR ou importação
de XML. A validação usa os dados extraídos do texto.

### API fiscal

As rotas abaixo usam o prefixo `/api/v1/households/<id>/fiscal` e exigem
participação na família.

| Método | Rota | Uso |
|---|---|---|
| POST | `/receipts/preview` | Valida o texto e sugere associações por linha |
| POST | `/receipts` | Importa a nota e grava as conciliações confirmadas |
| GET | `/receipts` | Lista o histórico paginado |
| GET | `/receipts/<receipt_id>` | Abre o detalhe de uma nota |
| GET | `/dashboard` | Agrega gastos no período |
| GET | `/dashboard/prices` | Compara preços no período pelos parâmetros `product` |

Os painéis usam `from` e `to` no formato `AAAA-MM`, com os dois meses
incluídos e referência ao fuso de São Paulo. As tabelas fiscais são criadas
nas revisões Alembic `0004` e `0005`. Os painéis consultam essas tabelas.

---

## Decisões técnicas e o motivo

**Frontend em ES5 puro, sem bundler.** Nenhuma etapa de build é uma etapa a
menos para quebrar no Safari 12. Os arquivos em `frontend/js/` são carregados
diretamente, na ordem declarada no `index.html`.

**Backend serve a PWA.** Uma origem só: sem CORS, escopo de Service Worker na
raiz e um único certificado para validar no iOS 12.

**Fonte auto-hospedada** (`frontend/fonts/`, Archivo, ~43 KB em três pesos). A
aplicação abre sem rede; depender do Google Fonts em runtime quebraria isso — e
evita mandar o IP da família para um terceiro a cada abertura.

**Persistência em snapshot único.** `frontend/js/storage.js` grava itens e fila
juntos num `put` só. Como o `put` é atômico, nunca existe um estado em que o item
foi aplicado mas a operação se perdeu. No boot há um *probe*: escreve e lê de
volta; se o IndexedDB falhar, cai para localStorage; se esse também falhar, roda
em memória e a tela avisa.

**Service Worker com stale-while-revalidate.** Devolve o cache na hora (é isso
que faz abrir sem rede) e atualiza por baixo. Cache-first puro deixaria o iPod
preso para sempre na primeira versão instalada.

**Senhas com scrypt** (Werkzeug), token JWT de 90 dias com `token_version` —
trocar a senha derruba as sessões de todos os aparelhos.

**Isolamento por família** em `require_membership`, chamado em toda leitura e
escrita. É o único ponto de fronteira entre famílias.

**`Numeric` para quantidades**, nunca float.

---

## Limites técnicos e evolução

O Mercado360 está em produção e foi utilizado em múltiplos dispositivos. A arquitetura prioriza disponibilidade offline, consistência eventual e compatibilidade com navegadores legados.

- **Persistência local:** a retenção dos dados depende das políticas de armazenamento do navegador e do sistema operacional. A aplicação sinaliza falhas de persistência.
- **Conciliação fiscal:** os limiares de similaridade podem ser refinados com a ampliação do histórico de compras. A confirmação humana e as associações aprendidas reduzem o risco de vínculos incorretos.
- **Escopo fiscal:** importação de texto da NFC-e da SEFAZ-RJ; consulta automática por QR Code e importação XML não integram o fluxo atual.
- **Conectividade:** a lista funciona offline; importação fiscal, histórico e painéis exigem acesso ao servidor. A sincronização ocorre quando a conexão é restabelecida.

---

## Estrutura

```
backend/
  app/
    __init__.py     create_app, serve a PWA, cabeçalhos de cache
    config.py       configuração por ambiente
    models.py       users, households, listas, itens, operações
    merge.py        REGRA DE CONFLITO (gêmeo de frontend/js/merge.js)
    matching.py     associa descrição fiscal a item genérico
    access_key.py   lê e confere a chave de acesso da NF-e/NFC-e
    aliases.py      endpoints de sugestão e aprendizado
    fiscal.py       importação, conciliação, histórico e painéis fiscais
    fiscal_models.py modelos das notas, pagamentos, itens e vínculos
    fiscal_text.py  leitor de texto da NFC-e da SEFAZ-RJ
    changes.py      cursor de sincronização por família
    security.py     senha, token, isolamento por família
    auth.py         cadastro, login, convite, membros, listas
    sync.py         POST /api/v1/sync
  migrations/       Alembic
  tests/            suíte de testes
frontend/
  index.html        casca + sprite de ícones
  sw.js             Service Worker
  css/app.css       tema claro/escuro, contraste conferido em AA
  js/
    merge.js        REGRA DE CONFLITO (gêmeo de backend/app/merge.py)
    storage.js      IndexedDB -> localStorage -> memória
    api.js          XMLHttpRequest (tem timeout nativo; fetch não tem)
    store.js        estado, fila e mutações
    sync.js         motor de sincronização
    ui.js           renderização
    fiscal.js       tela de notas, histórico e gráficos
    app.js          boot, sessão, tema
nginx/
  mercado360.conf   terminação TLS para a rede de casa (perfil "https")
scripts/
  make_icons.py     gera os ícones da PWA sem dependência de imagem
  make-local-ca.sh  gera a CA da casa e o certificado do servidor
certs/              gerado pelo script; fora do git (contém chaves privadas)
```
