(() => {
  const width = 320;
  const height = 180;
  const sweepMs = 1400;
  const sample = document.createElement('canvas');
  sample.width = width;
  sample.height = height;
  const art = sample.getContext('2d');
  if (!art) return;

  // Straight edges and a bright center reveal the picture displacement.
  const bars = ['#d9ddd9', '#dcc558', '#63c4bb', '#64b178', '#c56eac', '#d96366', '#597ac1', '#243449'];
  bars.forEach((color, index) => {
    art.fillStyle = color;
    art.fillRect(index * 40, 0, 40, height);
  });
  art.fillStyle = '#141e31';
  art.fillRect(0, 144, width, 36);
  art.strokeStyle = '#ffffff70';
  art.lineWidth = 1;
  for (let x = 20; x < width; x += 20) {
    art.strokeRect(x + .5, 0, 0, height);
  }
  for (let y = 18; y < height; y += 18) {
    art.strokeRect(0, y + .5, width, 0);
  }
  art.strokeStyle = '#172234';
  art.lineWidth = 3;
  art.beginPath();
  art.arc(width / 2, height / 2, 55, 0, 2 * Math.PI);
  art.stroke();

  function shiftRows(context, y, rows, shift) {
    const top = Math.max(0, y);
    const visible = Math.min(height, y + rows) - top;
    if (visible <= 0 || !shift) return;
    const span = width - Math.abs(shift);
    context.drawImage(sample, Math.max(-shift, 0), top, span, visible,
      Math.max(shift, 0), top, span, visible);
  }

  function drawEffect(context, effect, elapsed, strength, twitches) {
    context.drawImage(sample, 0, 0);
    if (elapsed < 0) return;
    if (effect === 'crt_rolling_line' || effect === 'crt_distortion') {
      const progress = elapsed / sweepMs;
      if (progress >= 1) return;
      const distorted = effect === 'crt_distortion';
      const band = distorted ? 20 : 2;
      const eased = progress ** 2 * (3 - 2 * progress);
      const top = Math.round(height - eased * (height + band));
      if (distorted) {
        for (let row = 0; row < band; row++) {
          const shift = Math.round(width * .04 * strength * Math.sin(2 * Math.PI * row / (band - 1)));
          shiftRows(context, top + row, 1, shift);
        }
      } else {
        context.fillStyle = `rgba(0, 0, 0, ${.65 * strength})`;
        context.fillRect(0, top, width, band);
        context.fillStyle = `rgba(255, 255, 255, ${strength})`;
        context.fillRect(0, top, width, 1);
      }
    } else if (effect === 'crt_scanlines') {
      if (elapsed >= sweepMs) return;
      // Enlarge the spacing for a thumbnail: finer lines blend together
      // when the browser scales the canvas down on a phone.
      context.fillStyle = `rgba(0, 0, 0, ${.55 * strength})`;
      for (let y = 0; y < height; y += 6) context.fillRect(0, y, width, 2);
    } else if (elapsed < 1000) {
      // Repeat short pulses once so they're easier to recognize at this size.
      const phase = elapsed % 500;
      if (effect === 'crt_sync_twitch' && phase < 160) {
        const { top, direction } = twitches[Math.floor(elapsed / 500)];
        const shift = Math.round(width * .04 * strength * direction * (phase < 80 ? 1 : -.28));
        shiftRows(context, top, 10, shift);
      } else if (effect === 'crt_signal_dropout' && phase < 120) {
        context.fillStyle = `rgba(0, 0, 0, ${.94 * strength})`;
        for (const [x, y, length] of [[21, 78, 64], [146, 81, 33], [236, 84, 47], [97, 87, 71]]) {
          context.fillRect(x, y, length, 2);
        }
      }
    }
  }

  for (const editor of document.querySelectorAll('[data-crt-timers]')) {
    const toggle = editor.querySelector('[data-crt-preview-toggle]');
    const panel = editor.querySelector('[data-crt-preview]');
    const context = panel.querySelector('canvas').getContext('2d');
    if (!context) continue;
    const select = panel.querySelector('select');
    const intensity = editor.querySelector('input[name$="_crt_intensity"]');
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let frame;

    function replay() {
      cancelAnimationFrame(frame);
      const effect = select.value;
      const strength = Math.min(100, Math.max(1, intensity.valueAsNumber || 65)) / 100;
      const twitches = [];
      if (effect === 'crt_sync_twitch') {
        const first = .17 + Math.random() * .66;
        const second = (first < .5 ? .58 : .17) + Math.random() * .25;
        for (const position of [first, second]) {
          twitches.push({ top: Math.round(position * (height - 10)), direction: Math.random() < .5 ? -1 : 1 });
        }
      }
      if (reducedMotion.matches) {
        drawEffect(context, effect, effect === 'crt_sync_twitch' || effect === 'crt_signal_dropout' ? 45 : 700,
          strength, twitches);
        return;
      }
      const start = performance.now() + 200;
      function animate(now) {
        const elapsed = now - start;
        drawEffect(context, effect, elapsed, strength, twitches);
        if (elapsed < sweepMs) frame = requestAnimationFrame(animate);
      }
      frame = requestAnimationFrame(animate);
    }

    toggle.hidden = false;
    toggle.addEventListener('click', () => {
      const opening = panel.hidden;
      panel.hidden = !opening;
      toggle.setAttribute('aria-expanded', String(opening));
      toggle.textContent = opening ? 'Hide preview' : 'Preview effects';
      if (opening) replay();
      else cancelAnimationFrame(frame);
    });
    select.addEventListener('change', replay);
    panel.querySelector('[data-crt-preview-replay]').addEventListener('click', replay);
    intensity.addEventListener('change', () => {
      if (!panel.hidden) replay();
    });
  }
})();
