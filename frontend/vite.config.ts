import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'path';

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  const key = (loadEnv(mode, process.cwd(), 'VITE_').VITE_LOGO_DEV_PUBLISHABLE_KEY ?? '').trim();
  if (key && !/^pk_[A-Za-z0-9_-]+$/.test(key)) throw new Error('Logo.dev requires a publishable CDN key; never use a secret key.');
  return {
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  };
});

