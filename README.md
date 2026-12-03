# Mercado360

Lista de compras da família que funciona sem internet, sincroniza sozinha quando
a conexão volta e roda num iPod Touch de 2015.

Implementação das **fases 1 e 2** do documento [Gestao de Compras.md](Gestao%20de%20Compras.md):
fundação (Docker, PostgreSQL, autenticação, grupo familiar, PWA instalável) e
lista compartilhada offline-first com fila de operações e resolução de conflitos.

Escanear nota fiscal, histórico e painel de gastos são as fases 3 a 5 e **não
estão implementados**.

---

## Como subir

```powershell
Copy-Item .env.example .env
```

Edite o `.env` — no mínimo `POSTGRES_PASSWORD` e `SECRET_KEY`. Para gerar um
segredo:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

```powershell
docker compose up -d --build
```

A aplicação sobe em `http://localhost:8360`. O container da API roda as
migrations no boot. O PostgreSQL **não** é exposto fora da rede do compose.

Para usar um PostgreSQL já existente em vez do container: aponte o
`DATABASE_URL` do `.env` para ele e remova o serviço `postgres` do
`docker-compose.yml`.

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

22 testes, rodando em SQLite na memória. Cobrem autenticação, isolamento entre
famílias e os cenários de conflito descritos abaixo.

---

## Como a família usa

1. A primeira pessoa cria a conta. Isso já cria a família e a lista padrão.
2. Em **Ajustes** aparece um código de convite de 6 caracteres.
3. A segunda pessoa cria a conta informando esse código — passa a ver e editar a
   mesma lista.
4. No iPhone/iPod: botão Compartilhar → "Adicionar à Tela de Início". No Android:
   menu do Chrome → "Instalar aplicativo".

Depois que todo mundo estiver cadastrado, feche o cadastro público trocando
`ALLOW_REGISTRATION=false` no `.env` e reiniciando a API. Quem já tem conta
continua entrando; ninguém novo consegue se cadastrar.

**Adicionar item:** escreva no campo de baixo. Um número no começo vira
quantidade — `3 Iogurte`, `1,5 kg Banana`. Número no meio ou no fim continua
fazendo parte do nome, porque em `Arroz 5kg` o `5kg` é a embalagem, não a
quantidade.

---

## Decisões que o documento deixou em aberto

O documento listava quatro decisões pendentes. Três precisavam de resposta para
o código existir; a quarta não.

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

Nada é marcado como comprado automaticamente. Quando a importação fiscal entrar
(fase 3), essa regra segue valendo: nota fiscal gera despesa, não marca item.

### Retenção dos dados locais ao sair

"Sair desta conta" apaga a cópia local inteira do aparelho. Se houver operações
na fila, a aplicação diz quantas são e que elas serão descartadas, e espera a
confirmação.

### Acesso externo (Tailscale × URL pública) — continua em aberto

Não é decisão de código: a aplicação é uma origem HTTPS qualquer e funciona dos
dois jeitos. O que o código assume é que o servidor **vai** ficar fora do ar
(o EliteDesk desliga por rotina), e por isso a lista continua inteiramente
utilizável nesse período.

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

- **Nada foi testado em aparelho real.** O alvo (iPod Touch 6, iOS 12.5.8) não
  passou por aqui. A compatibilidade com o Safari 12 é fruto das restrições
  adotadas no código, não de medição.
- A persistência real do armazenamento no Safari — se o sistema limpa e quando —
  continua sendo o maior risco do projeto, exatamente como o documento aponta.
  A tela de Ajustes diz o que sabe e não promete o que não dá para cumprir.
- Backup e restauração do banco ainda não foram testados.
- O lock de linha (`SELECT ... FOR UPDATE`) não é exercitado pelos testes, que
  rodam em SQLite. Vale um teste manual com dois aparelhos sincronizando ao
  mesmo tempo.

---

## Estrutura

```
backend/
  app/
    __init__.py     create_app, serve a PWA, cabeçalhos de cache
    config.py       configuração por ambiente
    models.py       users, households, listas, itens, operações
    merge.py        REGRA DE CONFLITO (gêmeo de frontend/js/merge.js)
    changes.py      cursor de sincronização por família
    security.py     senha, token, isolamento por família
    auth.py         cadastro, login, convite, membros, listas
    sync.py         POST /api/v1/sync
  migrations/       Alembic
  tests/            22 testes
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
    app.js          boot, sessão, tema
scripts/
  make_icons.py     gera os ícones da PWA sem dependência de imagem
```
