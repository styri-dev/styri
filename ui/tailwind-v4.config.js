/** Styri v4 — Tailwind theme mapped to tokens-v4 CSS variables.
 *  Load styles-v4.css globally; set data-theme="dark" on <html> for dark (follow the OS by default). */
const v = (name) => `var(--${name})`;
module.exports = {
  darkMode: ['selector', '[data-theme="dark"]'],
  theme: {
    colors: {
      transparent: 'transparent', current: 'currentColor', white: '#fff',
      bg: v('bg'), surface: v('surface'), 'surface-2': v('surface-2'), plate: v('plate'), grid: v('grid'),
      ink: v('ink'), 'text-2': v('text-2'), 'text-3': v('text-3'), 'on-ink': v('on-ink'),
      line: { DEFAULT: v('line'), strong: v('line-strong'), soft: v('line-soft') },
      accent: v('accent'), focus: v('focus'),
      fault: { DEFAULT: v('fault'), ink: v('fault-ink'), bg: v('fault-bg'), on: v('on-fault') },
      warn: { DEFAULT: v('warn'), ink: v('warn-ink'), bg: v('warn-bg'), solid: v('warn-solid'), on: v('on-warn') },
      ok: { DEFAULT: v('ok'), ink: v('ok-ink'), bg: v('ok-bg') },
      stale: v('stale'),
      opstop: { DEFAULT: v('opstop'), press: v('opstop-press'), ink: v('opstop-ink') },
      quiet: v('quiet'), ring: v('ring'),
      inv: { bg: v('inv-bg'), fg: v('inv-fg'), muted: v('inv-muted'), line: v('inv-line') },
      map: { floor: v('map-floor'), aisle: v('map-aisle'), 'aisle-mark': v('map-aisle-mark'), rack: v('map-rack'), 'rack-line': v('map-rack-line'), zone: v('map-zone'), wall: v('map-wall') },
    },
    fontFamily: { sans: v('font-sans'), mono: v('font-mono') },
    fontSize: {
      display: [v('fs-display'), { lineHeight: v('lh-display'), letterSpacing: v('tr-display') }],
      h1: [v('fs-h1'), { lineHeight: v('lh-h1'), letterSpacing: v('tr-h1') }],
      h2: [v('fs-h2'), { lineHeight: v('lh-h2'), letterSpacing: v('tr-h2') }],
      h3: [v('fs-h3'), { lineHeight: v('lh-h3'), letterSpacing: v('tr-h3') }],
      lead: v('fs-lead'), body: v('fs-body'), sm: v('fs-sm'), xs: v('fs-xs'),
      label: [v('fs-label'), { letterSpacing: v('tr-label') }],
      'value-xl': v('fs-value-xl'), 'value-lg': v('fs-value-lg'), value: v('fs-value'), code: v('fs-code'),
    },
    borderRadius: { none: v('r-0'), sm: v('r-1'), DEFAULT: v('r-2') },
    boxShadow: { lift: v('shadow-lift'), none: 'none' },
    extend: {
      spacing: { 18: '72px', 40: '160px' },
      maxWidth: { content: v('content-max') },
      minHeight: { touch: v('touch-min') }, minWidth: { touch: v('touch-min') },
      transitionTimingFunction: { styri: v('ease') },
      transitionDuration: { fast: '120ms', DEFAULT: '200ms' },
    },
  },
  plugins: [
    // Display style: Archivo 500 at 112% width. Use class "font-display".
    ({ addUtilities }) => addUtilities({
      '.font-display': { fontWeight: 'var(--display-weight)', fontStretch: 'var(--display-stretch)' },
      '.label': { fontFamily: 'var(--font-mono)', fontSize: 'var(--fs-label)', letterSpacing: 'var(--tr-label)', textTransform: 'uppercase', color: 'var(--text-3)' },
    }),
  ],
};
