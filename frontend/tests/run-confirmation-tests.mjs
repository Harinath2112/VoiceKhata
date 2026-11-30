import { build } from 'vite';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';

const tempDir = mkdtempSync(join(tmpdir(), 'vk-fe-test-'));

try {
  await build({
    logLevel: 'silent',
    build: {
      outDir: tempDir,
      emptyOutDir: true,
      minify: false,
      sourcemap: 'inline',
      lib: {
        entry: 'tests/confirmation.test.ts',
        formats: ['es'],
        fileName: () => 'confirmation.test.mjs',
      },
      rollupOptions: {
        external: [/^node:/],
      },
    },
  });

  const testFile = join(tempDir, 'confirmation.test.mjs');
  const res = spawnSync(process.execPath, ['--test', testFile], {
    stdio: 'inherit',
  });
  process.exitCode = res.status ?? 1;
} finally {
  rmSync(tempDir, { recursive: true, force: true });
}
