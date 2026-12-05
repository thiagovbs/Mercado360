# Mercado360 no Raspberry Pi

A Lista Base é compartilhada entre os membros da família. Ela abre em ordem
alfabética, permite buscar por nome e mantém a seleção ao trocar o termo de
busca. Use **Adicionar à lista atual** para enviar os selecionados ao fluxo
normal de compras. Produtos que já estão na lista atual, inclusive marcados
como comprados, aparecem identificados. Limpar os comprados preserva o catálogo.

## Importar os Lembretes da Apple

No iPhone, monte um atalho com **Buscar Lembretes** filtrado pelo nome da lista,
**Obter detalhes dos Lembretes** para extrair o título, **Combinar Texto** com
novas linhas e **Copiar para a Área de Transferência**. Deixe de fora o filtro
de conclusão se quiser exportar tanto os pendentes quanto os concluídos.

Na aba **Lista Base**, abra **Importar texto**, cole o conteúdo com um nome por
linha e toque em **Importar**. A operação mantém o catálogo existente e mostra
quantos itens adicionou, quantos se repetiram e quantos foram inválidos. Linhas
em branco são ignoradas. Para detectar repetidos, a aplicação ignora diferenças
de caixa, acentos e espaços. Cada produto pode ter até 200 caracteres.

A primeira abertura em cada aparelho precisa de conexão e HTTPS confiável.
A PWA guarda o catálogo e as operações no mesmo armazenamento da lista atual.
Os aparelhos sincronizam com o servidor ao voltar à rede com a PWA aberta.
Se dois aparelhos adicionarem o mesmo produto offline, a lista compartilhada
converge para uma entrada. Em edições concorrentes do catálogo, vale a última
edição aceita pelo servidor. A remoção encerra o registro e permite cadastrar
o mesmo nome novamente.

## Instalação e atualização manuais

O `compose.yaml` destina-se ao Pi com Docker de 64 bits (ARM64). Ele define
`api` e o proxy opcional `proxy` e usa o PostgreSQL compartilhado via
`DATABASE_URL`. O `docker-compose.yml` anterior continua disponível para
desenvolvimento com um PostgreSQL isolado e volume próprio.

1. Identifique o diretório e o nome do projeto Compose que executa o
   Mercado360. Se ele usa nomes de contêiner iguais aos do repositório, este
   comando mostra o nome do projeto. Nos comandos abaixo, substitua
   `PROJETO_ATUAL` por esse valor.

   ```sh
   docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' mercado360-api
   docker info --format '{{.Architecture}}'
   ```

2. Guarde uma cópia do Compose atual, do `.env`, da configuração do proxy
   e de `certs/` em local protegido. Antes de atualizar, deixe os aparelhos
   sincronizarem e faça um backup lógico do **banco do Mercado360** com a
   conexão e opções de TLS já usadas na instância compartilhada. Use um
   arquivo separado do backup de outras aplicações.

   ```sh
   pg_dump -Fc -h HOST_POSTGRES -p PORTA_POSTGRES -U USUARIO_MERCADO360 \
     -d BANCO_MERCADO360 -f mercado360-antes-da-lista-base.dump
   pg_restore --list mercado360-antes-da-lista-base.dump
   docker image tag "$(docker inspect -f '{{.Image}}' mercado360-api)" mercado360-api:antes-lista-base
   ```

3. Copie os arquivos do pacote para o diretório do Mercado360. Preserve o
   `.env`, os certificados existentes e qualquer configuração TLS local em
   `nginx/mercado360.conf`. Em uma instalação nova, crie um
   banco dedicado na instância compartilhada, copie `.env.example` para
   `.env` e preencha `DATABASE_URL` e `SECRET_KEY`. Use uma conta
   PostgreSQL com acesso somente ao banco do Mercado360 e permissões de DDL
   no schema usado pela aplicação.

   Preserve o endereço de banco acessível ao contêiner. Se o PostgreSQL for
   alcançado pelo nome de um serviço em uma rede Docker compartilhada,
   acrescente a configuração de rede que já usa hoje a um segundo arquivo,
   como `compose.rede.yaml`. Por exemplo, para uma rede existente chamada
   `rede-do-postgres`:

   ```yaml
   services:
     api:
       networks: [default, banco]
   networks:
     banco:
       external: true
       name: rede-do-postgres
   ```

   Com esse arquivo, acrescente `-f compose.rede.yaml` após
   `-f compose.yaml` em cada comando. Mantenha também outros arquivos de
   configuração locais que personalizem portas ou montagens. O pacote
   reproduz as portas e caminhos de TLS do repositório. Aplique os ajustes de
   portas, rede e montagens do Compose usado hoje antes de iniciar a troca.

4. Valide o Compose, construa a imagem e confira a revisão do banco usando
   a conexão da própria API.

   ```sh
   docker compose -p PROJETO_ATUAL -f compose.yaml config --quiet
   docker compose -p PROJETO_ATUAL -f compose.yaml build api
   docker compose -p PROJETO_ATUAL -f compose.yaml run --rm --no-deps api alembic current
   ```

   Em uma instalação no nível da versão anterior do repositório, espere
   `0002`. Se a revisão vier vazia numa atualização, confirme o destino e
   o schema do `DATABASE_URL` antes de subir a API. Uma instalação nova
   começa com a revisão vazia. O ponto de entrada executa
   `alembic upgrade head` antes de iniciar a API. A revisão `0003` só
   adiciona a tabela e os índices da Lista Base.

5. Atualize a API. Se o Mercado360 já usa o Nginx deste projeto, recrie
   também o proxy com o perfil HTTPS para ele resolver o endereço do
   contêiner novo. Se a terminação TLS estiver em outro serviço, mantenha
   a configuração existente.

   ```sh
   docker compose -p PROJETO_ATUAL -f compose.yaml up -d --no-deps api
   docker compose -p PROJETO_ATUAL -f compose.yaml logs --tail=80 api
   # Apenas se já usar o proxy TLS deste Compose:
   docker compose -p PROJETO_ATUAL -f compose.yaml --profile https up -d --no-deps --force-recreate proxy
   ```

   Preserve os contêineres e volumes atuais do banco. Evite
   `--remove-orphans`, `down -v` e limpeza de volumes durante a atualização.
   Caso haja um contêiner legado de banco local, deixe-o intacto.

6. Abra o endereço que já usa para a PWA, normalmente
   `https://192.168.40.8`. Use a porta HTTPS atual caso seja diferente de
   443. Confirme que a conta, a família e a lista anterior aparecem. Abra
   a PWA online e reabra-a após receber os arquivos da nova versão. No
   iPod, importe dois itens de teste, saia da rede, selecione-os, feche e
   reabra o aplicativo, e reconecte. Confira a lista em outro aparelho da
   família. O teste preserva a origem HTTPS, o certificado e os dados locais
   do aparelho.

## Rollback da aplicação

Se possível, sincronize os aparelhos antes de voltar à versão anterior.
Preserve o banco na revisão `0003`. A versão anterior precisa ignorar
a etapa de migração no boot porque seu código Alembic desconhece a revisão
nova. Com a imagem marcada no passo 2, crie temporariamente
`compose.rollback.yaml`:

```yaml
services:
  api:
    image: mercado360-api:antes-lista-base
    command: ["gunicorn", "-w", "2", "-b", "0.0.0.0:8000", "--access-logfile", "-", "wsgi:app"]
```

```sh
docker compose -p PROJETO_ATUAL -f compose.yaml -f compose.rollback.yaml \
  up -d --no-deps --no-build api
```

Inclua a mesma configuração de rede e reinicie o proxy, quando aplicável,
como na atualização. A tabela e os itens já sincronizados ficam guardados.
Os aparelhos com operações da Lista Base pendentes devem aguardar o retorno da
API atualizada antes de usar a versão anterior da PWA. Para reativar a versão
nova, rode os comandos de atualização sem o arquivo de rollback. Restaurar um
backup substituiria dados posteriores ao dump. Reserve essa operação para
recuperação de banco, testando a restauração em um banco separado primeiro.
