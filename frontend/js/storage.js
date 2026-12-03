/* Mercado360 -- persistência local.
 *
 * O documento exige que a lista e a fila de operações sobrevivam a fechar e
 * reabrir a aplicação, sem rede. No iPod (Safari 12) isso e menos garantido do
 * que parece: o IndexedDB existe, mas já houve versões em que ele falha ao
 * abrir, e o sistema pode limpar o armazenamento do Safari sem avisar.
 *
 * Por isso aqui tem:
 *
 *  1. Um *probe* no boot: abre o IndexedDB, escreve e le de volta. Só confiamos
 *     nele se o ciclo completo funcionar.
 *  2. Um driver alternativo em localStorage, com a mesma interface, usado
 *     quando o probe falha.
 *  3. Gravacao em *snapshot único*: itens e fila vao juntos, num único `put`.
 *     Um put e atomico, então nunca existe um estado em que o item foi aplicado
 *     mas a operação correspondente se perdeu -- que e exatamente o requisito
 *     "aplicar a alteração e persistir a operação na mesma transação".
 *
 * Nenhuma das duas opcoes e uma garantia absoluta contra perda local, e a tela
 * de Ajustes diz isso ao usuário em vez de prometer o que não da para cumprir.
 *
 * ES5 puro.
 */
(function (global) {
  'use strict';

  var DB_NAME = 'mercado360';
  var DB_VERSION = 1;
  var STORE = 'state';
  var SNAPSHOT_KEY = 'snapshot';
  var LS_KEY = 'm360:snapshot';
  var PROBE_KEY = '__probe__';

  var driver = null;
  var driverName = 'nenhum';

  function resolved(value) {
    return new Promise(function (resolve) {
      resolve(value);
    });
  }

  /* ---------------------------------------------------------------- IndexedDB */

  function openDatabase() {
    return new Promise(function (resolve, reject) {
      var request;
      try {
        request = global.indexedDB.open(DB_NAME, DB_VERSION);
      } catch (err) {
        reject(err);
        return;
      }

      request.onupgradeneeded = function () {
        var db = request.result;
        if (!db.objectStoreNames.contains(STORE)) {
          db.createObjectStore(STORE);
        }
      };
      request.onsuccess = function () {
        resolve(request.result);
      };
      request.onerror = function () {
        reject(request.error || new Error('indexedDB.open falhou'));
      };
      request.onblocked = function () {
        reject(new Error('indexedDB bloqueado por outra aba'));
      };
      // Safari já travou aqui sem disparar nenhum evento.
      setTimeout(function () {
        reject(new Error('indexedDB.open sem resposta'));
      }, 4000);
    });
  }

  function idbDriver(db) {
    function run(mode, fn) {
      return new Promise(function (resolve, reject) {
        var tx;
        try {
          tx = db.transaction(STORE, mode);
        } catch (err) {
          reject(err);
          return;
        }
        var request = fn(tx.objectStore(STORE));
        tx.onabort = function () {
          reject(tx.error || new Error('transação abortada'));
        };
        tx.onerror = function () {
          reject(tx.error || new Error('erro na transação'));
        };
        tx.oncomplete = function () {
          resolve(request ? request.result : undefined);
        };
      });
    }

    return {
      name: 'indexeddb',
      get: function (key) {
        return run('readonly', function (store) {
          return store.get(key);
        });
      },
      put: function (key, value) {
        return run('readwrite', function (store) {
          return store.put(value, key);
        });
      },
      remove: function (key) {
        return run('readwrite', function (store) {
          return store['delete'](key);
        });
      }
    };
  }

  /* -------------------------------------------------------------- localStorage */

  function localDriver() {
    return {
      name: 'localstorage',
      get: function (key) {
        try {
          var raw = global.localStorage.getItem(LS_KEY + ':' + key);
          return resolved(raw ? JSON.parse(raw) : undefined);
        } catch (err) {
          return resolved(undefined);
        }
      },
      put: function (key, value) {
        return new Promise(function (resolve, reject) {
          try {
            global.localStorage.setItem(LS_KEY + ':' + key, JSON.stringify(value));
            resolve();
          } catch (err) {
            // QuotaExceededError, ou modo privado em Safari antigo.
            reject(err);
          }
        });
      },
      remove: function (key) {
        try {
          global.localStorage.removeItem(LS_KEY + ':' + key);
        } catch (err) {
          /* nada a fazer */
        }
        return resolved();
      }
    };
  }

  function memoryDriver() {
    var data = {};
    return {
      name: 'memória',
      get: function (key) {
        return resolved(data[key]);
      },
      put: function (key, value) {
        data[key] = value;
        return resolved();
      },
      remove: function (key) {
        delete data[key];
        return resolved();
      }
    };
  }

  /* Escreve e le de volta: só aceitamos um driver que realmente funcione. */
  function probe(candidate) {
    var token = String(Date.now());
    return candidate
      .put(PROBE_KEY, { token: token })
      .then(function () {
        return candidate.get(PROBE_KEY);
      })
      .then(function (value) {
        if (!value || value.token !== token) {
          throw new Error('probe não conferiu');
        }
        return candidate.remove(PROBE_KEY);
      })
      .then(function () {
        return candidate;
      });
  }

  function init() {
    if (driver) {
      return resolved(driver);
    }

    var attempt;
    if (global.indexedDB) {
      attempt = openDatabase()
        .then(idbDriver)
        .then(probe);
    } else {
      attempt = Promise.reject(new Error('sem indexedDB'));
    }

    return attempt
      ['catch'](function (err) {
        if (global.console && console.warn) {
          console.warn('[m360] IndexedDB indisponível, caindo para localStorage:', err && err.message);
        }
        return probe(localDriver());
      })
      ['catch'](function (err) {
        if (global.console && console.warn) {
          console.warn('[m360] localStorage indisponível, rodando só em memória:', err && err.message);
        }
        return memoryDriver();
      })
      .then(function (chosen) {
        driver = chosen;
        driverName = chosen.name;
        return driver;
      });
  }

  /* Pede ao navegador para não descartar os dados. Chrome/Android atende;
   * Safari 12 não implementa, e nesse caso informamos "desconhecido". */
  function requestPersistence() {
    if (!global.navigator || !navigator.storage || !navigator.storage.persist) {
      return resolved({ supported: false, persisted: null });
    }
    return navigator.storage
      .persist()
      .then(function (granted) {
        return { supported: true, persisted: !!granted };
      })
      ['catch'](function () {
        return { supported: false, persisted: null };
      });
  }

  global.M360Storage = {
    init: init,
    driverName: function () {
      return driverName;
    },
    loadSnapshot: function () {
      return init().then(function (d) {
        return d.get(SNAPSHOT_KEY);
      });
    },
    saveSnapshot: function (snapshot) {
      return init().then(function (d) {
        return d.put(SNAPSHOT_KEY, snapshot);
      });
    },
    clear: function () {
      return init().then(function (d) {
        return d.remove(SNAPSHOT_KEY);
      });
    },
    requestPersistence: requestPersistence
  };
})(this);
