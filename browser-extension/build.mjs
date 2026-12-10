import { cp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.join(ROOT, 'src');
const DIST = path.join(ROOT, 'dist');

const pkg = JSON.parse(await readFile(path.join(ROOT, 'package.json'), 'utf8'));
const VERSION = pkg.version;

// Публичный ключ фиксирует ID расширения Chromium: иначе у распакованной
// сборки ID зависит от пути, и native messaging host не сможет её пустить.
const EXTENSION_KEY = (await readFile(path.join(ROOT, 'extension-key.b64'), 'utf8')).trim();
const EXTENSION_ID = (() => {
  const nibbles = createHash('sha256').update(Buffer.from(EXTENSION_KEY, 'base64')).digest('hex').slice(0, 32);
  return nibbles.replace(/[0-9a-f]/g, (c) => String.fromCharCode(97 + parseInt(c, 16)));
})();

const SHARED_FILES = ['domains.js', 'pac.js', 'settings.js', 'background.js', 'ui.html', 'ui.css', 'ui.js'];
const ICON_SIZES = [16, 32, 48, 128];

const ICONS = Object.fromEntries(ICON_SIZES.map((n) => [String(n), `icons/icon-${n}.png`]));
const ACTION_ICONS = Object.fromEntries(ICON_SIZES.map((n) => [String(n), `icons/icon-${n}.png`]));

const TITLE = 'Free YouTube 53';
const DESCRIPTION =
  'Направляет YouTube, Telegram, Instagram, Facebook, TikTok и Gemini через локальный SNI-Swap прокси, остальное — напрямую.';

function baseManifest(withKey) {
  return {
    name: `${TITLE} — прокси`,
    version: VERSION,
    description: DESCRIPTION,
    icons: ICONS,
    ...(withKey ? { key: EXTENSION_KEY } : {}),
    action: {
      default_title: TITLE,
      default_popup: 'ui.html',
      default_icon: ACTION_ICONS
    },
    options_ui: { page: 'options.html', open_in_tab: true }
  };
}

const TARGETS = [
  {
    id: 'chrome',
    label: 'Chrome / Chromium / Edge',
    manifest: () => ({
      manifest_version: 3,
      ...baseManifest(true),
      minimum_chrome_version: '102',
      permissions: ['proxy', 'storage', 'nativeMessaging'],
      background: { service_worker: 'sw.js' }
    })
  },
  {
    id: 'yandex',
    label: 'Яндекс Браузер',
    manifest: () => ({
      manifest_version: 3,
      ...baseManifest(true),
      name: `${TITLE} — прокси (Яндекс Браузер)`,
      minimum_chrome_version: '102',
      permissions: ['proxy', 'storage', 'nativeMessaging'],
      background: { service_worker: 'sw.js' }
    })
  },
  {
    id: 'firefox',
    label: 'Firefox',
    manifest: () => ({
      manifest_version: 3,
      ...baseManifest(false),
      permissions: ['proxy', 'storage', 'nativeMessaging'],
      // proxy.onRequest требует host permissions на те URL, которые фильтруем:
      // без <all_urls> свои домены из настроек работать не будут.
      host_permissions: ['<all_urls>'],
      browser_specific_settings: {
        gecko: {
          id: 'free-youtube-53@razdorunet',
          strict_min_version: '140.0',
          // Расширение ничего не собирает и не отправляет: требование AMO.
          data_collection_permissions: { required: ['none'] }
        },
        gecko_android: { strict_min_version: '150.0' }
      },
      background: { scripts: ['platform.js', 'domains.js', 'pac.js', 'settings.js', 'background.js'] }
    })
  }
];

const SW_SOURCE = "importScripts('platform.js', 'domains.js', 'pac.js', 'settings.js', 'background.js');\n";

async function writeTarget(target) {
  const dir = path.join(DIST, target.id);
  await mkdir(path.join(dir, 'icons'), { recursive: true });

  for (const file of SHARED_FILES) {
    await cp(path.join(SRC, file), path.join(dir, file));
  }
  // platform.js пишет сборка: проверять платформу по наличию window.browser
  // нельзя — в новых Chromium он тоже есть.
  await writeFile(
    path.join(dir, 'platform.js'),
    `self.FYT_PLATFORM = '${target.id === 'firefox' ? 'firefox' : 'chromium'}';\n`,
    'utf8'
  );

  for (const size of ICON_SIZES) {
    await cp(path.join(SRC, 'icons', `icon-${size}.png`), path.join(dir, 'icons', `icon-${size}.png`));
  }

  // options.html — та же страница, что и попап, но на всю ширину вкладки.
  const uiHtml = await readFile(path.join(SRC, 'ui.html'), 'utf8');
  await writeFile(
    path.join(dir, 'options.html'),
    uiHtml.replace('<body>', '<body class="standalone">'),
    'utf8'
  );

  if (target.manifest().background.service_worker) {
    await writeFile(path.join(dir, 'sw.js'), SW_SOURCE, 'utf8');
  }

  const manifest = target.manifest();
  await writeFile(path.join(dir, 'manifest.json'), JSON.stringify(manifest, null, 2) + '\n', 'utf8');
  return { dir, manifest };
}

function zipDir(dir, archivePath) {
  // zip есть в macOS и Linux; в Windows сборка идёт через WSL/Git Bash.
  execFileSync('zip', ['-r', '-X', '-q', archivePath, '.'], { cwd: dir });
}

async function main() {
  await rm(DIST, { recursive: true, force: true });
  await mkdir(DIST, { recursive: true });

  const built = [];
  for (const target of TARGETS) {
    const { dir, manifest } = await writeTarget(target);
    const archive = path.join(DIST, `free-youtube-53-${target.id}-${VERSION}.zip`);
    zipDir(dir, archive);
    built.push({ target, dir, manifest, archive });
    console.log(`✔ ${target.id.padEnd(8)} ${path.relative(ROOT, archive)}  (${target.label})`);
  }

  console.log('\nID расширения Chromium (для native messaging):', EXTENSION_ID);
  console.log('Загрузить распакованное расширение:');
  console.log('  chrome://extensions        → Режим разработчика → Загрузить распакованное');
  console.log('  browser://extensions (Яндекс) → Режим разработчика → Загрузить распакованное');
  console.log('  about:debugging#/runtime/this-firefox → Загрузить временное дополнение');
  return built;
}

main().catch((error) => {
  console.error('Сборка не удалась:', error.message);
  process.exit(1);
});
