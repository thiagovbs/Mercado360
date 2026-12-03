# Aplicação de gestão de compras domésticas

**Versão:** 1.0 --- definição inicial · **Data:** 03/12/2026\
**Status:** planejamento; implementação e provas de conceito pendentes.\
**Nome:** a definir (Minha Compra e Mercado360 são sugestões).

## 1. Objetivo e contexto

Criar uma aplicação familiar simples para planejar compras de supermercado, utilizar listas compartilhadas mesmo sem internet, importar notas fiscais e acompanhar gastos e preços ao longo do tempo. O projeto surgiu da limitação do HA Dashboard no iPod Touch: a entidade `todo.shopping_list` apresenta a quantidade de itens, mas não permite visualizar ou gerenciar os produtos. A nova aplicação será independente do Home Assistant, com integração futura opcional.

Dispositivos-alvo: iPod Touch de sexta geração (iOS 12.5.8), iPhone e Android da esposa. A experiência deve ser adequada à tela de 4 polegadas do iPod, que não possui conexão móvel, e também a celulares modernos e computadores.

## 2. Princípios e requisitos alinhados

-   Simplicidade de uso; não transformar a aplicação em um ERP.
-   Nenhum cadastro manual obrigatório de produtos, marcas ou supermercados.
-   Lista familiar compartilhada, com inclusão livre de itens e quantidades.
-   Base local persistente, permitindo consultar, adicionar, editar, excluir e marcar itens offline, inclusive após fechar e reabrir a aplicação.
-   Sincronização bidirecional ao recuperar conectividade, enquanto a aplicação estiver em execução ou ao reabri-la.
-   Importação de notas fiscais para registrar gastos reais e preços.
-   Associação automática dos itens fiscais aos itens planejados; confirmação humana apenas quando necessária.
-   Aprendizado com associações anteriores; preservação das descrições fiscais originais.
-   Histórico de compras, preços e despesas mensais.
-   Preferência por infraestrutura própria, tecnologias gratuitas e código único multiplataforma.

## 3. Experiência e módulos

  -----------------------------------------------------------------------------------------------------------------------------------------------------------
  Tela                                Funcionalidades
  ----------------------------------- -----------------------------------------------------------------------------------------------------------------------
  Dashboard                           Gastos mensais, evolução histórica, ticket médio, distribuição por categoria e indicadores financeiros.

  Lista                               Itens compartilhados, quantidades, edição, exclusão, marcação de comprados, status de conexão e alterações pendentes.

  Escanear                            Importar nota fiscal por QR Code; alternativas XML e fotografia/OCR; revisão de ambiguidades.

  Histórico                           Compras por data e estabelecimento, detalhes das notas, preços por item e evolução de valores.

  Configurações                       Autenticação, grupo familiar e sincronização; acessível sem ocupar uma aba principal.
  -----------------------------------------------------------------------------------------------------------------------------------------------------------

Fluxo cotidiano: adicionar itens → realizar compras e marcar produtos (inclusive offline) → escanear nota → associação automática → atualização do histórico e dashboard. Produtos não planejados também devem ser registrados como despesas. Itens planejados não encontrados na nota não devem ser considerados comprados automaticamente.

## 4. Compartilhamento e offline-first

Cada usuário terá suas credenciais e acesso às listas da família. O mesmo usuário poderá utilizar iPhone e iPod; a esposa utilizará Android. Múltiplas listas são uma possibilidade prevista, sem complicar a experiência inicial.

Cada dispositivo mantém uma base IndexedDB e uma fila persistente de operações. O servidor mantém a base central PostgreSQL. A PWA armazena os recursos necessários à abertura offline por Service Worker.

### Sincronização proposta

1.  Aplicar a alteração localmente e persistir a operação na mesma transação.
2.  Registrar UUID do item e da operação, dispositivo, versão e tipo de alteração.
3.  Quando o servidor estiver acessível, enviar operações pendentes; receber confirmação e alterações remotas.
4.  Remover operações da fila somente após confirmação; repetir com segurança em caso de falha.
5.  Atualizar a interface e exibir status de sincronização.

Não sobrescrever a lista inteira. Usar identificadores idempotentes, versionamento, exclusão lógica (`deleted_at`) e cursor de sincronização. Alterações em itens distintos devem ser preservadas; a política de conflitos no mesmo item (incluindo edição versus exclusão) ainda deve ser definida e testada. A ordem de chegada ao servidor não deve ser confundida com o horário real de edição offline.

Exemplo: o iPod marca arroz e feijão offline enquanto a esposa adiciona café no Android; após reconexão, as três alterações devem ser preservadas.

A sincronização não pode depender de Background Sync no iOS 12. Deve ocorrer na abertura, retorno ao primeiro plano, recuperação de conexão e tentativas periódicas enquanto aberta. O armazenamento do Safari pode ser removido pelo sistema; validar persistência real, informar pendências e não prometer garantia absoluta contra perda local.

## 5. Importação fiscal

Prioridade proposta:

1.  QR Code da NFC-e: consultar o endereço fiscal e extrair dados disponíveis.
2.  XML fiscal, quando disponível: importar dados estruturados.
3.  Fotografia/OCR: alternativa com revisão dos campos extraídos.

Começar pela SEFAZ-RJ. O QR Code normalmente fornece acesso à consulta, não necessariamente todos os itens. Validar disponibilidade de dados, restrições de acesso, CAPTCHA e diferenças estaduais; não pressupor que a consulta automatizada seja permitida ou funcione. Não contornar mecanismos de proteção.

Extrair, quando disponíveis: chave de acesso, data, CNPJ e nome do estabelecimento, descrição fiscal, código de produto/GTIN, quantidade, unidade, preço unitário, valor bruto, descontos e total líquido. Preservar origem e dados originais. Validar totais, arredondamentos e descontos; impedir duplicação pela chave fiscal, com alternativa de identificação para documentos sem chave. Importações incompletas devem ficar pendentes de revisão.

Permitir enfileirar importações offline e processá-las ao reconectar, quando tecnicamente viável. A leitura por câmera no iPod precisa ser validada; disponibilizar entrada por URL/chave ou seleção de fotografia como alternativa.

## 6. Associação automática sem catálogo manual

A lista aceita nomes livres, como Arroz, Leite e Detergente. O histórico fiscal é a fonte de dados de produtos. Não exigir criação de SKU ou catálogo antes de comprar.

  Descrição fiscal ilustrativa   Item planejado
  ------------------------------ ----------------
  ARROZ TIO JOAO TP1 5KG         Arroz
  FEIJAO PRETO CAMIL 1KG         Feijão
  LEITE UHT ITALAC INT 1L        Leite
  CAFE PILAO TRAD 500G           Café
  DET LIQ YPE NEUTRO 500ML       Detergente
  BANANA PRATA KG                Banana

Estratégia proposta, em ordem de evidência:

-   GTIN/EAN conhecido, quando disponível e associado anteriormente a um item genérico.
-   Associações aprendidas de descrições e códigos fiscais anteriores (código interno deve ser contextualizado pelo estabelecimento).
-   Normalização de acentos, caixa, abreviações, palavras, marcas e unidades; similaridade textual com RapidFuzz.
-   IA opcional para casos ambíguos, sem dependência inicial de serviço pago.

Usar níveis de confiança: alta → associação automática; ambígua → sugestão para confirmação; sem correspondência → registrar como não planejado ou permitir associação. Limiares ainda precisam ser calibrados com notas reais. Uma correção deve alimentar o aprendizado futuro. Permitir várias linhas fiscais associadas ao mesmo item planejado, sem forçar correspondência um-para-um.

Agrupar itens genéricos sem apagar marca, variante, embalagem e descrição original. Não confundir, por exemplo, leite integral com leite em pó em comparações de preço. Normalizar preço por kg, litro ou unidade somente quando houver conversão confiável; manter valores desconhecidos como tais. Categorização automática é desejada, com correção eventual, não cadastro obrigatório.

## 7. Dashboard e histórico

Indicadores principais:

-   Total de gastos por mês e acumulado anual; evolução e variação mensal.
-   Número de compras e ticket médio.
-   Gastos por categoria e estabelecimento.
-   Histórico de notas e detalhamento dos itens.
-   Histórico de preço por item genérico, marca e embalagem quando identificáveis.
-   Último preço, mínimo, máximo e média; custo normalizado por kg/litro/unidade.

Usar valores efetivamente pagos, considerando descontos; não somar estimativas da lista aos gastos fiscais. Definir período pela data da compra, não pela data de importação. Quantidades adquiridas são aproximação de consumo, não medição de consumo efetivo.

Evoluções desejáveis, não obrigatórias na primeira entrega: orçamento mensal, estimativa do custo da lista pelo histórico, comparação de estabelecimentos com data do preço, frequência de compra, sugestões de reposição, inflação da cesta familiar comparável, projeções e exportação de relatórios. Preços históricos não são ofertas atuais.

## 8. Arquitetura técnica proposta

  ----------------------------------------------------------------------------------------------------------------------------
  Camada                              Tecnologia
  ----------------------------------- ----------------------------------------------------------------------------------------
  Frontend                            PWA, HTML/CSS/JavaScript compatível com Safari iOS 12; ES5 ou transpilação equivalente

  Base local                          IndexedDB

  Cache offline                       Service Worker

  Backend                             Python + Flask, monólito modular

  API                                 REST, contrato OpenAPI

  Banco central                       PostgreSQL existente, banco e usuário exclusivos

  Associação                          RapidFuzz e regras de normalização

  OCR opcional                        Tesseract no backend

  Infraestrutura                      Docker Compose no HP EliteDesk

  Versionamento                       GitHub

  Segurança                           HTTPS confiável, autenticação e autorização por família
  ----------------------------------------------------------------------------------------------------------------------------

Fluxo: iPhone/iPod/Android → PWA e IndexedDB → HTTPS/API de sincronização → backend → PostgreSQL. Backend também consulta fontes fiscais e processa importações. Home Assistant é integração opcional, não fonte oficial dos dados.

Preferir monólito modular para reduzir consumo e manutenção. Não alterar containers existentes sem necessidade. Acesso externo: avaliar Tailscale (privado, exige VPN) versus URL HTTPS pública autenticada (mais conveniente para a esposa, exige proteção adicional). Decisão pendente. Não expor PostgreSQL ou Home Assistant diretamente. Validar certificado no iOS 12. Considerar que o EliteDesk possui rotina de desligamento: a lista deve continuar utilizável offline durante indisponibilidade, com sincronização posterior.

Proteger senhas com hash adequado, segredos no backend, isolamento por família, controle de acesso em todas as operações, backups e restauração. Notas podem conter CPF e outros dados pessoais: minimizar coleta, proteger arquivos e evitar exposição em logs. Definir retenção e tratamento de dados locais ao sair da conta.

## 9. Modelo de dados simplificado (proposta)

  --------------------------------------------------------------------------------------------------------------------------------
  Tabela                              Responsabilidade
  ----------------------------------- --------------------------------------------------------------------------------------------
  `users`                             Contas e credenciais protegidas

  `households`                        Grupos familiares

  `household_members`                 Vínculos e permissões

  `shopping_lists`                    Listas compartilhadas

  `shopping_items`                    Nome livre, quantidade, status, versão, exclusão lógica

  `receipts`                          Chave fiscal, estabelecimento/CNPJ, data, totais e origem

  `receipt_items`                     Descrição original, códigos, quantidade, unidade, valores, categoria e associação opcional

  `item_aliases`                      Associações aprendidas, escopo familiar e contexto fiscal

  `sync_operations`                   Identificadores de operações, versões e confirmações
  --------------------------------------------------------------------------------------------------------------------------------

Uma tabela `import_jobs` pode ser adicionada se o processamento assíncrono exigir persistência própria. Não criar inicialmente tabelas obrigatórias de produtos, marcas, lojas ou histórico de preços: obter o histórico por consultas às linhas fiscais. Usar tipos decimais para valores monetários e quantidades. Preservar o nome genérico associado mesmo se o item original da lista for removido. Modelo físico, índices e migrations ainda pendentes.

## 10. Roadmap

  ----------------------------------------------------------------------------------------------------------------------------------------
  Fase                                Entrega
  ----------------------------------- ----------------------------------------------------------------------------------------------------
  0                                   POC de persistência offline no iPod e extração de NFC-e RJ com nota real

  1                                   Fundação: repositório, Docker, PostgreSQL, autenticação, grupo familiar e PWA

  2                                   Lista compartilhada, operações locais, sincronização e conflitos

  3                                   Importação fiscal, prevenção de duplicidade e associação automática

  4                                   Dashboard e histórico financeiro/de preços

  5                                   Refinamento visual, categorização, aprendizado e testes multiplataforma

  Futuro                              Orçamento, estimativas, inteligência de consumo, Home Assistant, Siri/Atalhos e outras integrações
  ----------------------------------------------------------------------------------------------------------------------------------------

## 11. Critérios de aceite e riscos

-   [ ] PWA abre nos três dispositivos e pode ser adicionada à tela inicial.
-   [ ] iPod abre a aplicação sem rede após fechamento e reabertura; dados e fila permanecem.
-   [ ] Inclusão, edição, exclusão e marcação funcionam offline.
-   [ ] Alterações simultâneas em dispositivos distintos são preservadas.
-   [ ] Reenvio da mesma operação não duplica itens; conflitos são tratados de forma previsível.
-   [ ] Usuários da família compartilham dados; usuários não autorizados não têm acesso.
-   [ ] Uma NFC-e real do RJ pode ser importada por pelo menos um método viável.
-   [ ] Importar a mesma nota novamente não duplica gastos.
-   [ ] Itens fiscais são associados automaticamente quando há confiança suficiente; ambiguidades são revisáveis.
-   [ ] Itens não planejados aparecem no histórico; itens não comprados permanecem na lista conforme regra a definir.
-   [ ] Totais fiscais e dashboard são reconciliados, incluindo descontos.
-   [ ] Comparações de preços respeitam unidade, embalagem e data.
-   [ ] Indisponibilidade do servidor não impede o uso local; sincronização posterior funciona.
-   [ ] Backup e restauração do banco são testados.

Riscos principais: limitações do Safari antigo (cache, armazenamento, câmera, HTTPS), acesso aos dados fiscais, qualidade do OCR, abreviações e ambiguidade de produtos, conflitos offline e disponibilidade do servidor. Nenhuma dessas capacidades foi validada ainda na nova aplicação.

## 12. Próximos passos e decisões abertas

1.  Obter uma nota fiscal real de supermercado com QR Code (preferencialmente RJ), ocultando dados pessoais desnecessários.
2.  Validar consulta e extração fiscal e criar amostras para testes de associação.
3.  Executar POC offline no iPod, inclusive fechamento/reabertura e reconexão.
4.  Definir acesso externo, política de conflitos, limiares de associação, tratamento de itens comprados e retenção de dados.
5.  Criar repositório e backlog com critérios de aceite; iniciar implementação após as POCs.

Este documento consolida o alinhamento funcional e as propostas técnicas da conversa. Não representa software implementado nem garantia de compatibilidade. A simplicidade da experiência deve prevalecer sobre a inclusão de funcionalidades adicionais.
