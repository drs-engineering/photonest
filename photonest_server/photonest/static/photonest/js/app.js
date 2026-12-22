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

  async function request(url, { background = false, ...options } = {}) {
    const response = await fetch(url, {
      ...options,
      headers: {
        'X-CSRFToken': $('meta[name="csrf-token"]')?.content ?? '',
        'X-Requested-With': 'XMLHttpRequest',
        ...options.headers,
      },
    });
    if (response.redirected && new URL(response.url).pathname.startsWith('/accounts/login')) {
      // Sitzung abgelaufen: Neuladen führt zur Anmeldung und zurück. Nicht aus dem
      // Hintergrund, sonst wäre ein angefangener Beitrag plötzlich weg.
      if (!background) location.reload();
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

  const toggledAt = new Map(); // wann zuletzt selbst geklickt wurde, siehe initLiveUpdates()

  function renderToggle(key, active, count) {
    $$(`[data-toggle-key="${key}"]`).forEach((button) => {
      button.setAttribute('aria-pressed', active);
      const label = $('[data-toggle-count]', button);
      if (label && count !== undefined) label.textContent = count;
    });
  }

  async function toggle(button) {
    if (button.dataset.busy) return;
    const key = button.dataset.toggleKey;
    const twins = $$(`[data-toggle-key="${key}"]`);
    const wasActive = button.getAttribute('aria-pressed') === 'true';
    const oldCount = $('[data-toggle-count]', button)?.textContent;
    const render = (active, count) => renderToggle(key, active, count);

    // Sofort anzeigen, bei einem Fehler zurücknehmen
    twins.forEach((twin) => { twin.dataset.busy = '1'; });
    toggledAt.set(key, Infinity);
    render(!wasActive, oldCount === undefined ? undefined : Number(oldCount) + (wasActive ? -1 : 1));
    try {
      const data = await (await request(button.dataset.toggleUrl, { method: 'POST' })).json();
      render(data.active, data.count);
    } catch {
      render(wasActive, oldCount);
      showError('Das hat nicht geklappt. Bitte versuche es noch einmal.');
    } finally {
      twins.forEach((twin) => { delete twin.dataset.busy; });
      toggledAt.set(key, performance.now());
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
        if (dialog.id === 'post-dialog') { // dort weitermachen, wohin geblättert wurde
          if (openCard) $('[data-post-open]', openCard).focus({ preventScroll: true });
          openCard = null;
        }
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
    const showLoading = () => {
      if (token === loadToken) body.replaceChildren($('#dialog-loading').content.cloneNode(true));
    };
    // Beim Blättern bleibt der alte Beitrag kurz stehen, sonst flackert es
    const spinner = setTimeout(showLoading, 400);
    if (!dialog.open) showLoading();
    show(dialog);
    try {
      const html = await (await request(url)).text();
      if (token !== loadToken) return; // inzwischen wurde etwas anderes geöffnet
      clearTimeout(spinner);
      body.innerHTML = html;
      onReady(body);
    } catch {
      if (token !== loadToken) return;
      clearTimeout(spinner);
      body.replaceChildren($('#dialog-error').content.cloneNode(true));
      $('[data-dialog-retry]', body).addEventListener('click', () => loadInto(dialog, url, onReady));
    }
  }

  let openCard = null; // Karte des offenen Beitrags, damit man von dort weiterblättern kann

  function openPost(link, { atLastImage = false } = {}) {
    const dialog = $('#post-dialog');
    openCard = link.closest('[data-post]');
    return loadInto(dialog, link.dataset.postOpen, (body) => {
      initCarousels(body);
      if (atLastImage) carousels.get($('[data-carousel]', body))?.goTo(-1, 'instant');
      body.parentElement.scrollTop = 0;
      // Sonst läge der Fokus auf „Schließen“ und die Leertaste würde den Beitrag zumachen
      body.focus({ preventScroll: true });
    });
  }

  async function openNeighbour(direction, options) {
    const find = () => {
      const card = direction > 0 ? openCard?.nextElementSibling : openCard?.previousElementSibling;
      return card && $('[data-post-open]', card);
    };
    if (!find() && direction > 0) await loadMore?.();
    const link = find();
    if (!link) return false;
    openPost(link, options);
    openCard.scrollIntoView({ block: 'nearest' }); // im Hintergrund mitgehen
    return true;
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

  let lightboxTrigger = null;

  function stepLightbox(direction) {
    const carousel = lightboxTrigger.closest('[data-carousel]');
    const photos = $$('[data-lightbox]', carousel);
    if (photos.length < 2) return;
    const next = photos.at((photos.indexOf(lightboxTrigger) + direction) % photos.length);
    openLightbox(next);
    // Darunter mitblättern, damit man beim Schließen beim selben Foto ist
    carousels.get(carousel).goTo($$('[data-slide]', carousel).indexOf(next.closest('[data-slide]')), 'instant');
  }

  function openLightbox(trigger) {
    const dialog = $('#lightbox');
    const image = $('img', dialog);
    lightboxTrigger = trigger;
    const preview = $('img', trigger);
    image.src = preview.currentSrc || preview.src; // sofort die Vorschau, dann das Original
    const url = trigger.dataset.lightbox;
    image.dataset.original = url;
    const original = new Image();
    // Inzwischen kann schon ein anderes Foto offen sein
    original.onload = () => { if (image.dataset.original === url) image.src = url; };
    original.src = url;
    show(dialog);
  }

  // ---------------------------------------------------------------- Karussell

  const carousels = new WeakMap(); // Element → { count, position, goTo }, nur bei mehreren Medien

  function initCarousels(root = document) {
    $$('[data-carousel]', root).forEach((carousel) => {
      const track = $('[data-carousel-track]', carousel);
      const slides = $$('[data-slide]', track);
      const download = $('[data-carousel-download]', carousel.closest('[data-post-detail]'));
      if (slides.length < 2) return;

      // Das Ziel merken: Beim weichen Scrollen hinkt das sichtbare Bild nach und
      // schnelles Drücken würde sonst Bilder verschlucken.
      let target = 0;
      let settled;
      const goTo = (index, behavior = 'smooth') => {
        clearTimeout(settled);
        target = (index + slides.length) % slides.length;
        track.scrollTo({ left: target * track.clientWidth, behavior });
      };
      track.addEventListener('scroll', () => { // auch nach Wischen stimmt das Ziel wieder
        clearTimeout(settled);
        settled = setTimeout(() => {
          target = Math.round(track.scrollLeft / track.clientWidth) || 0;
        }, 150);
      }, { passive: true });
      $('[data-carousel-prev]', carousel).addEventListener('click', () => goTo(target - 1));
      $('[data-carousel-next]', carousel).addEventListener('click', () => goTo(target + 1));
      carousels.set(carousel, { count: slides.length, position: () => target, goTo });

      const observer = new IntersectionObserver((entries) => {
        const visible = entries.find((entry) => entry.isIntersecting);
        if (!visible) return;
        const current = slides.indexOf(visible.target);
        carousel.dataset.index = current;
        $('[data-carousel-index]', carousel).textContent = current + 1;
        if (download) download.href = visible.target.dataset.download;
        slides.forEach((slide, i) => {
          if (i === current) return;
          $('video', slide)?.pause();
          $('video', slide)?.blur(); // die Leertaste gehört dem sichtbaren Video
        });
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

  // Kleine Stücke passen durch jeden Webserver und Proxy. Muss zu uploads.py passen.
  const CHUNK_BYTES = 5 * 1024 * 1024;
  const RETRY_SECONDS = [1, 3, 8, 15, 30];
  const STALLED_MS = 60000;
  const SESSION_EXPIRED = 'Deine Sitzung ist abgelaufen. Lade die Seite neu und melde dich wieder an.';

  class UploadFailed extends Error {
    constructor(messages, status) { super(messages[0]); this.messages = messages; this.status = status; }
  }

  /** POST mit Fortschritt (kann fetch nicht). Liefert das JSON der App oder wirft einen Fehler. */
  function post(url, body, onProgress = () => {}) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      let stalled;
      const alive = () => { clearTimeout(stalled); stalled = setTimeout(() => xhr.abort(), STALLED_MS); };
      const offline = () => { clearTimeout(stalled); reject(new Error('Verbindung unterbrochen')); };

      xhr.open('POST', url);
      xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
      xhr.setRequestHeader('X-CSRFToken', $('meta[name="csrf-token"]')?.content ?? '');
      if (body instanceof Blob) xhr.setRequestHeader('Content-Type', 'application/octet-stream');
      xhr.upload.addEventListener('progress', (event) => { alive(); onProgress(event.loaded); });
      xhr.addEventListener('error', offline);
      xhr.addEventListener('abort', offline);
      xhr.addEventListener('load', () => {
        clearTimeout(stalled);
        let data = null;
        try { data = JSON.parse(xhr.responseText); } catch { /* keine Antwort der App, z. B. von Nginx */ }
        if (data && xhr.status === 200) resolve(data);
        else if (data?.errors) reject(new UploadFailed(data.errors, xhr.status));
        else if (xhr.status === 403 || xhr.status === 200) reject(new UploadFailed([SESSION_EXPIRED], xhr.status));
        else if (xhr.status === 413) reject(new UploadFailed(['Der Webserver nimmt die Datei nicht an. Bitte gib deiner Lehrkraft Bescheid.'], 413));
        else reject(new Error(`HTTP ${xhr.status}`)); // z. B. 502, während die App neu startet
      });
      alive();
      xhr.send(body);
    });
  }

  /** Überträgt eine Datei Stück für Stück. `state` merkt sich den Stand für einen neuen Versuch. */
  async function uploadFile(url, file, state, onProgress, onRetry) {
    let failures = 0;
    while (state.done < file.size) {
      const chunk = new Blob([file.slice(state.done, state.done + CHUNK_BYTES)]);
      try {
        const { size } = await post(
          `${url}?id=${state.id}&offset=${state.done}`, chunk, (loaded) => onProgress(state.done + Math.min(loaded, chunk.size)),
        );
        state.done = size;
        failures = 0;
        onProgress(state.done);
      } catch (error) {
        if (error.status === 409 && !state.restarted) {
          Object.assign(state, { done: 0, restarted: true }); // der Server hat den Anfang schon aufgeräumt
        } else if (error instanceof UploadFailed) throw error;
        if (failures >= RETRY_SECONDS.length) throw error;
        onRetry();
        await new Promise((resolve) => { setTimeout(resolve, RETRY_SECONDS[failures] * 1000); });
        failures += 1;
      }
    }
  }

  const newUploadId = () => Array.from(
    crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0'),
  ).join('');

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
        } else if (!file.size) {
          problems.push(`„${file.name}“ ist leer.`);
        } else if (files.reduce((sum, f) => sum + f.size, file.size) > maxBytes) {
          problems.push(`„${file.name}“ ist zu groß. Zusammen sind höchstens ${root.dataset.maxLabel} möglich.`);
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

    const uploadUrl = $('[data-uploader]', form).dataset.uploadUrl;
    const states = new Map(); // Datei -> { id, done }

    const showProgress = (loaded, total, text) => {
      const percent = total ? Math.floor((loaded / total) * 100) : 100;
      $('progress', progress).value = percent;
      $('[data-progress-percent]', progress).textContent = `${percent} %`;
      $('[data-progress-text]', progress).textContent = text;
    };

    const publish = async () => {
      const files = getFiles();
      const total = files.reduce((sum, file) => sum + file.size, 0);
      let before = 0;
      for (const file of files) {
        if (!states.has(file)) states.set(file, { id: newUploadId(), done: 0 });
        const state = states.get(file);
        const label = files.length > 1 ? `Datei ${files.indexOf(file) + 1} von ${files.length}` : 'Wird hochgeladen';
        const update = (done, text = label) => showProgress(before + done, total, text);
        update(state.done);
        await uploadFile(uploadUrl, file, state, update, () => update(state.done, 'Verbindung unterbrochen, neuer Versuch …'));
        before += file.size;
      }
      showProgress(total, total, 'Wird gespeichert');
      const data = new FormData(form);
      data.delete('media_files');
      files.forEach((file) => data.append('uploads', JSON.stringify({ id: states.get(file).id, name: file.name, size: file.size })));
      return post(form.action, data);
    };

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if ('uploading' in form.dataset) return;
      if (needsFile && !getFiles().length) {
        return showFormErrors(form, ['Bitte wähle mindestens ein Foto oder Video aus.']);
      }
      showFormErrors(form, []);
      setUploading(true);
      // Ein gesperrtes Handy würde den Upload anhalten
      const wakeLock = await navigator.wakeLock?.request('screen').catch(() => null);
      try {
        const { redirect } = await publish();
        removeEventListener('beforeunload', warnBeforeUnload);
        location.assign(redirect);
      } catch (error) {
        setUploading(false);
        showFormErrors(form, error.messages ?? [
          'Die Verbindung wurde unterbrochen. Tippe noch einmal auf den Knopf, dann geht es an derselben Stelle weiter.',
        ]);
      } finally {
        wakeLock?.release();
      }
    });
  }

  // ----------------------------------------------------------------- Galerie

  let loadMore = null; // lädt die nächste Seite, solange es eine gibt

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
          loadMore = null;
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
    loadMore = load;
  }

  // Hält Galerie und Startseite aktuell: neue Beiträge, Likes und Gelöschtes.
  const REFRESH_MS = 30_000;

  function initLiveUpdates() {
    const grid = $('[data-live]');
    if (!grid) return;
    const limit = Number(grid.dataset.liveLimit ?? Infinity); // Startseite: nur die neuesten
    const button = $('[data-live-show]');
    const idOf = (card) => card.dataset.post;
    const timeOf = (card) => Date.parse($('time', card).dateTime);
    const atTop = () => scrollY < 120;
    let latest = grid.dataset.liveLatest; // fehlt, wenn neue Beiträge nicht oben stehen
    let pending = []; // neue Karten, die noch nicht eingefügt sind
    let tooMany = false;
    let failures = 0;
    let running = false;
    let checkedAt = performance.now();
    let timer;

    const updateButton = () => {
      if (!button) return;
      const count = pending.length;
      $('span', button).textContent = tooMany ? 'Neue Beiträge laden'
        : count === 1 ? '1 neuer Beitrag' : `${count} neue Beiträge`;
      button.hidden = !tooMany && !count;
    };

    const insert = () => {
      const fresh = pending;
      pending = [];
      fresh.forEach((card) => {
        const next = $$('[data-post]', grid).find((other) => timeOf(other) < timeOf(card));
        if (next) next.before(card);
        else if (!loadMore) grid.append(card); // sonst kommt sie beim Weiterscrollen
        if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
          card.animate([{ opacity: 0 }, { opacity: 1 }], 400);
        }
      });
      if (fresh.length) $('[data-live-empty]')?.remove();
      while (grid.children.length > limit) grid.lastElementChild.remove();
      updateButton();
    };

    const apply = (data, asked, startedAt) => {
      asked.forEach((id) => {
        const reactions = data.posts[id];
        if (!reactions) { // gelöscht oder gemeldet
          pending = pending.filter((card) => idOf(card) !== id);
          $$(`[data-post="${id}"]`).forEach((card) => { if (card !== openCard) card.remove(); });
          return;
        }
        const [likes, liked, favored] = reactions;
        [[`like-${id}`, liked, likes], [`favor-${id}`, favored]].forEach(([key, active, count]) => {
          // Die Antwort kennt einen Klick von eben vielleicht noch nicht
          if (!(toggledAt.get(key) > startedAt)) renderToggle(key, active, count);
        });
      });

      const known = new Set([...$$('[data-post]', grid), ...pending].map(idOf));
      const fragment = document.createRange().createContextualFragment(data.html);
      pending.unshift(...$$('[data-post]', fragment).filter((card) => !known.has(idOf(card))));
      if (latest !== undefined) latest = data.latest;
      tooMany ||= data.too_many;
      const total = $('[data-live-total]');
      if (total) total.textContent = `${data.total} ${data.total === 1 ? 'Beitrag' : 'Beiträge'}`;

      // Wer weiter unten schaut, dem sollen die Bilder nicht unter der Hand verrutschen
      if (atTop() || !button) insert();
      else updateButton();
    };

    const check = async () => {
      if (running || document.hidden) return;
      clearTimeout(timer);
      running = true;
      const startedAt = performance.now();
      const isNear = (card) => {
        const { top, bottom } = card.getBoundingClientRect();
        return card === openCard || (bottom > -2 * innerHeight && top < 3 * innerHeight);
      };
      const cards = [...pending, ...$$('[data-post]').filter(isNear)];
      const asked = [...new Set(cards.map(idOf))].slice(0, 200);
      const params = new URLSearchParams(location.search);
      if (latest !== undefined) params.set('after', latest);
      params.set('ids', asked.join('.'));
      try {
        const response = await request(`${grid.dataset.live}?${params}`, { background: true });
        apply(await response.json(), asked, startedAt);
        failures = 0;
      } catch {
        failures += 1; // ohne Verbindung immer seltener probieren
      }
      running = false;
      checkedAt = performance.now();
      timer = setTimeout(check, REFRESH_MS * 2 ** Math.min(failures, 4));
    };

    button?.addEventListener('click', () => {
      if (tooMany) {
        scrollTo(0, 0);
        location.reload();
        return;
      }
      insert();
      scrollTo({ top: 0, behavior: 'smooth' });
    });
    addEventListener('scroll', () => { if (pending.length && atTop()) insert(); }, { passive: true });
    // Im Hintergrund ruht alles, beim Zurückkommen wird gleich nachgesehen
    document.addEventListener('visibilitychange', () => {
      if (performance.now() - checkedAt > 5000) check();
    });
    timer = setTimeout(check, REFRESH_MS);
  }

  const SEARCH_HASH = '#suche';

  function focusSearch() {
    const field = $('[data-filter-form] [type=search]');
    if (!field) return location.assign(`/gallery${SEARCH_HASH}`);
    scrollTo(0, 0);
    field.focus();
    field.select();
  }

  function initFilters() {
    const form = $('[data-filter-form]');
    if (!form) return;
    if (location.hash === SEARCH_HASH) {
      history.replaceState(history.state, '', currentPath());
      focusSearch();
    }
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

  // ------------------------------------------------------------- Tastenkürzel

  // Übersicht für die Benutzer:innen: #shortcuts-dialog in dialogs.html
  function handleShortcut(event) {
    if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
    if (document.fullscreenElement || event.target.closest('input, textarea, select')) return;
    const top = openDialogs.at(-1);
    if (top && !['post-dialog', 'lightbox', 'shortcuts-dialog'].includes(top.id)) return;

    const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    const arrow = { ArrowLeft: -1, ArrowRight: 1 }[key];
    if (event.repeat && !arrow) return;

    if (key === '?' && $('#shortcuts-dialog')) {
      event.preventDefault();
      if (top?.id === 'shortcuts-dialog') top.close();
      else show($('#shortcuts-dialog'));
      return;
    }
    if (top?.id === 'shortcuts-dialog') return;
    if (top?.id === 'lightbox') {
      if (arrow) stepLightbox(arrow);
      else if (key === 'f') top.close();
      else return;
      event.preventDefault();
      return;
    }

    const detail = $('[data-post-detail]', top ?? $('main'));
    const carousel = detail && $('[data-carousel]', detail);
    const slide = detail && $$('[data-slide]', carousel)[carousel.dataset.index ?? 0];
    const video = slide && $('video', slide);
    // Ohne offenen Beitrag gelten L und S für die Karte, auf der man gerade steht
    const post = detail ?? event.target.closest('[data-post]');
    const click = (selector) => post && $(selector, post)?.click();

    const turn = async (direction) => {
      const images = carousels.get(carousel);
      const next = (images?.position() ?? 0) + direction;
      if (images && next >= 0 && next < images.count) return images.goTo(next);
      // Gedrückt halten blättert nur durch die Bilder, nicht durch die ganze Galerie
      if (event.repeat) return undefined;
      if (await openNeighbour(direction, { atLastImage: direction < 0 })) return undefined;
      return images?.goTo(next);
    };

    let action;
    if (arrow) action = detail && (() => turn(arrow));
    else if (key === ' ') {
      // Knöpfe, Links und ein angeklicktes Video reagieren selbst auf die Leertaste
      action = video && !event.target.closest('button, a, summary, video')
        && (() => (video.paused ? video.play().catch(() => {}) : video.pause()));
    } else {
      action = {
        j: top && (() => openNeighbour(1)),
        k: top && (() => openNeighbour(-1)),
        l: () => click('[data-toggle-key^="like-"]'),
        s: () => click('[data-toggle-key^="favor-"]'),
        f: slide && (() => (video ? video.requestFullscreen() : $('[data-lightbox]', slide)?.click())),
        m: video && (() => { video.muted = !video.muted; }),
        n: !top && $('#upload-dialog') && openUpload,
        '/': !top && $('#upload-dialog') && focusSearch,
      }[key];
    }
    if (!action) return;
    event.preventDefault();
    action();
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
    if (hit('[data-shortcuts-open]')) return show($('#shortcuts-dialog'));
    if ((target = hit('[data-confirm]'))) return openConfirm(target);
    if ((target = hit('[data-report]'))) return openReport(target);
    if ((target = hit('[data-lightbox]'))) return openLightbox(target);
    if ((target = hit('[data-post-open]'))) {
      // Strg/Cmd/Mittelklick: wie gewohnt in neuem Tab öffnen
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.button) return;
      event.preventDefault();
      openPost(target);
    }
  });
  document.addEventListener('keydown', handleShortcut);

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
  initLiveUpdates();
  $$('[data-upload-form]').forEach(initUploadForm);
  $$('#toasts [data-toast]').forEach(startToast);
})();
