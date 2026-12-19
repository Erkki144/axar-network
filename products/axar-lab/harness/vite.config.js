// Runs Base44 LAB prototype pages locally without Base44 (no SDK, no network):
// the same JSX file that lives in the Base44 app, resolved via the "@" alias.
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';
export default defineConfig({
  plugins: [react()],
  resolve: { dedupe: ['react', 'react-dom', 'lucide-react'], alias: { '@': fileURLToPath(new URL('../prototypes/till-lab/src', import.meta.url)) } },
});
