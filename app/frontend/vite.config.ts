const backendPort = process.env.SYNCore_E2E_BACKEND_PORT ?? '8000';
const frontendPort = Number(process.env.SYNCore_E2E_FRONTEND_PORT ?? 5173);

import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: frontendPort,
    proxy: {'/api': 'http://127.0.0.1:' + backendPort},
  },
  preview: {host: '127.0.0.1', port: 4173},
});