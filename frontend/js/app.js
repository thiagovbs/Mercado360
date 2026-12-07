/* Mercado360 -- orquestracao: boot, sessão, tema e ligacao entre as pecas.
 *
 * ES5 puro.
 */
(function (global) {
  'use strict';

  var doc = global.document;
  var Api = global.M360Api;
  var Store = global.M360Store;
  var Sync = global.M360Sync;
  var UI = global.M360UI;
  var Storage = global.M360Storage;

  var THEME_KEY = 'm360:theme';

  var session = null;
  var persistence = { supported: false, persisted: null };
  var view = 'list';

  /* ------------------------------------------------------------------ tema */

  function storedTheme() {
    try {
      return global.localStorage.getItem(THEME_KEY) || 'auto';
    } catch (err) {
      return 'auto';
    }
  }

  function effectiveTheme(preference) {
    if (preference === 'light' || preference === 'dark') {
      return preference;
    }
    if (global.matchMedia && global.matchMedia('(prefers-color-scheme: dark)').matches) {
      return 'dark';
    }
    return 'light';
  }

  function applyTheme(preference) {
    doc.documentElement.setAttribute('data-theme', preference);
    var effective = effectiveTheme(preference);

    var meta = doc.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute('content', effective === 'dark' ? '#101614' : '#F4F1EA');
    }
    UI.updateThemeIcon(effective);
  }

  function setTheme(preference) {
    try {
      global.localStorage.setItem(THEME_KEY, preference);
    } catch (err) {
      /* fica só nesta sessão */
    }
    applyTheme(preference);
    render();
  }

  /* --------------------------------------------------------------- sessão */

  function currentHousehold() {
    if (!session || !session.households || !session.households.length) {
      return {};
    }
    for (var i = 0; i < session.households.length; i++) {
      if (session.households[i].id === session.household_id) {
        return session.households[i];
      }
    }
    return session.households[0];
  }

  function adoptSession(payload, options) {
    options = options || {};
    var households = payload.households || [];
    if (!households.length) {
      UI.renderAuth({ error: 'Sua conta não esta ligada a nenhuma família.' });
      return;
    }

    var household = households[0];
    if (session && session.household_id) {
      for (var i = 0; i < households.length; i++) {
        if (households[i].id === session.household_id) {
          household = households[i];
        }
      }
    }
    var list = (household.lists && household.lists[0]) || null;

    session = {
      token: payload.token || (session && session.token),
      user: payload.user || (session && session.user),
      households: households,
      household_id: household.id,
      list_id: list ? list.id : null
    };
    Store.saveSession(session);
    Api.setToken(session.token);

    var state = Store.getState();
    var changedHousehold = state.household_id && state.household_id !== session.household_id;

    var ready;
    if (options.fresh || changedHousehold) {
      // Conta ou família diferente: a cópia local não serve mais.
      ready = Store.reset(session.household_id, session.list_id);
    } else {
      Store.setContext(session.household_id, session.list_id);
      ready = Promise.resolve();
    }

    ready.then(function () {
      UI.setBooting(false);
      view = 'list';
      render();
      Sync.start();
    });
  }

  /* -------------------------------------------------------------- handlers */

  var handlers = {
    submitAuth: function (mode, payload) {
      var request = mode === 'register' ? Api.register(payload) : Api.login(payload);
      request
        .then(function (response) {
          adoptSession(response, { fresh: true });
        })
        ['catch'](function (err) {
          UI.renderAuth({ error: err.message || 'Não foi possível entrar.' });
        });
    },

    addItem: function (parsed) {
      Store.addItem(parsed);
      Sync.nudge();
    },

    updateItem: function (itemId, fields) {
      Store.updateItem(itemId, fields);
      Sync.nudge();
    },

    toggleItem: function (itemId) {
      Store.toggleItem(itemId);
      Sync.nudge();
    },

    removeItem: function (itemId) {
      Store.removeItem(itemId);
      Sync.nudge();
      UI.toast('Item removido');
    },

    clearChecked: function () {
      var count = Store.clearChecked();
      Sync.nudge();
      UI.toast(count === 1 ? '1 item saiu da lista' : count + ' itens saíram da lista');
    },

    syncNow: function () {
      Sync.run({ force: true }).then(function (ok) {
        if (ok) { UI.toast('Lista atualizada'); }
      });
    },

    showView: function (next) {
      if (next === 'list' && view !== 'list') { UI.armListAnimation(); }
      view = next;
      if (next !== 'list') { UI.removeComposer(); }
      render();
    },

    setTheme: setTheme,

    toggleTheme: function () {
      var current = storedTheme();
      setTheme(effectiveTheme(current) === 'dark' ? 'light' : 'dark');
    },

    joinHousehold: function (code) {
      Api.joinHousehold(code)
        .then(function (response) {
          UI.toast('Pronto, você entrou na família');
          // Entra na família nova: a cópia local precisa ser refeita do zero.
          session.household_id = null;
          adoptSession({ households: response.households }, { fresh: true });
        })
        ['catch'](function (err) {
          UI.toast(err.message || 'Código inválido', true);
        });
    },

    rotateInvite: function () {
      Api.rotateInvite(session.household_id)
        .then(function (household) {
          var households = session.households;
          for (var i = 0; i < households.length; i++) {
            if (households[i].id === household.id) {
              households[i].invite_code = household.invite_code;
            }
          }
          Store.saveSession(session);
          UI.toast('Código novo gerado');
          render();
        })
        ['catch'](function (err) {
          UI.toast(err.message || 'Não consegui gerar um código', true);
        });
    },

    logout: function () {
      Sync.stop();
      Api.setToken(null);
      Store.clearSession();
      Store.clearLocal().then(function () {
        session = null;
        UI.setChrome(false);
        UI.removeComposer();
        UI.renderAuth();
      });
    }
  };

  /* -------------------------------------------------------------- render */

  function render() {
    if (!session) {
      UI.renderAuth();
      return;
    }
    if (view === 'base') {
      UI.renderBase();
    } else if (view === 'fiscal') {
      UI.selectTab('fiscal');
      global.M360Fiscal.render(doc.getElementById('view'), session.household_id, session.list_id);
    } else if (view === 'settings') {
      UI.renderSettings({
        session: session,
        household: currentHousehold(),
        persistence: persistence,
        theme: storedTheme()
      });
    } else {
      UI.renderList(Store.getState());
    }
  }

  /* Texto da pilula de estado. Mostrar o número de pendencias e o que responde
   * a pergunta real de quem esta no mercado: "o que eu fiz já subiu?". */
  function renderStatus(status) {
    var pending = Store.pendingCount();
    var text;

    if (status === 'syncing') {
      text = 'Sincronizando';
    } else if (status === 'synced') {
      text = pending > 0 ? pending + ' pendente' + (pending > 1 ? 's' : '') : 'Em dia';
    } else if (status === 'offline') {
      text = pending > 0 ? 'Offline, ' + pending : 'Offline';
    } else if (status === 'unreachable') {
      text = pending > 0 ? 'Sem servidor, ' + pending : 'Sem servidor';
    } else if (status === 'unauthorized') {
      text = 'Entre de novo';
    } else if (status === 'error') {
      text = pending > 0 ? 'Falhou, ' + pending : 'Falhou';
    } else {
      text = 'Parado';
    }

    UI.setStatus(status, text);
  }

  /* ---------------------------------------------------------------- boot */

  function registerServiceWorker() {
    if (!global.navigator || !navigator.serviceWorker) { return; }
    // O register espera o load para não competir com o primeiro desenho da tela.
    global.addEventListener('load', function () {
      navigator.serviceWorker.register('sw.js').then(null, function (err) {
        if (global.console) { console.warn('[m360] service worker não registrou:', err); }
      });
    }, false);
  }

  function boot() {
    applyTheme(storedTheme());
    UI.init(handlers);

    session = Store.loadSession();
    if (session && session.token) {
      Api.setToken(session.token);
      UI.setChrome(true);
      UI.setBooting(true);
      UI.renderList(null);
    } else {
      UI.renderAuth();
    }

    Store.subscribe(function () {
      render();
      renderStatus(Sync.getStatus().status);
    });

    Sync.onStatus(function (status, error) {
      renderStatus(status);
      if (status === 'unauthorized') {
        UI.toast('Sua sessão expirou. Entre de novo — as alterações pendentes continuam guardadas.', true);
      }
      if (error && global.console) {
        console.warn('[m360] sync:', error.message);
      }
    });

    Storage.init()
      .then(function () {
        return Storage.requestPersistence();
      })
      .then(function (result) {
        persistence = result;
        return Store.load();
      })
      .then(function () {
        if (!session || !session.token) {
          UI.setBooting(false);
          UI.renderAuth();
          return;
        }
        UI.setBooting(false);
        Store.setContext(session.household_id, session.list_id);
        render();
        Sync.start();

        // Confirma a sessão e atualiza listas/famílias quando houver rede.
        // Se estiver offline, não faz mal nenhum: a lista local já esta na tela.
        Api.me().then(function (response) {
          session.user = response.user;
          session.households = response.households;
          Store.saveSession(session);
          if (view === 'settings') { render(); }
        }, function () { /* offline: segue com o que esta guardado */ });
      })
      ['catch'](function (err) {
        if (global.console) { console.error('[m360] falha no boot:', err); }
        UI.setBooting(false);
        UI.toast('Não consegui abrir os dados locais deste aparelho.', true);
        render();
      });

    registerServiceWorker();
  }

  if (doc.readyState === 'loading') {
    doc.addEventListener('DOMContentLoaded', boot, false);
  } else {
    boot();
  }
})(this);
