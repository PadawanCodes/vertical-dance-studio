/* Story viewer (Vertical Wrapped). Vanilla JS, no dependencies.
   Markup contract: see templates/wrapped.html ([data-story], [data-story-card], ...).
   One card at a time; no automatic advancement. */
(function () {
  'use strict';

  var root = document.querySelector('[data-story]');
  if (!root) { return; }

  var cards = Array.prototype.slice.call(root.querySelectorAll('[data-story-card]'));
  if (!cards.length) { return; }

  var progress = root.querySelector('[data-story-progress]');
  var stage = root.querySelector('[data-story-stage]');
  var prevBtn = root.querySelector('[data-story-prev]');
  var nextBtn = root.querySelector('[data-story-next]');
  var closeLink = root.querySelector('[data-story-close]');
  var count = root.querySelector('[data-story-count]');
  var status = root.querySelector('[data-story-status]');
  var index = 0;

  // Full-screen: lift the viewer out of the page layout and take everything else out of the tab order.
  document.body.appendChild(root);
  document.body.classList.add('wr-story-open');
  Array.prototype.forEach.call(document.body.children, function (el) {
    if (el !== root && el.tagName !== 'SCRIPT') { el.setAttribute('inert', ''); }
  });

  var segments = cards.map(function () {
    var li = document.createElement('li');
    li.className = 'wr-seg';
    progress.appendChild(li);
    return li;
  });

  function setFocusable(card, on) {
    if (on) { card.removeAttribute('inert'); card.removeAttribute('aria-hidden'); }
    else { card.setAttribute('inert', ''); card.setAttribute('aria-hidden', 'true'); }
  }

  function go(target) {
    target = Math.max(0, Math.min(cards.length - 1, target));
    var changed = target !== index || !root.hasAttribute('data-ready');
    index = target;

    cards.forEach(function (card, i) {
      card.classList.toggle('is-active', i === index);
      card.classList.toggle('is-before', i < index);
      card.classList.toggle('is-after', i > index);
      setFocusable(card, i === index);
    });
    segments.forEach(function (seg, i) {
      seg.classList.toggle('is-done', i < index);
      seg.classList.toggle('is-current', i === index);
    });

    // Controls follow the active card's own colour.
    root.style.setProperty('--wr-ui', cards[index].style.getPropertyValue('--wr-fg'));

    var focused = document.activeElement;
    prevBtn.disabled = index === 0;
    nextBtn.disabled = index === cards.length - 1;
    if (focused === prevBtn && prevBtn.disabled) { nextBtn.focus(); }
    if (focused === nextBtn && nextBtn.disabled) { prevBtn.focus(); }

    count.textContent = (index + 1) + ' / ' + cards.length;
    if (changed) {
      status.textContent = 'Card ' + (index + 1) + ' of ' + cards.length + ': ' + (cards[index].getAttribute('aria-label') || '');
      cards[index].scrollTop = 0;
    }
    root.setAttribute('data-ready', '');
  }

  prevBtn.addEventListener('click', function () { go(index - 1); });
  nextBtn.addEventListener('click', function () { go(index + 1); });

  // Keyboard
  document.addEventListener('keydown', function (e) {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) { return; }
    if (e.key === 'ArrowRight') { e.preventDefault(); go(index + 1); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); go(index - 1); }
    else if (e.key === 'Escape') { e.preventDefault(); closeLink.click(); }
  });

  // Swipe: a mostly horizontal drag of at least 48px. Vertical scrolling inside a card is left to the browser.
  var startX = 0;
  var startY = 0;
  var tracking = false;
  stage.addEventListener('pointerdown', function (e) {
    if (e.pointerType === 'mouse' && e.button !== 0) { return; }
    tracking = true;
    startX = e.clientX;
    startY = e.clientY;
  });
  stage.addEventListener('pointerup', function (e) {
    if (!tracking) { return; }
    tracking = false;
    var dx = e.clientX - startX;
    var dy = e.clientY - startY;
    if (Math.abs(dx) >= 48 && Math.abs(dx) > Math.abs(dy) * 1.5) { go(index + (dx < 0 ? 1 : -1)); }
  });
  stage.addEventListener('pointercancel', function () { tracking = false; });

  go(0);
  nextBtn.focus({ preventScroll: true });
})();
