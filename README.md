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

A aplicação sobe em `http://localhost:8360`, **presa ao loopback**. O container
da API roda as migrations no boot. O PostgreSQL **não** é exposto fora da rede
do compose.

Isso basta para mexer no projeto, e **não** basta para a família usar: sem
HTTPS o Service Worker não registra e não há offline. Para pôr no ar de
verdade, veja [HTTPS na rede de casa](#https-na-rede-de-casa).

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

## HTTPS na rede de casa

**Sem HTTPS não existe offline.** O Service Worker — que é o que faz a lista
abrir com o servidor desligado — só é registrado pelo navegador em contexto
seguro. Em `http://192.168.1.50:8360` o Safari recusa o registro e a aplicação
vira um site comum: abre com rede, não abre sem.

Nenhuma autoridade pública emite certificado para um IP da rede local, então a
casa tem a sua própria autoridade. São quatro passos, feitos uma vez.

### 1. Fixe o endereço do servidor

No roteador, reserve o IP do EliteDesk por DHCP. O certificado é emitido para
endereços específicos; se o IP mudar, ele deixa de valer e tudo precisa ser
refeito.

### 2. Gere a autoridade e o certificado

No servidor, com o IP reservado em mãos:

```sh
./scripts/make-local-ca.sh 192.168.1.50
```

Passe **todos** os endereços pelos quais a aplicação será acessada. O navegador
compara o que foi digitado na barra com a lista do certificado, e endereço de
fora da lista é recusado mesmo com a autoridade confiada:

```sh
./scripts/make-local-ca.sh 192.168.1.50 mercado360.local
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

No aparelho, abra **`http://192.168.40.10/ca.crt`** no navegador, trocando pelo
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

Feito isso, abra `https://192.168.1.50` no aparelho, entre na conta e use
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

Nada é marcado como comprado automaticamente. Quando a importação fiscal entrar
(fase 3), essa regra segue valendo: nota fiscal gera despesa, não marca item.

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
- **O certificado local não foi exercitado num navegador.** A cadeia foi
  verificada com `openssl s_client` (válida contra a CA, TLS 1.2 e 1.3), o
  `sw.js` chega pelo proxy byte a byte igual ao do repositório, com
  `Content-Type: text/javascript` e `Service-Worker-Allowed: /`. Mas o registro
  do Service Worker em si não rodou: o navegador usado no desenvolvimento não
  confia na CA local e recusa a conexão — que é exatamente o que o iPod faz
  antes de instalar o perfil. A prova real é instalar o `ca.crt` num aparelho.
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
nginx/
  mercado360.conf   terminação TLS para a rede de casa (perfil "https")
scripts/
  make_icons.py     gera os ícones da PWA sem dependência de imagem
  make-local-ca.sh  gera a CA da casa e o certificado do servidor
certs/              gerado pelo script; fora do git (contém chaves privadas)
```
