// Copyright (c) Cratis. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// The backend listens on :8000. Everything Arc owns is proxied to it, WebSockets included, so the browser sees one
// origin. `npm run build` writes web/dist, which the backend then serves itself on :8000.
const backend = process.env.ARC_BACKEND ?? 'http://127.0.0.1:8000';

// The app shell is in web/. Each slice's React code is beside its Python and its generated proxies, in features/.
export default defineConfig({
    root: 'web',
    plugins: [react()],
    oxc: { decorator: { legacy: true } },
    resolve: { dedupe: ['react', 'react-dom', '@cratis/arc', '@cratis/arc.react', '@cratis/fundamentals', '@cratis/components'] },
    server: {
        port: Number(process.env.ARC_FRONTEND_PORT ?? 5173),
        strictPort: true,
        fs: { allow: ['..'] },
        proxy: {
            '/api': { target: backend, changeOrigin: true, ws: true },
            '/.cratis': { target: backend, changeOrigin: true, ws: true }
        }
    },
    build: {
        outDir: 'dist',
        emptyOutDir: true,
        chunkSizeWarningLimit: 2000
    }
});
