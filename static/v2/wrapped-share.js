/* Vertical Wrapped: shareable summary image (1080 x 1920, 9:16 for Instagram Stories).
   Vanilla JS, no dependencies. The card's preview IS the export: one canvas is drawn at full size
   and shown scaled down, so what you see is what you download.
   Data comes from the page as JSON (year, Vertical Vibe, highlight counts). It carries no account
   details, no balances and nothing about other students. */
(function () {
  'use strict';

  var root = document.querySelector('[data-wrapped-share]');
  var dataEl = document.querySelector('[data-share-data]');
  if (!root || !dataEl) { return; }

  var data;
  try { data = JSON.parse(dataEl.textContent); } catch (e) { return; }

  var canvas = root.querySelector('[data-share-canvas]');
  var downloadBtn = root.querySelector('[data-share-download]');
  var shareBtn = root.querySelector('[data-share-native]');
  var statusEl = root.querySelector('[data-share-status]');
  if (!canvas || !canvas.getContext || !downloadBtn) { return; }

  var W = 1080;
  var H = 1920;
  var FILE_NAME = 'vertical-wrapped-' + String(data.year).replace(/[^0-9A-Za-z]+/g, '-') + '.png';
  var DISPLAY = '"Playfair Display", Georgia, serif';
  var BODY = '"DM Sans", system-ui, -apple-system, "Segoe UI", sans-serif';
  var MONO = '"DM Mono", ui-monospace, Menlo, monospace';
  var PAPER = '#fbf8f1';
  var INK = '#181816';

  var blob = null;
  var file = null;

  function say(text) { if (statusEl) { statusEl.textContent = text || ''; } }

  /* ---------- Drawing helpers ---------- */
  function rgba(hex, alpha) {
    var n = parseInt(hex.slice(1), 16);
    return 'rgba(' + (n >> 16 & 255) + ',' + (n >> 8 & 255) + ',' + (n & 255) + ',' + alpha + ')';
  }

  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function sparkle(ctx, cx, cy, r) {
    ctx.beginPath();
    ctx.moveTo(cx, cy - r);
    ctx.quadraticCurveTo(cx, cy, cx + r, cy);
    ctx.quadraticCurveTo(cx, cy, cx, cy + r);
    ctx.quadraticCurveTo(cx, cy, cx - r, cy);
    ctx.quadraticCurveTo(cx, cy, cx, cy - r);
    ctx.closePath();
    ctx.fill();
  }

  // Letter-spaced text drawn glyph by glyph (ctx.letterSpacing is not available everywhere).
  function spaced(ctx, text, x, y, spacing, align) {
    var widths = [];
    var total = 0;
    var i;
    for (i = 0; i < text.length; i++) {
      widths.push(ctx.measureText(text.charAt(i)).width);
      total += widths[i] + (i < text.length - 1 ? spacing : 0);
    }
    var cx = align === 'center' ? x - total / 2 : (align === 'right' ? x - total : x);
    ctx.textAlign = 'left';
    for (i = 0; i < text.length; i++) {
      ctx.fillText(text.charAt(i), cx, y);
      cx += widths[i] + spacing;
    }
    return total;
  }

  // Largest font size (down to ``min``) at which ``text`` fits ``maxWidth``.
  function fit(ctx, text, maxWidth, font, start, min) {
    var size = start;
    ctx.font = font(size);
    while (size > min && ctx.measureText(text).width > maxWidth) {
      size -= 4;
      ctx.font = font(size);
    }
    return size;
  }

  function wrapLines(ctx, text, maxWidth) {
    var words = text.split(/\s+/);
    var lines = [];
    var line = '';
    words.forEach(function (word) {
      var next = line ? line + ' ' + word : word;
      if (line && ctx.measureText(next).width > maxWidth) { lines.push(line); line = word; }
      else { line = next; }
    });
    if (line) { lines.push(line); }
    return lines;
  }

  function loadImage(src) {
    return new Promise(function (resolve, reject) {
      var img = new Image();
      img.onload = function () { resolve(img); };
      img.onerror = reject;
      img.src = src;
    });
  }

  function svgImage(markup, size) {
    var sized = markup.replace(/<svg /, '<svg width="' + size + '" height="' + size + '" ');
    return loadImage('data:image/svg+xml;charset=utf-8,' + encodeURIComponent(sized));
  }

  // The studio logo is a single-colour SVG; recolour it to suit the card.
  function logoImage(url, colour) {
    return fetch(url, { credentials: 'same-origin' })
      .then(function (res) { return res.ok ? res.text() : Promise.reject(new Error('logo')); })
      .then(function (text) {
        var box = /viewBox="[\d.\s-]*?([\d.]+)\s+([\d.]+)"/.exec(text);
        var w = box ? parseFloat(box[1]) : 860;
        var h = box ? parseFloat(box[2]) : 305;
        var tinted = text.replace(/#4e5d30/gi, colour).replace(/<svg /, '<svg width="' + w + '" height="' + h + '" ');
        return loadImage('data:image/svg+xml;charset=utf-8,' + encodeURIComponent(tinted))
          .then(function (img) { return { img: img, ratio: w / h }; });
      })
      .catch(function () { return null; });
  }

  /* ---------- The picture ---------- */
  function draw(ctx, symbol, logo) {
    var theme = data.theme;
    var fg = theme.fg;
    var accent = theme.accent;
    var i;

    ctx.fillStyle = theme.bg;
    ctx.fillRect(0, 0, W, H);

    // Decoration, kept to the edges and away from the text.
    ctx.lineWidth = 6;
    ctx.strokeStyle = rgba(fg, 0.2);
    ctx.beginPath(); ctx.arc(930, 560, 250, 0, Math.PI * 2); ctx.stroke();
    ctx.beginPath(); ctx.arc(930, 560, 150, 0, Math.PI * 2); ctx.stroke();
    ctx.fillStyle = accent;
    sparkle(ctx, 140, 640, 44);
    sparkle(ctx, 960, 900, 34);
    sparkle(ctx, 110, 1730, 30);
    ctx.beginPath(); ctx.arc(250, 900, 10, 0, Math.PI * 2); ctx.fill();
    ctx.beginPath(); ctx.arc(1000, 640, 8, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = fg;
    ctx.beginPath(); ctx.arc(900, 1730, 8, 0, Math.PI * 2); ctx.fill();

    // Header: logo and the year (kept below the Stories top bar).
    var headerY = 300;
    if (logo) {
      var logoH = 104;
      ctx.drawImage(logo.img, 80, headerY - logoH / 2, logoH * logo.ratio, logoH);
    } else {
      ctx.fillStyle = fg;
      ctx.font = 'italic 500 76px ' + DISPLAY;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'alphabetic';
      ctx.fillText('Vertical', 80, headerY + 26);
    }
    var label = 'WRAPPED ' + data.year;
    ctx.font = '500 34px ' + MONO;
    ctx.textBaseline = 'alphabetic';
    var labelWidth = 0;
    for (i = 0; i < label.length; i++) { labelWidth += ctx.measureText(label.charAt(i)).width + (i < label.length - 1 ? 4 : 0); }
    var pillW = labelWidth + 64;
    ctx.strokeStyle = fg;
    ctx.lineWidth = 3;
    roundRect(ctx, 1000 - pillW, headerY - 32, pillW, 64, 32);
    ctx.stroke();
    ctx.fillStyle = fg;
    spaced(ctx, label, 1000 - pillW + 32, headerY + 12, 4, 'left');

    // Eyebrow
    ctx.fillStyle = fg;
    ctx.font = '500 32px ' + MONO;
    spaced(ctx, 'MY VERTICAL VIBE', W / 2, 500, 7, 'center');

    // Collectible tile with its symbol
    ctx.save();
    ctx.translate(W / 2, 730);
    ctx.rotate(-4 * Math.PI / 180);
    ctx.fillStyle = fg;
    roundRect(ctx, -170 + 14, -170 + 14, 340, 340, 56); ctx.fill();
    roundRect(ctx, -170, -170, 340, 340, 56);
    ctx.fillStyle = PAPER; ctx.fill();
    ctx.save();
    ctx.clip();
    if (symbol) { ctx.drawImage(symbol, -125, -125, 250, 250); }
    var shine = ctx.createLinearGradient(-170, -170, 170, 170);
    shine.addColorStop(0.38, 'rgba(255,255,255,0)');
    shine.addColorStop(0.48, 'rgba(255,255,255,0.55)');
    shine.addColorStop(0.58, 'rgba(255,255,255,0)');
    ctx.fillStyle = shine;
    ctx.fillRect(-170, -170, 340, 340);
    ctx.restore();
    roundRect(ctx, -170, -170, 340, 340, 56);
    ctx.lineWidth = 6; ctx.strokeStyle = INK; ctx.stroke();
    ctx.restore();

    // Vibe name and tagline
    ctx.fillStyle = fg;
    ctx.textAlign = 'center';
    var nameSize = fit(ctx, data.vibe.name, 880, function (s) { return 'italic 500 ' + s + 'px ' + DISPLAY; }, 128, 72);
    ctx.font = 'italic 500 ' + nameSize + 'px ' + DISPLAY;
    ctx.fillText(data.vibe.name, W / 2, 1012);

    ctx.font = '500 44px ' + BODY;
    var lines = wrapLines(ctx, data.vibe.tagline, 800);
    var y = 1086;
    lines.slice(0, 3).forEach(function (line) { ctx.fillText(line, W / 2, y); y += 58; });

    // Highlights: a grid of up to six counts, anchored above the Stories bottom bar.
    var items = data.highlights || [];
    if (!items.length) {
      ctx.font = '400 38px ' + BODY;
      wrapLines(ctx, data.vibe.basis, 760).slice(0, 3).forEach(function (line, n) {
        ctx.fillText(line, W / 2, 1400 + n * 54);
      });
    } else {
      var cols = 2;
      var tileW = 436;
      var tileH = 120;
      var gap = 16;
      var rows = Math.ceil(items.length / cols);
      var top = 1650 - rows * tileH - (rows - 1) * gap;
      items.forEach(function (item, n) {
        var row = Math.floor(n / cols);
        var col = n % cols;
        var alone = n === items.length - 1 && items.length % 2 === 1;
        var w = alone ? tileW * 2 + gap : tileW;
        var x = alone ? 80 : 80 + col * (tileW + gap);
        var ty = top + row * (tileH + gap);
        ctx.fillStyle = rgba(fg, 0.11);
        roundRect(ctx, x, ty, w, tileH, 26); ctx.fill();
        ctx.fillStyle = fg;
        ctx.textAlign = 'left';
        var size = fit(ctx, item.value, w - 56, function (s) { return 'italic 500 ' + s + 'px ' + DISPLAY; }, 68, 36);
        ctx.font = 'italic 500 ' + size + 'px ' + DISPLAY;
        ctx.fillText(item.value, x + 28, ty + 66);
        ctx.font = '500 22px ' + MONO;
        spaced(ctx, item.label.toUpperCase(), x + 28, ty + 100, 2, 'left');
      });
    }
  }

  function fontsReady() {
    if (!document.fonts || !document.fonts.load) { return Promise.resolve(); }
    var loads = Promise.all([
      document.fonts.load('italic 500 64px "Playfair Display"', 'Aa0'),
      document.fonts.load('500 44px "DM Sans"', 'Aa0'),
      document.fonts.load('500 22px "DM Mono"', 'AA0')
    ]);
    // Offline or blocked fonts fall back to the system serif/sans; never wait long.
    return Promise.race([loads, new Promise(function (resolve) { setTimeout(resolve, 3000); })]).catch(function () {});
  }

  function render() {
    var ctx = canvas.getContext('2d');
    return Promise.all([
      svgImage(data.symbol, 500).catch(function () { return null; }),
      logoImage(data.logo, data.theme.fg),
      fontsReady()
    ]).then(function (parts) {
      draw(ctx, parts[0], parts[1]);
    });
  }

  function toBlob() {
    return new Promise(function (resolve, reject) {
      canvas.toBlob(function (b) { return b ? resolve(b) : reject(new Error('empty')); }, 'image/png');
    });
  }

  /* ---------- Actions ---------- */
  function canShareFile() {
    try {
      return !!(file && navigator.share && navigator.canShare && navigator.canShare({ files: [file] }));
    } catch (e) { return false; }
  }

  function download() {
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = FILE_NAME;
    a.rel = 'noopener';
    a.hidden = true;
    root.appendChild(a); // inside the viewer, which is the only non-inert part of the page
    a.click();
    root.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 60000);
  }

  downloadBtn.addEventListener('click', function () {
    if (!blob) { return; }
    download();
    say('Your Wrapped is saved. Find it in your downloads or photos.');
  });

  if (shareBtn) {
    shareBtn.addEventListener('click', function () {
      if (!blob) { return; }
      // Called straight from the tap: the image is already built, so the browser keeps the user gesture.
      navigator.share({ files: [file], title: 'My Vertical Wrapped ' + data.year, text: data.vibe.name + ' at Vertical' })
        .then(function () { say(''); })
        .catch(function (err) {
          if (err && err.name === 'AbortError') { return; } // closed the share sheet
          download();
          say('Sharing is not available here, so your Wrapped was downloaded instead.');
        });
    });
  }

  downloadBtn.disabled = true;
  if (shareBtn) { shareBtn.disabled = true; }
  say('Getting your Wrapped ready...');

  render()
    .then(toBlob)
    .then(function (b) {
      blob = b;
      try { file = new File([b], FILE_NAME, { type: 'image/png' }); } catch (e) { file = null; }
      downloadBtn.disabled = false;
      if (shareBtn && canShareFile()) { shareBtn.hidden = false; shareBtn.disabled = false; }
      say('');
      root.setAttribute('data-share-ready', '');
    })
    .catch(function () {
      say('Sorry, we could not build your Wrapped image on this device.');
    });
})();
