/* Glamora: small, dependency-free interactions shared by every page. */
(function () {
  'use strict';

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ---------- floating petals and leaves ---------- */
  $$('[data-petals]').forEach(function (box) {
    if (reduceMotion) return;
    var count = parseInt(box.getAttribute('data-petals'), 10) || 8;
    for (var i = 0; i < count; i++) {
      var p = document.createElement('i');
      p.className = 'petal' + (i % 4 === 3 ? ' is-leaf' : '');
      var size = 9 + Math.random() * 12;
      p.style.setProperty('--x', (Math.random() * 100).toFixed(1) + '%');
      p.style.setProperty('--s', size.toFixed(1) + 'px');
      p.style.setProperty('--d', (16 + Math.random() * 16).toFixed(1) + 's');
      p.style.setProperty('--delay', (-Math.random() * 30).toFixed(1) + 's');
      p.style.setProperty('--sway', ((Math.random() < 0.5 ? -1 : 1) * (30 + Math.random() * 90)).toFixed(0) + 'px');
      p.style.setProperty('--o', (0.45 + Math.random() * 0.4).toFixed(2));
      box.appendChild(p);
    }
  });

  /* ---------- mobile navigation ---------- */
  var openNav = $('[data-nav-open]');
  if (openNav) {
    openNav.addEventListener('click', function () { document.body.classList.add('nav-open'); });
    $$('[data-nav-close]').forEach(function (el) {
      el.addEventListener('click', function () { document.body.classList.remove('nav-open'); });
    });
  }

  /* ---------- modals ---------- */
  var lastFocus = null;
  function openModal(modal) {
    lastFocus = document.activeElement;
    modal.hidden = false;
    document.body.style.overflow = 'hidden';
    var focusable = $('[data-autofocus], button, [href], input', modal);
    if (focusable) focusable.focus();
  }
  function closeModal(modal) {
    modal.hidden = true;
    document.body.style.overflow = '';
    if (lastFocus) lastFocus.focus();
  }
  $$('.modal').forEach(function (modal) {
    modal.addEventListener('click', function (e) {
      if (e.target === modal || e.target.closest('[data-modal-close]')) closeModal(modal);
    });
  });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    $$('.modal').forEach(function (m) { if (!m.hidden) closeModal(m); });
    document.body.classList.remove('nav-open');
  });

  /* ---------- "are you sure?" before deleting ---------- */
  var confirmModal = $('#confirmModal');
  $$('[data-confirm]').forEach(function (trigger) {
    trigger.addEventListener('click', function (e) {
      if (!confirmModal) return;
      e.preventDefault();
      e.stopPropagation();
      $('#confirmForm', confirmModal).action = trigger.getAttribute('data-confirm');
      $('#confirmTitle', confirmModal).textContent = trigger.getAttribute('data-confirm-title') || 'Delete?';
      $('#confirmText', confirmModal).textContent = trigger.getAttribute('data-confirm-text') || 'Are you sure?';
      $('#confirmBtn', confirmModal).textContent = trigger.getAttribute('data-confirm-button') || 'Confirm Delete';
      openModal(confirmModal);
    });
  });

  /* ---------- full image viewer ---------- */
  // one listener for the whole page, so pictures added later (the Mix & Match panel) work too
  var viewer = $('#viewerModal');
  document.addEventListener('click', function (e) {
    var trigger = e.target.closest && e.target.closest('[data-view-image]');
    if (!trigger || !viewer) return;
    e.preventDefault();
    (function () {
      var img = $('#viewerImg', viewer);
      img.src = trigger.getAttribute('data-view-image');
      img.alt = trigger.getAttribute('data-view-title') || '';
      $('#viewerTitle', viewer).textContent = trigger.getAttribute('data-view-title') || '';
      $('#viewerMeta', viewer).textContent = trigger.getAttribute('data-view-meta') || '';
      var text = trigger.getAttribute('data-view-text') || '';
      $('#viewerText', viewer).textContent = text;
      $('#viewerText', viewer).hidden = !text;
      openModal(viewer);
    })();
  });

  /* ---------- show / hide password ---------- */
  $$('[data-reveal]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var input = btn.parentNode.querySelector('input');
      var show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      btn.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
      $('use', btn).setAttribute('href', show ? '#i-eye-off' : '#i-eye');
    });
  });

  /* ---------- upload drop zone with preview ---------- */
  $$('[data-dropzone]').forEach(function (zone) {
    var input = $('input[type=file]', zone);
    var preview = $('[data-preview]', zone);
    var title = $('[data-drop-title]', zone);
    var error = $('[data-drop-error]', zone.parentNode);
    var serverError = $('[data-server-error]', zone.parentNode);   // e.g. "This photo is larger than 5 MB."
    var maxBytes = parseInt(zone.getAttribute('data-max-bytes'), 10) || 0;
    function show(file) {
      if (!file) return;
      if (maxBytes && file.size > maxBytes) {
        input.value = '';
        if (error) { error.textContent = 'This photo is larger than ' + Math.round(maxBytes / 1048576) + ' MB. Please choose a smaller one.'; error.hidden = false; }
        return;
      }
      if (error) error.hidden = true;
      if (serverError) serverError.hidden = true;   // a new photo has been chosen
      preview.src = URL.createObjectURL(file);
      preview.hidden = false;
      zone.classList.add('has-file');
      if (title) title.textContent = file.name + ' (tap to change)';
    }
    input.addEventListener('change', function () { show(input.files && input.files[0]); });
    ['dragenter', 'dragover'].forEach(function (ev) {
      zone.addEventListener(ev, function (e) { e.preventDefault(); zone.classList.add('is-over'); });
    });
    ['dragleave', 'drop'].forEach(function (ev) {
      zone.addEventListener(ev, function () { zone.classList.remove('is-over'); });
    });
    zone.addEventListener('drop', function (e) {
      e.preventDefault();
      if (e.dataTransfer && e.dataTransfer.files.length) {
        input.files = e.dataTransfer.files;
        show(input.files[0]);
      }
    });
  });

  /* ---------- busy buttons on long AI requests ---------- */
  $$('form[data-busy]').forEach(function (form) {
    form.addEventListener('submit', function () {
      var btn = $('[type=submit]', form);
      if (btn) { btn.disabled = true; btn.textContent = form.getAttribute('data-busy'); }
    });
  });

  /* ---------- toasts ---------- */
  $$('.toast').forEach(function (toast, i) {
    function dismiss() {
      toast.classList.add('is-leaving');
      setTimeout(function () { toast.remove(); }, 350);
    }
    $('button', toast).addEventListener('click', dismiss);
    setTimeout(dismiss, 5200 + i * 600);
  });

  /* ---------- countdown to the next try-on allowance ---------- */
  function waitText(ms) {
    var minutes = Math.max(0, Math.ceil(ms / 60000));
    var h = Math.floor(minutes / 60), m = minutes % 60;
    if (h === 0 && m <= 1) return m === 0 ? 'less than a minute' : '1 minute';
    var parts = [];
    if (h) parts.push(h + ' hour' + (h === 1 ? '' : 's'));
    if (m) parts.push(m + ' minute' + (m === 1 ? '' : 's'));
    return parts.join(' and ');
  }
  $$('[data-countdown]').forEach(function (el) {
    var target = new Date(el.getAttribute('data-countdown')).getTime();
    var limit = el.getAttribute('data-limit') || '5';
    function tick() {
      var left = target - Date.now();
      if (left <= 0) { window.location.reload(); return; }   // the allowance is full again: show it
      el.textContent = 'Your next ' + limit + ' attempts will be available in ' + waitText(left) + '.';
    }
    tick();
    setInterval(tick, 20000);
  });

  /* ---------- virtual try-on: picking items ---------- */
  var tryForm = $('#tryonForm');
  if (tryForm) {
    var boxes = $$('input[name="cloth_ids"]', tryForm);
    var summary = $('#summary');
    var hint = $('#hint');
    var btn = $('#tryBtn');
    var UPPER_SLOTS = ['upper', 'layer'];
    var clashes = function (a, b) {
      // dresses and sarees are worn alone; otherwise one item per body area
      if (a.dataset.slot === 'solo' || b.dataset.slot === 'solo') return true;
      if (a.dataset.slot === b.dataset.slot) return true;
      return UPPER_SLOTS.indexOf(a.dataset.slot) > -1 && UPPER_SLOTS.indexOf(b.dataset.slot) > -1;
    };
    var refresh = function () {
      var picked = boxes.filter(function (b) { return b.checked; });
      summary.innerHTML = picked.length
        ? 'Wearing: ' + picked.map(function (b) { return '<b>' + b.dataset.label.replace(/</g, '&lt;') + '</b>'; }).join(' + ')
        : 'Nothing selected yet';
      btn.disabled = picked.length === 0;
    };
    boxes.forEach(function (box) {
      box.addEventListener('change', function () {
        hint.textContent = '';
        if (!box.checked) { refresh(); return; }
        var cleared = boxes.filter(function (o) { return o !== box && o.checked && clashes(box, o); });
        cleared.forEach(function (o) { o.checked = false; });
        if (cleared.length) {
          if (box.dataset.kind === 'saree') hint.textContent = 'A saree is worn on its own, so the other items were unselected.';
          else if (box.dataset.kind === 'dress') hint.textContent = 'A dress is worn on its own, so the other items were unselected.';
          else if (cleared.some(function (o) { return o.dataset.slot === 'solo'; })) hint.textContent = 'Dresses and sarees are worn on their own, so it was unselected.';
          else hint.textContent = 'Swapped: one item per body area.';
        }
        refresh();
      });
    });
    refresh();

    tryForm.addEventListener('submit', function (e) {
      // no attempts left: show the friendly message straight away (the server checks this too)
      if (tryForm.getAttribute('data-remaining') === '0') {
        e.preventDefault();
        var limitModal = $('#limitModal');
        if (limitModal) openModal(limitModal);
        return;
      }
      var picked = boxes.filter(function (b) { return b.checked; });
      var secs = picked.length > 1 ? '1 to 2 minutes' : 'up to a minute';
      $('#loadingText').textContent = 'Dressing your avatar… this takes ' + secs + '. Please don’t refresh.';
      $('#loading').hidden = false;
      btn.disabled = true;
      btn.textContent = 'Working…';
    });
  }

  /* ---------- Mix & Match: the rating follows the picks ---------- */
  var mixForm = $('#mixForm');
  var panel = $('#matchResult');
  if (mixForm && panel && window.fetch) {
    var mixBoxes = $$('input[name="items"]', mixForm);
    var mixSummary = $('#mixSummary');
    var mixJump = $('#mixJump');
    var rateUrl = panel.getAttribute('data-rate-url');
    var pending = null, request = 0;
    $('#mixSubmit').hidden = true;   // with JavaScript the rating is live, so the button is not needed

    var showSummary = function () {
      var card = $('.match-card', panel);
      var score = card && card.getAttribute('data-score');
      var picked = mixBoxes.filter(function (b) { return b.checked; }).length;
      if (score) {
        mixSummary.innerHTML = 'Rating: <b>' + score + '/100</b> · ' + card.getAttribute('data-label').replace(/</g, '&lt;');
      } else {
        mixSummary.textContent = picked === 1 ? 'Pick one more piece to see the rating.' : 'Select at least two pieces to see their rating.';
      }
      mixJump.hidden = !score;
    };
    var update = function () {
      var ids = mixBoxes.filter(function (b) { return b.checked; }).map(function (b) { return b.value; }).join(',');
      var mine = ++request;
      panel.classList.add('is-loading');
      fetch(rateUrl + '?items=' + ids, { credentials: 'same-origin' })
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
        .then(function (html) {
          if (mine !== request) return;   // a newer pick has already been sent
          panel.innerHTML = html;
          showSummary();
          // keep the address in step, so a refresh or the back button shows the same outfit
          history.replaceState(null, '', window.location.pathname + (ids ? '?items=' + ids : ''));
        })
        .catch(function () { if (mine === request) mixSummary.textContent = 'The rating could not be updated. Please try again.'; })
        .then(function () { if (mine === request) panel.classList.remove('is-loading'); });
    };
    mixBoxes.forEach(function (box) {
      box.addEventListener('change', function () {
        clearTimeout(pending);
        pending = setTimeout(update, 120);
      });
    });
    showSummary();
  }

  /* ---------- landing hero slides ---------- */
  var slides = $$('[data-hero-slide]');
  if (slides.length > 1) {
    var dots = $$('[data-hero-dot]');
    var current = 0, timer = null;
    var go = function (n) {
      current = (n + slides.length) % slides.length;
      slides.forEach(function (s, i) { s.classList.toggle('is-active', i === current); });
      dots.forEach(function (d, i) { d.classList.toggle('is-active', i === current); });
    };
    var restart = function () {
      if (timer) clearInterval(timer);
      if (!reduceMotion) timer = setInterval(function () { go(current + 1); }, 6500);
    };
    dots.forEach(function (d, i) { d.addEventListener('click', function () { go(i); restart(); }); });
    var prev = $('[data-hero-prev]'), next = $('[data-hero-next]');
    if (prev) prev.addEventListener('click', function () { go(current - 1); restart(); });
    if (next) next.addEventListener('click', function () { go(current + 1); restart(); });
    restart();
  }

  /* ---------- couture in motion: repeating scroll fly-in ---------- */
  var stage = $('[data-couture-stage]');
  if (stage) {
    if ('IntersectionObserver' in window && !reduceMotion) {
      var stageObserver = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            stage.classList.add('is-flown');
          } else {
            stage.classList.remove('is-flown');
          }
        });
      }, { threshold: 0.2 });
      stageObserver.observe(stage);
    } else {
      stage.classList.add('is-flown');
    }
  }
})();
