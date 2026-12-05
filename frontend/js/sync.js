/* Mercado360 -- motor de sincronização.
 *
 * Quando sincronizar: na abertura, ao voltar para o primeiro plano, ao
 * recuperar conexão, logo depois de cada alteração (com um respiro) e
 * periodicamente enquanto a aplicação estiver aberta.
 *
 * O que NAO da para usar: Background Sync. O Safari do iOS 12 não tem. Então
 * nenhuma garantia depende de sincronizar com a aplicação fechada -- o que
 * estiver na fila espera a próxima abertura, e a tela mostra quantas
 * alterações estão pendentes.
 *
 * ES5 puro.
 */
(function (global) {
  'use strict';

  var Api = global.M360Api;
  var Store = global.M360Store;
  var Merge = global.M360Merge;

  var SKEW_KEY = 'm360:skew';
  var PERIODIC_MS = 20000;
  var AFTER_CHANGE_MS = 1500;
  var BACKOFF = [5000, 10000, 20000, 40000, 60000];
  var MAX_OPS_PER_REQUEST = 200;

  var status = 'idle';
  var lastError = null;
  var running = false;
  var rerun = false;
  var failures = 0;
  var timer = null;
  var changeTimer = null;
  var statusListeners = [];

  function onStatus(fn) {
    statusListeners.push(fn);
  }

  function setStatus(next, error) {
    status = next;
    lastError = error || null;
    for (var i = 0; i < statusListeners.length; i++) {
      try {
        statusListeners[i](status, lastError);
      } catch (err) {
        /* ignora listener quebrado */
      }
    }
  }

  function getStatus() {
    return { status: status, error: lastError, pending: Store.pendingCount() };
  }

  function isOnline() {
    // navigator.onLine só diz que existe uma interface de rede. E util para
    // evitar requisições obviamente inuteis, não como fonte de verdade: quem
    // decide e a requisição dar certo ou não.
    return !global.navigator || navigator.onLine !== false;
  }

  /* ------------------------------------------------------- relógio do aparelho */

  function loadSkew() {
    try {
      var raw = global.localStorage.getItem(SKEW_KEY);
      if (raw) {
        Merge.setClockSkew(parseInt(raw, 10) || 0);
      }
    } catch (err) {
      /* sem skew guardado */
    }
  }

  function updateSkew(serverTime, requestStartedAt) {
    if (!serverTime) { return; }
    var serverMs = Date.parse(serverTime);
    if (isNaN(serverMs)) { return; }

    // Desconta metade do tempo de ida e volta.
    var elapsed = Date.now() - requestStartedAt;
    var localMs = requestStartedAt + elapsed / 2;
    var skew = Math.round(serverMs - localMs);

    // Abaixo de 2s e só ruido de rede; não vale mexer no relógio.
    if (Math.abs(skew - Merge.getClockSkew()) < 2000) { return; }

    Merge.setClockSkew(skew);
    try {
      global.localStorage.setItem(SKEW_KEY, String(skew));
    } catch (err) {
      /* não conseguiu guardar: vale só para esta sessão */
    }
  }

  /* ------------------------------------------------------------------- ciclo */

  function run(options) {
    options = options || {};
    var state = Store.getState();

    if (!Api.getToken() || !state.household_id) {
      return Promise.resolve(false);
    }
    if (running) {
      rerun = true;
      return Promise.resolve(false);
    }
    if (!isOnline() && !options.force) {
      setStatus('offline');
      return Promise.resolve(false);
    }

    running = true;
    setStatus('syncing');

    var startedAt = Date.now();
    var token = Api.getToken();
    var payload = {
      household_id: state.household_id,
      device_id: Store.deviceId(),
      cursor: state.cursor,
      operations: Store.pendingOps(MAX_OPS_PER_REQUEST)
    };

    return Api.sync(payload)
      .then(function (response) {
        if (state !== Store.getState() || token !== Api.getToken()) {
          return !!Api.getToken();
        }
        if ((!response.changes || !response.changes.base_items) &&
            payload.operations.some(function (op) {
              return op.type.indexOf('base.') === 0 || op.type === 'item.add_from_base';
            })) {
          throw new Error('O servidor ainda não aceita a Lista Base. A fila foi guardada.');
        }
        updateSkew(response.server_time, startedAt);

        var problems = Store.ackResults(response.results);
        Store.applyServerChanges(response.changes);
        Store.setCursor(response.cursor);
        Store.markSynced(response.server_time);

        return Store.persist().then(function () {
          Store.notify();
          failures = 0;

          if (problems.length && global.console) {
            console.warn('[m360] operações recusadas pelo servidor:', problems);
          }

          // Mais paginas de mudancas, ou fila ainda com operações: segue.
          var incomplete = response.has_more || Store.pendingCount() > 0;
          setStatus(incomplete ? 'syncing' : 'synced');
          return incomplete;
        });
      })
      .then(function (incomplete) {
        running = false;
        if (incomplete || rerun) {
          rerun = false;
          return run({ force: options.force });
        }
        schedule(PERIODIC_MS);
        return true;
      })
      ['catch'](function (err) {
        running = false;
        rerun = false;

        if (err && err.status === 401) {
          // Token expirado ou revogado: a fila local continua intacta e sera
          // enviada depois que a pessoa entrar de novo.
          setStatus('unauthorized', err);
          return false;
        }

        failures = failures + 1;

        // Três situações diferentes, e a pessoa precisa saber qual é:
        //  - aparelho sem rede            -> 'offline'
        //  - rede ok, servidor não responde -> 'unreachable' (o EliteDesk
        //    desliga por rotina; isso é esperado, não é defeito)
        //  - servidor respondeu com erro  -> 'error'
        var state;
        if (!isOnline()) {
          state = 'offline';
        } else if (err && err.status === 0) {
          state = 'unreachable';
        } else {
          state = 'error';
        }
        setStatus(state, err);
        schedule(BACKOFF[Math.min(failures - 1, BACKOFF.length - 1)]);
        return false;
      });
  }

  function schedule(delay) {
    if (timer) {
      global.clearTimeout(timer);
    }
    timer = global.setTimeout(function () {
      timer = null;
      run();
    }, delay);
  }

  /* Chamado depois de cada alteração local: agrupa rajadas de edição numa
   * requisição só, em vez de disparar uma por tecla. */
  function nudge() {
    if (changeTimer) {
      global.clearTimeout(changeTimer);
    }
    changeTimer = global.setTimeout(function () {
      changeTimer = null;
      run();
    }, AFTER_CHANGE_MS);
  }

  function start() {
    loadSkew();

    if (global.addEventListener) {
      global.addEventListener('online', function () {
        failures = 0;
        run({ force: true });
      }, false);

      global.addEventListener('offline', function () {
        setStatus('offline');
      }, false);

      global.addEventListener('focus', function () { run(); }, false);

      // pageshow cobre o iOS, onde voltar do multitarefa restaura a pagina do
      // cache e nem sempre dispara visibilitychange.
      global.addEventListener('pageshow', function () {
        failures = 0;
        run();
      }, false);

      global.addEventListener('pagehide', function () {
        // Última chance de gravar antes de o sistema congelar a aba.
        Store.persist();
      }, false);
    }

    if (global.document && global.document.addEventListener) {
      global.document.addEventListener('visibilitychange', function () {
        if (!global.document.hidden) {
          failures = 0;
          run();
        }
      }, false);
    }

    run({ force: true });
  }

  function stop() {
    if (timer) {
      global.clearTimeout(timer);
      timer = null;
    }
    if (changeTimer) {
      global.clearTimeout(changeTimer);
      changeTimer = null;
    }
    setStatus('idle');
  }

  global.M360Sync = {
    start: start,
    stop: stop,
    run: run,
    nudge: nudge,
    onStatus: onStatus,
    getStatus: getStatus,
    isOnline: isOnline
  };
})(this);
