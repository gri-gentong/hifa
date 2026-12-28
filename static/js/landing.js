const landing = document.querySelector('.hifa-landing');

if (landing) {
  const header = landing.querySelector('[data-landing-header]');
  const menuToggle = landing.querySelector('[data-menu-toggle]');
  const nav = landing.querySelector('[data-landing-nav]');
  const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

  landing.classList.add('landing-motion');

  const setHeaderState = () => {
    header?.classList.toggle('is-scrolled', window.scrollY > 12);
  };
  setHeaderState();
  window.addEventListener('scroll', setHeaderState, { passive: true });

  menuToggle?.addEventListener('click', () => {
    const isOpen = menuToggle.getAttribute('aria-expanded') === 'true';
    menuToggle.setAttribute('aria-expanded', String(!isOpen));
    menuToggle.setAttribute('aria-label', isOpen ? 'Buka menu' : 'Tutup menu');
    nav?.classList.toggle('is-open', !isOpen);
  });

  nav?.querySelectorAll('a').forEach((link) => {
    link.addEventListener('click', () => {
      menuToggle?.setAttribute('aria-expanded', 'false');
      menuToggle?.setAttribute('aria-label', 'Buka menu');
      nav.classList.remove('is-open');
    });
  });

  const revealItems = landing.querySelectorAll('[data-reveal]');
  if ('IntersectionObserver' in window && !prefersReducedMotion.matches) {
    const revealObserver = new IntersectionObserver((entries, observer) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-visible');
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12 });
    revealItems.forEach((item) => revealObserver.observe(item));
  } else {
    revealItems.forEach((item) => item.classList.add('is-visible'));
  }

  const chartSeries = {
    7: {
      harvest: [124, 117, 126, 103, 109, 91, 96, 77, 84, 70, 78, 60, 67, 48, 57, 40, 45, 27, 35, 17],
      sales: [132, 128, 121, 127, 111, 119, 106, 112, 94, 103, 91, 98, 81, 90, 75, 82, 64, 73, 55, 63],
      labels: ['24 Jun', '25 Jun', '26 Jun', '27 Jun', '28 Jun'],
      description: 'Grafik panen dan penjualan meningkat selama 7 hari',
    },
    30: {
      harvest: [117, 108, 97, 102, 97, 113, 89, 94, 74, 81, 76, 101, 72, 63, 76, 88, 58, 68, 53, 59, 34, 48, 39, 50, 66, 31, 29, 43, 19, 16],
      sales: [129, 124, 123, 121, 118, 122, 113, 117, 107, 109, 101, 106, 94, 99, 91, 96, 80, 84, 76, 83, 63, 77, 67, 69, 61, 52, 63, 44, 37, 36],
      labels: ['01 Jun', '08 Jun', '15 Jun', '22 Jun', '30 Jun'],
      description: 'Grafik panen dan penjualan meningkat selama 30 hari',
    },
    90: {
      harvest: [128, 121, 124, 113, 116, 110, 116, 105, 110, 98, 105, 91, 97, 88, 92, 82, 90, 76, 83, 71, 78, 62, 70, 54, 63, 46, 56, 37, 47, 24],
      sales: [135, 130, 133, 126, 129, 122, 126, 117, 121, 111, 117, 105, 109, 100, 105, 94, 100, 89, 93, 82, 89, 76, 81, 70, 76, 63, 69, 57, 62, 47],
      labels: ['01 Apr', '15 Apr', '01 Mei', '15 Mei', '30 Jun'],
      description: 'Grafik panen dan penjualan meningkat selama 90 hari',
    },
  };

  const makeLinePath = (values) => values.map((value, index) => {
    const x = (index / (values.length - 1)) * 540;
    return `${index === 0 ? 'M' : 'L'}${x.toFixed(1)} ${value}`;
  }).join(' ');

  const rangeButtons = landing.querySelectorAll('[data-chart-range]');
  const harvestLine = landing.querySelector('[data-chart-line="harvest"]');
  const salesLine = landing.querySelector('[data-chart-line="sales"]');
  const chartArea = landing.querySelector('[data-chart-area]');
  const chartSvg = landing.querySelector('.landing-chart');
  const chartLabels = landing.querySelectorAll('.landing-chart-x span');

  rangeButtons.forEach((button) => {
    button.addEventListener('click', () => {
      const series = chartSeries[button.dataset.chartRange];
      if (!series) return;
      rangeButtons.forEach((item) => item.setAttribute('aria-pressed', String(item === button)));
      const harvestPath = makeLinePath(series.harvest);
      harvestLine?.setAttribute('d', harvestPath);
      salesLine?.setAttribute('d', makeLinePath(series.sales));
      chartArea?.setAttribute('d', `${harvestPath} L540 136 L0 136 Z`);
      chartSvg?.setAttribute('aria-label', series.description);
      chartLabels.forEach((label, index) => { label.textContent = series.labels[index]; });
    });
  });

  if (!prefersReducedMotion.matches && window.matchMedia('(pointer: fine)').matches) {
    const scene = landing.querySelector('[data-parallax-scene]');
    const layers = scene?.querySelectorAll('[data-parallax]');
    let frame = 0;

    scene?.addEventListener('pointermove', (event) => {
      if (frame) cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const bounds = scene.getBoundingClientRect();
        const x = (event.clientX - bounds.left) / bounds.width - 0.5;
        const y = (event.clientY - bounds.top) / bounds.height - 0.5;
        layers?.forEach((layer) => {
          const depth = Number(layer.dataset.parallax || 0);
          layer.style.translate = `${(x * depth * 54).toFixed(1)}px ${(y * depth * 42).toFixed(1)}px`;
        });
      });
    });

    scene?.addEventListener('pointerleave', () => {
      layers?.forEach((layer) => { layer.style.translate = ''; });
    });
  }
}