import fs from 'node:fs';
import {computeTheme,defaultState} from '../static/js/theme/engine.js';
const f = new URL('../static/css/theme/tokens.css', import.meta.url);
const vars=(s,p='    ')=>Object.entries(computeTheme({...defaultState(),scheme:s}).cssVars).map(([k,v])=>`${p}${k}: ${v};`).join('\n');
const print=Object.entries(computeTheme({...defaultState(),scheme:'light'}).cssVars).filter(([k])=>!k.startsWith('--hifa')&&k!=='--theme-color').map(([k,v])=>`    ${k}: ${v} !important;`).join('\n');
fs.writeFileSync(f,`/* Token semantik default Hifa (fallback CSS sebelum JavaScript berjalan).
 *
 * BERKAS HASIL GENERATE: jalankan \`npm run build:tokens\`, jangan disunting
 * manual. Sumbernya static/js/theme/engine.js untuk tema default (palet Studio
 * Mobile + gaya Studio Rack). Saat runtime, controller tema menimpa variabel
 * ini lewat inline style pada <html>.
 */

@layer base {
  :root {
    color-scheme: light;
${vars('light')}
  }

  html.dark {
    color-scheme: dark;
${vars('dark')}
  }
}

/* Cetak selalu terang. !important diperlukan untuk menimpa inline style. */
@media print {
  html:root {
    color-scheme: light;
${print}
  }
}
`);
