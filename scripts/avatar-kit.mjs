// Çizim avatarının taşınabilir kopyasını (avatar_kit/) web projesindeki kaynaklardan yeniler: npm run avatar-kit
// Kaynak her zaman web/ altındadır; avatar_kit/ içinde elle yalnızca README.md ve src/index.ts düzenlenir.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const KIT = path.join(root, 'avatar_kit');
const SOURCES = ['audio.ts', 'eyes.ts', 'head.ts', 'mode.ts', 'poses.ts', 'renderer.ts', 'spectral.ts', 'stage.ts'];
const SKIPPED = new Set(['reference.png']);                   // çalışma anında kullanılmayan karşılaştırma görseli

/** Kopyalanacak dosyalar: [kaynak, hedef] tam yolları. */
export function plan() {
  const files = SOURCES.map(name => [path.join(root, 'web/src/avatar', name), path.join(KIT, 'src', name)]);
  for (const rig of ['mouth-rig', 'eye-rig']) {
    for (const name of fs.readdirSync(path.join(root, 'web/public', rig)).sort()) {
      if (!SKIPPED.has(name)) files.push([path.join(root, 'web/public', rig, name), path.join(KIT, 'assets', rig, name)]);
    }
  }
  return files;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  fs.rmSync(path.join(KIT, 'assets'), { recursive: true, force: true });
  for (const [from, to] of plan()) { fs.mkdirSync(path.dirname(to), { recursive: true }); fs.copyFileSync(from, to); }
  console.log(`avatar_kit yenilendi: ${plan().length} dosya`);
}
