# Mercado360

[![CI](https://github.com/thiagovbs/Mercado360/actions/workflows/ci.yml/badge.svg)](https://github.com/thiagovbs/Mercado360/actions/workflows/ci.yml)

**Gestão colaborativa de compras domésticas, offline-first e auto-hospedada.**

O Mercado360 centraliza o planejamento das compras, a execução no supermercado e a análise de despesas da família. A aplicação está em produção, em um Raspberry Pi, e foi utilizada em múltiplos dispositivos. A experiência é oferecida como Progressive Web App (PWA), sem exigir aplicativos nativos.

## Problema e proposta de valor

Listas de compras convencionais frequentemente dependem de conectividade contínua, não conciliam alterações simultâneas e não relacionam o planejamento ao consumo efetivo. O Mercado360 resolve esses problemas com uma lista compartilhada que permanece utilizável sem acesso ao servidor, sincronização posterior e histórico financeiro baseado em documentos fiscais.

- **Planejamento:** Lista Base permanente, pesquisa, seleção múltipla e inclusão sem duplicidade na lista atual.
- **Execução:** lista colaborativa, quantidades, unidades, observações e controle de itens no carrinho, inclusive offline.
- **Conciliação:** importação de NFC-e, associação dos produtos fiscais aos itens planejados e aprendizado de associações confirmadas.
- **Análise:** histórico de compras, gastos por período e estabelecimento, ranking de produtos e evolução de preços.
- **Privacidade:** dados hospedados na infraestrutura doméstica, sem dependência de serviços externos para o funcionamento cotidiano.

## Arquitetura da solução

```mermaid
flowchart LR
    subgraph D["Dispositivos da família"]
        PWA["PWA · HTML / CSS / JavaScript ES5"]
        SW["Service Worker · Cache"]
        DBL["IndexedDB · Estado e fila local"]
        PWA --- SW
        PWA --- DBL
    end
    subgraph S["Infraestrutura auto-hospedada"]
        N["Nginx · TLS"]
        API["Flask / Gunicorn · API REST e PWA"]
        PG[("PostgreSQL 16")]
        N --> API --> PG
    end
    PWA <-->|HTTPS · sincronização incremental| N
```

A solução utiliza um backend modular, com separação entre autenticação, sincronização, regras de conflito, conciliação e processamento fiscal. A mesma origem HTTPS entrega a interface e a API, simplificando a segurança, o escopo do Service Worker e a implantação.

| Camada | Tecnologia | Motivação |
|---|---|---|
| Interface | HTML, CSS, JavaScript ES5 | Compatibilidade com navegadores modernos e legados, incluindo Safari 12 |
| Offline | Service Worker, IndexedDB | Disponibilidade local e persistência da fila de operações |
| API | Python, Flask, Gunicorn | Backend modular e contratos REST |
| Dados | PostgreSQL 16, SQLAlchemy, Alembic | Integridade transacional, concorrência e evolução do schema |
| Conciliação | RapidFuzz e regras determinísticas | Sugestões explicáveis e aprendizado por confirmação |
| Infraestrutura | Docker Compose, Nginx, TLS | Implantação reproduzível e acesso seguro na rede local |
| Qualidade | Pytest, Playwright, GitHub Actions | Validação automatizada de regressões e build |

## Decisões arquiteturais

| Desafio | Decisão | Trade-off |
|---|---|---|
| Conectividade intermitente | Offline-first, estado local e fila persistente | Sincronização eventual, não instantânea |
| Alterações concorrentes | Last-writer-wins por campo, desempate determinístico e exclusão terminal | Edições concorrentes do mesmo campo podem ser descartadas |
| Reenvio após falha | Idempotência por identificador de operação | Necessidade de registrar operações processadas |
| Sincronização eficiente | Cursor monotônico por família e envio incremental | Controle de sequência e retenção de exclusões lógicas |
| Compatibilidade | ES5 sem bundler e sincronização em primeiro plano | Não depender de Background Sync ou APIs exclusivas de navegadores recentes |
| Segurança e privacidade | TLS local, autenticação e isolamento por família | Instalação inicial da CA nos dispositivos |
| Identificação fiscal | Evidência aprendida e confirmação humana | Associação inicial pode exigir intervenção |
| Acesso remoto | Rede local, sem exposição pública do serviço | Alterações feitas fora da rede sincronizam ao reconectar |

### Sincronização e consistência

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

**Semelhança de texto nunca associa sozinha.** Ela sugere; quem confirma é a
pessoa. Só evidência aprendida associa automaticamente.

O motivo é concreto: `LEITE CONDENSADO` contém `Leite` inteiro e marca 100 em
qualquer medida de similaridade por tokens. Associar automaticamente colocaria
leite condensado na conta do leite para sempre, em silêncio. Separar
`CONDENSADO` (muda o produto) de `TIO JOAO` (é só a marca) exige saber quais
palavras são marca — e isso o sistema não sabe no primeiro uso.

Então ele começa perguntando e vai ficando quieto. Cada confirmação vira um
alias, e o que foi perguntado uma vez não se pergunta de novo.

### Ordem de evidência

| Evidência | Resultado |
|---|---|
| GTIN já associado | associa sozinho |
| Código interno + CNPJ da loja | associa sozinho |
| Descrição idêntica a uma confirmada | associa sozinho |
| Parecida com uma descrição confirmada (≥ 90, com folga sobre a segunda) | associa sozinho |
| Parecida com um nome que está na lista | **só sugere** |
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

## O que ainda não foi verificado

- **Só um aparelho foi testado.** O iPod Touch 6 (iOS 12.5.8) passou no teste
  offline; o celular que vai usar a lista junto com ele ainda não foi
  configurado. Edição simultânea em dois aparelhos reais — que é onde a regra
  de conflito ganha ou perde — continua exercitada só pelos testes.
- **Offline cobriu inclusão.** Marcar, editar e remover sem rede seguem a mesma
  fila e o mesmo caminho da inclusão, mas não foram exercitados no aparelho.
- **Os limiares da associação fiscal são chutes informados.** Uma NFC-e real
  teve as descrições passadas pelo motor, que acertou os três itens — mas três
  itens de uma nota não calibram limiar. O documento pede calibração com notas
  reais, e os testes fixam o comportamento esperado, não a precisão contra
  dados de verdade.
- **O caminho do GTIN nunca viu dado real.** A nota que passou pelo motor trazia
  código interno de loja, não GTIN. A associação por código de barras só foi
  exercitada pelos testes.
- A persistência real do armazenamento no Safari — se o sistema limpa e quando —
  continua sendo o maior risco do projeto, exatamente como o documento aponta.
  A tela de Ajustes diz o que sabe e não promete o que não dá para cumprir.
- Os painéis foram verificados em Chromium a 320 px e ainda precisam de um
  teste no Safari 12 do iPod.
- O backup e a restauração dos dados de produção ainda precisam de ensaio.
- Os testes de concorrência usam PostgreSQL descartável. A edição simultânea
  em dois aparelhos físicos ainda precisa de teste.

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

### Resolução de conflitos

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
- **A hora de chegada ao servidor não ordena as alterações dos campos da lista de compras.** Vale sempre o
  relógio de quem escreveu. Uma edição feita às 10h e sincronizada às 18h
  continua valendo como 10h.
- O relógio do aparelho pode estar torto. O cliente mede a diferença contra o
  `server_time` de cada sincronização e corrige a partir daí.

A política usa relógios físicos corrigidos por diferença em relação ao servidor, não relógios lógicos híbridos. A convergência depende das regras determinísticas e da entrega das operações; não se trata de uma implementação genérica de CRDT.

### Persistência, segurança e compatibilidade

## Decisões técnicas e o motivo

**Frontend em ES5 puro, sem bundler.** Nenhuma etapa de build é uma etapa a
menos para quebrar no Safari 12. Os arquivos em `frontend/js/` são carregados
diretamente, na ordem declarada no `index.html`.

**Backend serve a PWA.** Uma origem só: sem CORS, escopo de Service Worker na
raiz e um único certificado para validar nos dispositivos.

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

## O que ainda não foi verificado

- **Só um aparelho foi testado.** O iPod Touch 6 (iOS 12.5.8) passou no teste
  offline; o celular que vai usar a lista junto com ele ainda não foi
  configurado. Edição simultânea em dois aparelhos reais — que é onde a regra
  de conflito ganha ou perde — continua exercitada só pelos testes.
- **Offline cobriu inclusão.** Marcar, editar e remover sem rede seguem a mesma
  fila e o mesmo caminho da inclusão, mas não foram exercitados no aparelho.
- **Os limiares da associação fiscal são chutes informados.** Uma NFC-e real
  teve as descrições passadas pelo motor, que acertou os três itens — mas três
  itens de uma nota não calibram limiar. O documento pede calibração com notas
  reais, e os testes fixam o comportamento esperado, não a precisão contra
  dados de verdade.
- **O caminho do GTIN nunca viu dado real.** A nota que passou pelo motor trazia
  código interno de loja, não GTIN. A associação por código de barras só foi
  exercitada pelos testes.
- A persistência real do armazenamento no Safari — se o sistema limpa e quando —
  continua sendo o maior risco do projeto, exatamente como o documento aponta.
  A tela de Ajustes diz o que sabe e não promete o que não dá para cumprir.
- Os painéis foram verificados em Chromium a 320 px e ainda precisam de um
  teste no Safari 12 do iPod.
- O backup e a restauração dos dados de produção ainda precisam de ensaio.
- Os testes de concorrência usam PostgreSQL descartável. A edição simultânea
  em dois aparelhos físicos ainda precisa de teste.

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

Ao sair da conta, a cópia local é apagada após confirmação quando há operações pendentes. O acesso externo não é necessário para utilizar a lista offline; a sincronização ocorre quando o servidor volta a estar acessível.

## Processamento fiscal e inteligência de compras

O fluxo fiscal separa extração, validação, conciliação e persistência. O usuário copia o texto da consulta oficial da NFC-e da SEFAZ-RJ, revisa os dados e confirma a importação. A chave de acesso identifica o documento e impede duplicidade por família. A validação verifica consistência estrutural e financeira, sem afirmar autenticidade perante a SEFAZ.

O parser aceita formas de pagamento com ou sem código numérico; quando possível, identifica o código pela descrição. Descrições desconhecidas não recebem códigos inventados.

## Associação de nota fiscal a item

A nota diz `ARROZ TIO JOAO TP1 5KG`. A lista diz `Arroz`. Ligar os dois é o que
permite saber quanto se gastou com arroz sem obrigar ninguém a cadastrar
produto antes de comprar.

Está em [`backend/app/matching.py`](backend/app/matching.py), separado dos
endpoints de propósito: a regra precisa continuar testável sem subir aplicação
nem banco.

### Estratégia de associação

**Semelhança de texto nunca associa sozinha.** Ela sugere; quem confirma é a
pessoa. Só evidência aprendida associa automaticamente.

O motivo é concreto: `LEITE CONDENSADO` contém `Leite` inteiro e marca 100 em
qualquer medida de similaridade por tokens. Associar automaticamente colocaria
leite condensado na conta do leite para sempre, em silêncio. Separar
`CONDENSADO` (muda o produto) de `TIO JOAO` (é só a marca) exige saber quais
palavras são marca — e isso o sistema não sabe no primeiro uso.

Então ele começa perguntando e vai ficando quieto. Cada confirmação vira um
alias, e o que foi perguntado uma vez não se pergunta de novo.

### Ordem de evidência

| Evidência | Resultado |
|---|---|
| GTIN já associado | associa sozinho |
| Código interno + CNPJ da loja | associa sozinho |
| Descrição idêntica a uma confirmada | associa sozinho |
| Parecida com uma descrição confirmada (≥ 90, com folga sobre a segunda) | associa sozinho |
| Parecida com um nome que está na lista | **só sugere** |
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

## O que ainda não foi verificado

- **Só um aparelho foi testado.** O iPod Touch 6 (iOS 12.5.8) passou no teste
  offline; o celular que vai usar a lista junto com ele ainda não foi
  configurado. Edição simultânea em dois aparelhos reais — que é onde a regra
  de conflito ganha ou perde — continua exercitada só pelos testes.
- **Offline cobriu inclusão.** Marcar, editar e remover sem rede seguem a mesma
  fila e o mesmo caminho da inclusão, mas não foram exercitados no aparelho.
- **Os limiares da associação fiscal são chutes informados.** Uma NFC-e real
  teve as descrições passadas pelo motor, que acertou os três itens — mas três
  itens de uma nota não calibram limiar. O documento pede calibração com notas
  reais, e os testes fixam o comportamento esperado, não a precisão contra
  dados de verdade.
- **O caminho do GTIN nunca viu dado real.** A nota que passou pelo motor trazia
  código interno de loja, não GTIN. A associação por código de barras só foi
  exercitada pelos testes.
- A persistência real do armazenamento no Safari — se o sistema limpa e quando —
  continua sendo o maior risco do projeto, exatamente como o documento aponta.
  A tela de Ajustes diz o que sabe e não promete o que não dá para cumprir.
- Os painéis foram verificados em Chromium a 320 px e ainda precisam de um
  teste no Safari 12 do iPod.
- O backup e a restauração dos dados de produção ainda precisam de ensaio.
- Os testes de concorrência usam PostgreSQL descartável. A edição simultânea
  em dois aparelhos físicos ainda precisa de teste.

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

## Decisões que o documento deixou em aberto

O documento listava quatro decisões pendentes. Três precisavam de resposta para
o código existir. A quarta — acesso externo — parecia não precisar, e acabou
decidida pelo aparelho: o iPod não roda o cliente que a opção preferida exigia.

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

### Acesso externo: nenhum — só a rede de casa

Resolvido, e de um jeito que o documento não previa: **Tailscale não serve
aqui**. O aplicativo exige iOS 15, e o iPod Touch 6 parou no iOS 12.5.8. O
aparelho que é o alvo do projeto é justamente o que não consegue entrar na VPN.

A escolha foi ficar na rede de casa, com certificado próprio (seção acima).
Nada da aplicação fica acessível pela internet e nenhum aparelho precisa de
cliente de VPN.

O que se perde: estando no mercado, o iPod não recebe o item que alguém
adicionou de casa há dez minutos. O que **não** se perde é o uso da lista — ela
está inteira no aparelho, aceita alteração offline e sincroniza ao voltar para
o Wi-Fi de casa. Para uma lista de compras, quem sai de casa já sai com ela
pronta, e essa troca sai barata.

Se um dia a sincronização de fora virar necessidade, o caminho que funciona com
iOS 12 é um túnel público (Tailscale Funnel ou equivalente), com o Tailscale
instalado **só no servidor** — e aí a aplicação passa a ser alcançável da
internet, com a autenticação como única barreira.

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

**Semelhança de texto nunca associa sozinha.** Ela sugere; quem confirma é a
pessoa. Só evidência aprendida associa automaticamente.

O motivo é concreto: `LEITE CONDENSADO` contém `Leite` inteiro e marca 100 em
qualquer medida de similaridade por tokens. Associar automaticamente colocaria
leite condensado na conta do leite para sempre, em silêncio. Separar
`CONDENSADO` (muda o produto) de `TIO JOAO` (é só a marca) exige saber quais
palavras são marca — e isso o sistema não sabe no primeiro uso.

Então ele começa perguntando e vai ficando quieto. Cada confirmação vira um
alias, e o que foi perguntado uma vez não se pergunta de novo.

### Ordem de evidência

| Evidência | Resultado |
|---|---|
| GTIN já associado | associa sozinho |
| Código interno + CNPJ da loja | associa sozinho |
| Descrição idêntica a uma confirmada | associa sozinho |
| Parecida com uma descrição confirmada (≥ 90, com folga sobre a segunda) | associa sozinho |
| Parecida com um nome que está na lista | **só sugere** |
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

## O que ainda não foi verificado

- **Só um aparelho foi testado.** O iPod Touch 6 (iOS 12.5.8) passou no teste
  offline; o celular que vai usar a lista junto com ele ainda não foi
  configurado. Edição simultânea em dois aparelhos reais — que é onde a regra
  de conflito ganha ou perde — continua exercitada só pelos testes.
- **Offline cobriu inclusão.** Marcar, editar e remover sem rede seguem a mesma
  fila e o mesmo caminho da inclusão, mas não foram exercitados no aparelho.
- **Os limiares da associação fiscal são chutes informados.** Uma NFC-e real
  teve as descrições passadas pelo motor, que acertou os três itens — mas três
  itens de uma nota não calibram limiar. O documento pede calibração com notas
  reais, e os testes fixam o comportamento esperado, não a precisão contra
  dados de verdade.
- **O caminho do GTIN nunca viu dado real.** A nota que passou pelo motor trazia
  código interno de loja, não GTIN. A associação por código de barras só foi
  exercitada pelos testes.
- A persistência real do armazenamento no Safari — se o sistema limpa e quando —
  continua sendo o maior risco do projeto, exatamente como o documento aponta.
  A tela de Ajustes diz o que sabe e não promete o que não dá para cumprir.
- Os painéis foram verificados em Chromium a 320 px e ainda precisam de um
  teste no Safari 12 do iPod.
- O backup e a restauração dos dados de produção ainda precisam de ensaio.
- Os testes de concorrência usam PostgreSQL descartável. A edição simultânea
  em dois aparelhos físicos ainda precisa de teste.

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

## Implantação e desenvolvimento

A aplicação é auto-hospedada. Para produção, consulte o [guia de implantação e atualização no Raspberry Pi](DEPLOY-RASPBERRY-PI.md). O ambiente utiliza PostgreSQL configurado em `DATABASE_URL` e o perfil `https` do Docker Compose.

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

### HTTPS na rede local

**O Service Worker exige um contexto seguro (HTTPS na rede local ou localhost).** O Service Worker — que é o que faz a lista
abrir com o servidor desligado — só é registrado pelo navegador em contexto
seguro. Em `http://192.168.1.100:8360` o Safari recusa o registro e a aplicação
vira um site comum: abre com rede, não abre sem.

Nenhuma autoridade pública emite certificado para um IP da rede local, então a
casa tem a sua própria autoridade. São quatro passos, feitos uma vez.

#### 1. Fixe o endereço do servidor

No roteador, reserve o IP do Raspberry Pi por DHCP. O certificado é emitido para
endereços específicos; se o IP mudar, ele deixa de valer e tudo precisa ser
refeito.

#### 2. Gere a autoridade e o certificado em uma instalação nova

Em uma atualização, reutilize os arquivos existentes em `certs/`. Para uma instalação nova, execute:

```sh
./scripts/make-local-ca.sh 192.168.1.100
```

Passe **todos** os endereços pelos quais a aplicação será acessada. O navegador
compara o que foi digitado na barra com a lista do certificado, e endereço de
fora da lista é recusado mesmo com a autoridade confiada:

```sh
./scripts/make-local-ca.sh 192.168.1.100 mercado360.local
```

Aparecem quatro arquivos em `certs/`. O que vai para os aparelhos é o
**`ca.crt`**; as duas chaves (`ca.key`, `server.key`) não saem do servidor e
estão no `.gitignore` — este repositório é público.

#### 3. Suba com o proxy

Descomente `COMPOSE_PROFILES=https` no `.env` e:

```sh
docker compose up -d
```

Entra um nginx que termina o TLS e repassa para o gunicorn. A porta da API
deixa de ser publicada na rede: pela LAN só se chega por HTTPS, e quem digitar
o endereço sem `https://` é redirecionado.

#### 4. Instale o `ca.crt` em cada aparelho

No aparelho, abra **`http://192.168.1.100/ca.crt`** no navegador, trocando pelo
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

Feito isso, abra `https://192.168.1.100` no aparelho, entre na conta e use
**Compartilhar → Adicionar à Tela de Início**. Abra uma vez pelo ícone novo
**ainda com rede**: no iOS o atalho da tela de início tem armazenamento
separado do Safari, e é nessa primeira abertura que o Service Worker baixa a
casca para dentro dele. Só depois disso o modo offline está valendo.

#### Renovação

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

## Notas fiscais e histórico

1. Copie o texto da consulta da NFC-e da SEFAZ-RJ e cole em **Notas**.
2. Toque em **Conferir nota** para revisar os itens e as sugestões. Em cada
   linha, escolha um item do carrinho, da Lista Base ou de ambos. Compras
   extras podem ficar sem vínculo.
3. Marque **Memorizar associação** para aproveitar a identificação em notas
   futuras. Toque em **Importar nota** para gravar a compra. A mesma chave
   pode ser importada uma vez por família.
4. Em **Histórico**, abra uma compra para conferir os itens e os vínculos.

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

## Decisões que o documento deixou em aberto

O documento listava quatro decisões pendentes. Três precisavam de resposta para
o código existir. A quarta — acesso externo — parecia não precisar, e acabou
decidida pelo aparelho: o iPod não roda o cliente que a opção preferida exigia.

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

### Acesso externo: nenhum — só a rede de casa

Resolvido, e de um jeito que o documento não previa: **Tailscale não serve
aqui**. O aplicativo exige iOS 15, e o iPod Touch 6 parou no iOS 12.5.8. O
aparelho que é o alvo do projeto é justamente o que não consegue entrar na VPN.

A escolha foi ficar na rede de casa, com certificado próprio (seção acima).
Nada da aplicação fica acessível pela internet e nenhum aparelho precisa de
cliente de VPN.

O que se perde: estando no mercado, o iPod não recebe o item que alguém
adicionou de casa há dez minutos. O que **não** se perde é o uso da lista — ela
está inteira no aparelho, aceita alteração offline e sincroniza ao voltar para
o Wi-Fi de casa. Para uma lista de compras, quem sai de casa já sai com ela
pronta, e essa troca sai barata.

Se um dia a sincronização de fora virar necessidade, o caminho que funciona com
iOS 12 é um túnel público (Tailscale Funnel ou equivalente), com o Tailscale
instalado **só no servidor** — e aí a aplicação passa a ser alcançável da
internet, com a autenticação como única barreira.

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

**Semelhança de texto nunca associa sozinha.** Ela sugere; quem confirma é a
pessoa. Só evidência aprendida associa automaticamente.

O motivo é concreto: `LEITE CONDENSADO` contém `Leite` inteiro e marca 100 em
qualquer medida de similaridade por tokens. Associar automaticamente colocaria
leite condensado na conta do leite para sempre, em silêncio. Separar
`CONDENSADO` (muda o produto) de `TIO JOAO` (é só a marca) exige saber quais
palavras são marca — e isso o sistema não sabe no primeiro uso.

Então ele começa perguntando e vai ficando quieto. Cada confirmação vira um
alias, e o que foi perguntado uma vez não se pergunta de novo.

### Ordem de evidência

| Evidência | Resultado |
|---|---|
| GTIN já associado | associa sozinho |
| Código interno + CNPJ da loja | associa sozinho |
| Descrição idêntica a uma confirmada | associa sozinho |
| Parecida com uma descrição confirmada (≥ 90, com folga sobre a segunda) | associa sozinho |
| Parecida com um nome que está na lista | **só sugere** |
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

## O que ainda não foi verificado

- **Só um aparelho foi testado.** O iPod Touch 6 (iOS 12.5.8) passou no teste
  offline; o celular que vai usar a lista junto com ele ainda não foi
  configurado. Edição simultânea em dois aparelhos reais — que é onde a regra
  de conflito ganha ou perde — continua exercitada só pelos testes.
- **Offline cobriu inclusão.** Marcar, editar e remover sem rede seguem a mesma
  fila e o mesmo caminho da inclusão, mas não foram exercitados no aparelho.
- **Os limiares da associação fiscal são chutes informados.** Uma NFC-e real
  teve as descrições passadas pelo motor, que acertou os três itens — mas três
  itens de uma nota não calibram limiar. O documento pede calibração com notas
  reais, e os testes fixam o comportamento esperado, não a precisão contra
  dados de verdade.
- **O caminho do GTIN nunca viu dado real.** A nota que passou pelo motor trazia
  código interno de loja, não GTIN. A associação por código de barras só foi
  exercitada pelos testes.
- A persistência real do armazenamento no Safari — se o sistema limpa e quando —
  continua sendo o maior risco do projeto, exatamente como o documento aponta.
  A tela de Ajustes diz o que sabe e não promete o que não dá para cumprir.
- Os painéis foram verificados em Chromium a 320 px e ainda precisam de um
  teste no Safari 12 do iPod.
- O backup e a restauração dos dados de produção ainda precisam de ensaio.
- Os testes de concorrência usam PostgreSQL descartável. A edição simultânea
  em dois aparelhos físicos ainda precisa de teste.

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

## Qualidade e integração contínua

O GitHub Actions executa a CI em pushes na main, pull requests e acionamento manual, usando runners padrão para repositórios públicos. A implantação permanece manual e independente da CI.

- Pytest com SQLite e PostgreSQL 16 descartável.
- Verificação de sintaxe JavaScript e compatibilidade ES5.
- Testes de resolução de conflitos no cliente.
- Testes de navegador com Playwright (Chromium e WebKit), incluindo Lista Base e recuperação offline.
- Build da imagem Docker.

```sh
python -m pip install -r backend/requirements.txt
python -m pytest -q backend/tests
```

Para testar concorrência com PostgreSQL, configure `TEST_DATABASE_URL` apontando exclusivamente para um banco descartável: a suíte cria e remove tabelas. Consulte o badge e os logs da CI para os resultados de cada execução.

## Limites e evolução

- A importação fiscal e os painéis requerem conexão com o servidor; o fluxo atual não inclui captura por câmera, consulta automática por QR Code ou importação XML.
- A retenção do armazenamento local depende das políticas do navegador e do sistema operacional. A aplicação informa falhas de persistência.
- Os limiares de associação fiscal podem ser refinados com mais dados reais; a confirmação humana reduz o risco de associações indevidas.
- WebKit automatizado não equivale a testar todas as versões físicas do Safari.
- A sincronização externa em tempo real não integra o escopo atual.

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

## Documentação complementar

- [Documento de requisitos e visão original](Gestao%20de%20Compras.md)
- [Guia de implantação e atualização](DEPLOY-RASPBERRY-PI.md)
- [Pipeline de integração contínua](.github/workflows/ci.yml)
- [Testes de interface](tests/e2e/shopping.spec.cjs)
