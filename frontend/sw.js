/* Mercado360 -- Service Worker.
 *
 * Responsabilidade única: fazer a aplicação ABRIR sem rede. Os dados ficam no
 * armazenamento local (ver js/storage.js); aqui só mora a casca -- HTML, CSS,
 * JS, fontes e ícones.
 *
 * O que este Service Worker NAO faz:
 *  - Não sincroniza em segundo plano. Background Sync não existe no Safari do
 *    iOS 12, e o alvo principal e um iPod com iOS 12. Toda sincronização
 *    acontece com a aplicação aberta.
 *  - Não guarda resposta de /api/. Cachear a sincronização daria dado velho
 *    como se fosse novo, que e pior do que não ter resposta nenhuma.
 */

var VERSION = 'm360-v2';
var SHELL = [
  './',
  'index.html',
  'manifest.webmanifest',
  'css/app.css',
  'js/merge.js',
  'js/storage.js',
  'js/api.js',
  'js/store.js',
  'js/sync.js',
  'js/ui.js',
  'js/app.js',
  'fonts/archivo-latin-400.woff2',
  'fonts/archivo-latin-600.woff2',
  'fonts/archivo-latin-800.woff2',
  'icons/icon-192.png',
  'icons/icon-180.png',
  'icons/icon-512.png'
];

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(VERSION).then(function (cache) {
      // addAll falha inteiro se um arquivo faltar; pedimos um a um para que um
      // ícone ausente não impeca a aplicação de abrir offline.
      return Promise.all(
        SHELL.map(function (url) {
          return cache.add(url)['catch'](function () { return null; });
        })
      );
    }).then(function () {
      return self.skipWaiting();
    })
  );
});

self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(
        keys.map(function (key) {
          return key === VERSION ? null : caches['delete'](key);
        })
      );
    }).then(function () {
      return self.clients.claim();
    })
  );
});

self.addEventListener('fetch', function (event) {
  var request = event.request;

  if (request.method !== 'GET') {
    return;
  }

  var url;
  try {
    url = new URL(request.url);
  } catch (err) {
    return;
  }

  // Outra origem (não deveria acontecer: tudo e servido daqui).
  if (url.origin !== self.location.origin) {
    return;
  }

  // A API nunca entra no cache.
  if (url.pathname.indexOf('/api/') === 0) {
    return;
  }

  // Navegacao: a casca vem do cache primeiro, para abrir instantaneo e sem
  // rede; a rede atualiza a cópia para a próxima abertura.
  if (request.mode === 'navigate' || (request.headers.get('accept') || '').indexOf('text/html') !== -1) {
    event.respondWith(
      caches.match('index.html').then(function (cached) {
        var network = fetch(request)
          .then(function (response) {
            if (response && response.status === 200) {
              var copy = response.clone();
              caches.open(VERSION).then(function (cache) {
                cache.put('index.html', copy);
              });
            }
            return response;
          })
          ['catch'](function () {
            return cached;
          });
        return cached || network;
      })
    );
    return;
  }

  // Demais arquivos (CSS, JS, fontes, ícones): stale-while-revalidate.
  //
  // Devolve o que está no cache na hora -- é isso que faz a aplicação abrir
  // sem rede -- e, em paralelo, busca a versão nova e regrava o cache. Assim
  // um deploy chega ao aparelho na abertura seguinte SEM depender de alguém
  // lembrar de trocar a VERSION aqui em cima. Cache-first puro deixaria o
  // iPod preso para sempre na primeira versão instalada.
  event.respondWith(
    caches.match(request).then(function (cached) {
      var network = fetch(request)
        .then(function (response) {
          if (response && response.status === 200 && response.type === 'basic') {
            var copy = response.clone();
            caches.open(VERSION).then(function (cache) {
              cache.put(request, copy);
            });
          }
          return response;
        })
        ['catch'](function (err) {
          if (cached) {
            return cached;
          }
          throw err;
        });

      return cached || network;
    })
  );
});
