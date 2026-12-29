import { defineConfig } from 'tsup';

export default defineConfig({
    entry: ['src/bin.ts'],
    format: ['esm'],
    target: 'node20',
    platform: 'node',
    clean: true,
    minify: false,
    sourcemap: false,
    noExternal: ['launchpad-api-client'],
});
