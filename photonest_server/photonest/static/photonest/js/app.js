/* PhotoNest – gesamtes Verhalten im Browser.
 *
 * Klicks werden zentral am Dokument behandelt (Event Delegation). Nachgeladene
 * Beiträge funktionieren dadurch ohne eigene Initialisierung.
 */
(() => {
  'use strict';

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const currentPath = () => location.pathname + location.search;

  // ---------------------------------------------------------------- Netzwerk

  async function request(url, options = {}) {
    const response = await fetch(url, {
      ...options,
      headers: {
        'X-CSRFToken': $('meta[name="csrf-token"]')?.content ?? '',
        'X-Requested-With': 'XMLHttpRequest',
        ...options.headers,
      },
    });
    if (response.redirected && new URL(response.url).pathname.startsWith('/accounts/login')) {
      location.reload(); // Sitzung abgelaufen: Neuladen führt zur Anmeldung und zurück
      throw new Error('Sitzung abgelaufen');
    }
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response;
  }

  // ---------------------------------------------------------------- Hinweise

  const TOAST_MS = 6000;

  function startToast(toast) {
    setTimeout(() => toast.remove(), TOAST_MS);
  }

  function showError(text) {
    const toast = $('#toast-template').content.firstElementChild.cloneNode(true);
    $('[data-toast-text]', toast).textContent = text;
    // Offene Dialoge liegen über der Seite, der Hinweis muss also mit hinein
    const dialog = $$('dialog[open]').pop();
    if (dialog) {
      toast.classList.add('fixed', 'top-4', 'left-1/2', '-translate-x-1/2', 'z-50');
      toast.setAttribute('role', 'alert');
      dialog.append(toast);
    } else {
      $('#toasts').append(toast);
    }
    startToast(toast);
  }

  // ---------------------------------------------------------- Like / Favorit

  async function toggle(button) {
    if (button.dataset.busy) return;
    const twins = $$(`[data-toggle-key="${button.dataset.toggleKey}"]`);
    const wasActive = button.getAttribute('aria-pressed') === 'true';
    const oldCount = $('[data-toggle-count]', button)?.textContent;

    const render = (active, count) => twins.forEach((twin) => {
      twin.setAttribute('aria-pressed', active);
      const label = $('[data-toggle-count]', twin);
      if (label && count !== undefined) label.textContent = count;
    });

    // Sofort anzeigen, bei einem Fehler zurücknehmen
    twins.forEach((twin) => { twin.dataset.busy = '1'; });
    render(!wasActive, oldCount === undefined ? undefined : Number(oldCount) + (wasActive ? -1 : 1));
    try {
      const data = await (await request(button.dataset.toggleUrl, { method: 'POST' })).json();
      render(data.active, data.count);
    } catch {
      render(wasActive, oldCount);
      showError('Das hat nicht geklappt. Bitte versuche es noch einmal.');
    } finally {
      twins.forEach((twin) => { delete twin.dataset.busy; });
    }
  }

  // ----------------------------------------------------------------- Dialoge

  // Offene Dialoge, der oberste zuletzt. Jeder hat einen eigenen Eintrag im Verlauf:
  // Die Zurück-Taste (Handy!) schließt ihn, statt die Seite zu verlassen.
  const openDialogs = [];
  let ownBackSteps = 0;

  function show(dialog) {
    if (dialog.open) return;
    dialog.showModal();
    openDialogs.push(dialog);
    history.pushState({ dialog: dialog.id }, '');
    document.documentElement.classList.add('overflow-hidden');
  }

  function initDialogs() {
    addEventListener('popstate', () => {
      if (ownBackSteps) ownBackSteps -= 1;
      else openDialogs.pop()?.close();
    });

    $$('dialog').forEach((dialog) => {
      dialog.addEventListener('close', () => {
        $$('video', dialog).forEach((video) => video.pause());
        const position = openDialogs.indexOf(dialog);
        if (position !== -1) { // nicht über die Zurück-Taste geschlossen: Eintrag entfernen
          openDialogs.splice(position, 1);
          ownBackSteps += 1;
          history.back();
        }
        document.documentElement.classList.toggle('overflow-hidden', openDialogs.length > 0);
      });
      dialog.addEventListener('cancel', (event) => {
        // Escape während eines Uploads würde ihn unbemerkt weiterlaufen lassen
        if ($('form[data-uploading]', dialog)) event.preventDefault();
      });
    });
  }

  let loadToken = 0;

  async function loadInto(dialog, url, onReady) {
    const token = ++loadToken;
    const body = $('[data-dialog-body]', dialog);
    body.replaceChildren($('#dialog-loading').content.cloneNode(true));
    show(dialog);
    try {
      const html = await (await request(url)).text();
      if (token !== loadToken) return; // inzwischen wurde etwas anderes geöffnet
      body.innerHTML = html;
      onReady(body);
    } catch {
      if (token !== loadToken) return;
      body.replaceChildren($('#dialog-error').content.cloneNode(true));
      $('[data-dialog-retry]', body).addEventListener('click', () => loadInto(dialog, url, onReady));
    }
  }

  function openUpload() {
    const dialog = $('#upload-dialog');
    // Einen angefangenen Beitrag nach dem Schließen nicht verwerfen
    if ($('form', dialog)) return show(dialog);
    loadInto(dialog, '/posts/upload-form/', (body) => {
      $('[name=next]', body).value = currentPath();
      $$('[data-upload-form]', body).forEach(initUploadForm);
      initCounters(body);
    });
  }

  function openConfirm(trigger) {
    const dialog = $('#confirm-dialog');
    const { confirm, confirmTitle, confirmText, confirmButton } = trigger.dataset;
    $('form', dialog).action = confirm;
    $('[name=next]', dialog).value = currentPath();
    $('#confirm-title').textContent = confirmTitle;
    $('[data-confirm-body]', dialog).textContent = confirmText;
    const submit = $('[data-confirm-submit]', dialog);
    submit.textContent = confirmButton;
    submit.className = `btn ${'confirmDanger' in trigger.dataset ? 'btn-error' : 'btn-neutral'}`;
    show(dialog);
  }

  function openReport(trigger) {
    const dialog = $('#report-dialog');
    const form = $('form', dialog);
    form.reset();
    form.action = trigger.dataset.report;
    $('[name=next]', form).value = currentPath();
    $('[name=media_number]', form).value =
      Number($('[data-carousel]', trigger.closest('[data-post-detail]'))?.dataset.index ?? 0) + 1;
    show(dialog);
  }

  function openLightbox(trigger) {
    const dialog = $('#lightbox');
    const image = $('img', dialog);
    image.src = $('img', trigger).currentSrc; // sofort die Vorschau, dann das Original
    const url = trigger.dataset.lightbox;
    image.dataset.original = url;
    const original = new Image();
    // Inzwischen kann schon ein anderes Foto offen sein
    original.onload = () => { if (image.dataset.original === url) image.src = url; };
    original.src = url;
    show(dialog);
  }

  // ---------------------------------------------------------------- Karussell

  function initCarousels(root = document) {
    $$('[data-carousel]', root).forEach((carousel) => {
      const track = $('[data-carousel-track]', carousel);
      const slides = $$('[data-slide]', track);
      const download = $('[data-carousel-download]', carousel.closest('[data-post-detail]'));
      if (slides.length < 2) return;

      const goTo = (index) => track.scrollTo({
        left: ((index + slides.length) % slides.length) * track.clientWidth,
        behavior: 'smooth',
      });
      const index = () => Number(carousel.dataset.index ?? 0);
      $('[data-carousel-prev]', carousel).addEventListener('click', () => goTo(index() - 1));
      $('[data-carousel-next]', carousel).addEventListener('click', () => goTo(index() + 1));
      track.addEventListener('keydown', (event) => {
        if (event.target.tagName === 'VIDEO') return;
        const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
        if (step) { event.preventDefault(); goTo(index() + step); }
      });

      const observer = new IntersectionObserver((entries) => {
        const visible = entries.find((entry) => entry.isIntersecting);
        if (!visible) return;
        const current = slides.indexOf(visible.target);
        carousel.dataset.index = current;
        $('[data-carousel-index]', carousel).textContent = current + 1;
        if (download) download.href = visible.target.dataset.download;
        slides.forEach((slide, i) => { if (i !== current) $('video', slide)?.pause(); });
      }, { root: track, threshold: 0.6 });
      slides.forEach((slide) => observer.observe(slide));
    });
  }

  // ------------------------------------------------------------------ Upload

  function initCounters(root = document) {
    $$('[data-counter-for]', root).forEach((counter) => {
      const field = document.getElementById(counter.dataset.counterFor);
      const update = () => { counter.textContent = `${field.value.length} / ${field.maxLength}`; };
      field.addEventListener('input', update);
      update();
    });
  }

  function showFormErrors(form, messages) {
    const box = $('[data-form-errors]', form);
    $('ul', box).replaceChildren(...messages.map((message) => {
      const item = document.createElement('li');
      item.textContent = message;
      return item;
    }));
    box.classList.toggle('hidden', messages.length === 0);
    if (messages.length) box.scrollIntoView({ block: 'nearest' });
  }

  /** Dateiauswahl mit Vorschau. Gibt eine Funktion zurück, die die Dateien liefert. */
  function initUploader(root, onProblem) {
    const input = $('[data-uploader-input]', root);
    const previews = $('[data-previews]', root);
    const template = $('[data-preview-template]', root);
    const dropzone = $('[data-dropzone]', root);
    const max = Number(root.dataset.max);
    const maxBytes = Number(root.dataset.maxMb) * 1024 * 1024;
    const extensions = input.accept.split(',');
    let files = [];

    const sync = () => {
      const transfer = new DataTransfer();
      files.forEach((file) => transfer.items.add(file));
      input.files = transfer.files;
    };

    const add = (candidates) => {
      const problems = [];
      for (const file of candidates) {
        const known = files.some((f) => f.name === file.name && f.size === file.size && f.lastModified === file.lastModified);
        if (known) continue;
        if (!extensions.some((ext) => file.name.toLowerCase().endsWith(ext))) {
          problems.push(`„${file.name}“ wird nicht unterstützt. Erlaubt sind JPG, PNG, WebP, MP4, MOV und WebM.`);
        } else if (files.length >= max) {
          problems.push(`Du kannst höchstens ${max} Dateien auswählen. „${file.name}“ wurde nicht übernommen.`);
        } else if (files.reduce((sum, f) => sum + f.size, file.size) > maxBytes) {
          problems.push(`„${file.name}“ ist zu groß. Zusammen sind höchstens ${root.dataset.maxMb} MB möglich.`);
        } else {
          files.push(file);
          previews.append(createPreview(file));
        }
      }
      sync();
      onProblem(problems);
    };

    const createPreview = (file) => {
      const item = template.content.firstElementChild.cloneNode(true);
      const isVideo = file.type.startsWith('video/');
      const media = document.createElement(isVideo ? 'video' : 'img');
      const url = URL.createObjectURL(file);
      media.src = isVideo ? `${url}#t=0.1` : url;
      media.className = 'size-full object-cover';
      if (isVideo) {
        media.muted = true;
        media.playsInline = true;
        media.preload = 'metadata';
        $('[data-preview-video]', item).classList.remove('hidden');
      } else {
        media.alt = file.name;
      }
      item.prepend(media);
      $('[data-preview-remove]', item).addEventListener('click', () => {
        files = files.filter((f) => f !== file);
        URL.revokeObjectURL(url);
        item.remove();
        sync();
        onProblem([]);
      });
      return item;
    };

    input.addEventListener('change', () => add([...input.files]));

    let depth = 0; // dragleave feuert auch beim Wechsel auf Kindelemente
    const setDragging = (on) => dropzone.toggleAttribute('data-dragging', on);
    dropzone.addEventListener('dragenter', () => { depth += 1; setDragging(true); });
    dropzone.addEventListener('dragleave', () => { depth -= 1; if (depth <= 0) { depth = 0; setDragging(false); } });
    dropzone.addEventListener('dragover', (event) => event.preventDefault());
    dropzone.addEventListener('drop', (event) => {
      event.preventDefault();
      depth = 0;
      setDragging(false);
      add([...event.dataTransfer.files]);
    });

    return () => files;
  }

  const CLASS_KEY = 'photonest:last-class';

  function rememberClass(form) {
    const select = $('[name=school_class]', form);
    const last = localStorage.getItem(CLASS_KEY);
    if (last && [...select.options].some((option) => option.value === last)) select.value = last;
    select.addEventListener('change', () => localStorage.setItem(CLASS_KEY, select.value));
  }

  const warnBeforeUnload = (event) => event.preventDefault();

  function initUploadForm(form) {
    const getFiles = initUploader($('[data-uploader]', form), (messages) => showFormErrors(form, messages));
    const needsFile = 'rememberClass' in form.dataset;
    if (needsFile) rememberClass(form);

    const submit = $('[type=submit]', form);
    const progress = $('[data-progress]', form);

    const setUploading = (on) => {
      form.toggleAttribute('data-uploading', on);
      submit.disabled = on;
      progress.classList.toggle('hidden', !on);
      const close = form.closest('dialog')?.querySelector('[data-dialog-close]');
      if (close) close.disabled = on;
      if (on) addEventListener('beforeunload', warnBeforeUnload);
      else removeEventListener('beforeunload', warnBeforeUnload);
    };

    const fail = (messages) => { setUploading(false); showFormErrors(form, messages); };

    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if ('uploading' in form.dataset) return;
      if (needsFile && !getFiles().length) {
        return showFormErrors(form, ['Bitte wähle mindestens ein Foto oder Video aus.']);
      }
      showFormErrors(form, []);

      // XMLHttpRequest statt fetch: nur damit lässt sich der Upload-Fortschritt messen
      const xhr = new XMLHttpRequest();
      xhr.open('POST', form.action);
      xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
      xhr.upload.addEventListener('progress', (e) => {
        if (!e.lengthComputable) return;
        const percent = Math.round((e.loaded / e.total) * 100);
        $('progress', progress).value = percent;
        $('[data-progress-percent]', progress).textContent = `${percent} %`;
        $('[data-progress-text]', progress).textContent = percent < 100 ? 'Wird hochgeladen' : 'Wird gespeichert';
      });
      xhr.addEventListener('load', () => {
        let data = null;
        try { data = JSON.parse(xhr.responseText); } catch { /* keine Antwort der App, z. B. von Nginx */ }
        if (data?.redirect) {
          removeEventListener('beforeunload', warnBeforeUnload);
          location.assign(data.redirect);
        } else if (data?.errors) {
          fail(data.errors);
        } else if (xhr.status === 413) {
          fail(['Die Dateien sind zusammen zu groß für den Server. Bitte teile sie auf mehrere Beiträge auf.']);
        } else if (xhr.status === 403 || xhr.status === 200) {
          fail(['Deine Sitzung ist abgelaufen. Lade die Seite neu und melde dich wieder an.']);
        } else {
          fail(['Beim Speichern ist ein Fehler aufgetreten. Bitte versuche es noch einmal.']);
        }
      });
      xhr.addEventListener('error', () => {
        fail(['Die Verbindung wurde unterbrochen. Deine Auswahl ist noch da, versuche es noch einmal.']);
      });
      const data = new FormData(form);
      setUploading(true);
      xhr.send(data);
    });
  }

  // ----------------------------------------------------------------- Galerie

  function initLoadMore() {
    const button = $('[data-load-more]');
    if (!button) return;
    const grid = $('#posts');
    let loading = false;

    const load = async () => {
      if (loading) return;
      loading = true;
      button.disabled = true;
      button.textContent = 'Wird geladen …';
      const params = new URLSearchParams(location.search);
      params.set('page', button.dataset.loadMore);
      try {
        const data = await (await request(`${button.dataset.url}?${params}`)).json();
        const fragment = document.createRange().createContextualFragment(data.html);
        // Wurde inzwischen etwas hochgeladen, verschieben sich die Seiten: Doppelte auslassen
        const known = new Set($$('[data-post]', grid).map((card) => card.dataset.post));
        grid.append(...$$('[data-post]', fragment).filter((card) => !known.has(card.dataset.post)));

        if (!data.next_page) {
          observer.disconnect();
          button.remove();
          return;
        }
        button.dataset.loadMore = data.next_page;
        button.textContent = 'Mehr laden';
        // Neu beobachten: feuert auch dann, wenn der Knopf noch immer sichtbar ist
        observer.unobserve(button);
        observer.observe(button);
      } catch {
        observer.disconnect(); // kein Dauerfeuer ohne Verbindung, weiter geht es per Klick
        button.textContent = 'Laden fehlgeschlagen. Erneut versuchen';
      } finally {
        loading = false;
        button.disabled = false;
      }
    };

    const observer = new IntersectionObserver(
      (entries) => { if (entries.some((entry) => entry.isIntersecting)) load(); },
      { rootMargin: '800px' },
    );
    observer.observe(button);
    button.addEventListener('click', load);
  }

  function initFilters() {
    const form = $('[data-filter-form]');
    if (!form) return;
    const toggleButton = $('[data-filter-toggle]', form);
    const panel = $('#filter-panel');
    toggleButton.addEventListener('click', () => {
      panel.hidden = !panel.hidden;
      toggleButton.setAttribute('aria-expanded', !panel.hidden);
    });
    form.addEventListener('change', (event) => {
      if (event.target.type !== 'search') form.requestSubmit();
    });
    // Das x im Suchfeld hebt die Suche sofort auf
    form.addEventListener('search', ({ target }) => {
      if (!target.value && target.defaultValue) form.requestSubmit();
    }, true);
    form.addEventListener('submit', (event) => {
      // Leere Felder weglassen, damit die Adresse kurz und teilbar bleibt
      event.preventDefault();
      const params = new URLSearchParams([...new FormData(form)].filter(([, value]) => value));
      if (params.get('ordering') === '-uploaded_at') params.delete('ordering');
      location.assign(params.size ? `?${params}` : location.pathname);
    });
  }

  // ------------------------------------------------------------------- Theme

  function initTheme() {
    const systemDark = matchMedia('(prefers-color-scheme: dark)');
    const saved = () => document.cookie.match(/(?:^|; )theme=(light|dark)/)?.[1];
    const apply = () => {
      document.documentElement.dataset.theme = saved() ?? (systemDark.matches ? 'dark' : 'light');
    };
    systemDark.addEventListener('change', apply);

    const picker = $('[data-theme-picker]');
    if (!picker) return;
    $(`[value=${saved() ?? 'system'}]`, picker).checked = true;
    picker.addEventListener('change', ({ target }) => {
      const maxAge = target.value === 'system' ? 0 : 365 * 24 * 60 * 60;
      document.cookie = `theme=${target.value}; max-age=${maxAge}; path=/; SameSite=Lax`;
      apply();
    });
  }

  // ------------------------------------------------------------------- Start

  document.addEventListener('click', (event) => {
    const hit = (selector) => event.target.closest(selector);
    let target;
    if ((target = hit('[data-toggle-url]'))) return toggle(target);
    if ((target = hit('[data-toast-close]'))) return target.closest('[data-toast]').remove();
    if ((target = hit('[data-dialog-close]'))) return target.closest('dialog').close();
    if (hit('[data-upload-open]')) return openUpload();
    if ((target = hit('[data-confirm]'))) return openConfirm(target);
    if ((target = hit('[data-report]'))) return openReport(target);
    if ((target = hit('[data-lightbox]'))) return openLightbox(target);
    if ((target = hit('[data-post-open]'))) {
      // Strg/Cmd/Mittelklick: wie gewohnt in neuem Tab öffnen
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.button) return;
      event.preventDefault();
      loadInto($('#post-dialog'), target.dataset.postOpen, initCarousels);
    }
  });

  // Doppelklick auf Löschen, Melden & Co. darf nicht zweimal absenden
  document.addEventListener('submit', ({ target }) => {
    if (target.method === 'post' && !('uploadForm' in target.dataset)) {
      setTimeout(() => $$('[type=submit]', target).forEach((button) => { button.disabled = true; }));
    }
  });
  addEventListener('pageshow', (event) => {
    if (event.persisted) $$('form [type=submit]').forEach((button) => { button.disabled = false; });
  });

  initTheme();
  initDialogs();
  initCarousels();
  initCounters();
  initFilters();
  initLoadMore();
  $$('[data-upload-form]').forEach(initUploadForm);
  $$('#toasts [data-toast]').forEach(startToast);
})();
