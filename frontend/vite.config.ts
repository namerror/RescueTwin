import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
  const target = loadEnv(mode, '.', 'RESCUETWIN_').RESCUETWIN_VIEW_URL || 'http://127.0.0.1:8000';
  return {
    publicDir: false,
    server: {
      host: '127.0.0.1',
      port: 5173,
      proxy: { '/api': { target, changeOrigin: true, headers: { Origin: target } } },
    },
  };
});
