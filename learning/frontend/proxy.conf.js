// Development proxy: the UI only talks to Spring Boot. In Docker, set BACKEND_URL=http://backend:8080.
module.exports = {
  '/api': {
    target: process.env.BACKEND_URL || 'http://localhost:8080',
    secure: false,
    changeOrigin: true,
    // The assistant can take up to 75 s; keep the connection open longer than that.
    timeout: 90000,
    proxyTimeout: 90000,
    logLevel: 'warn',
  },
};
