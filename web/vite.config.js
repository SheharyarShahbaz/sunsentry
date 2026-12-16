import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// `npm run build` -> dist/ for the FastAPI server.
// `npm run build:static` -> dist-static/, a server-less demo (relative paths, bundled JSON results).
export default defineConfig(({ mode }) => ({
  plugins: [react()],
  base: mode === 'static' ? './' : '/',
  build: { outDir: mode === 'static' ? 'dist-static' : 'dist' },
  server: {
    port: 5173,
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
}));
