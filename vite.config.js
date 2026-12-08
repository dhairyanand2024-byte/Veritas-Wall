import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Local development: the frontend runs on :5173 and proxies /api to FastAPI
// on :8000 so both share one origin (cookies stay first-party).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: false,
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./tests/setup.js'],
    css: false,
    include: ['tests/**/*.test.{js,jsx}'],
  },
});
