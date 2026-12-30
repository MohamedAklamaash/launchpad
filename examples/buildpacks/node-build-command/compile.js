const fs = require('fs');

fs.mkdirSync('dist', { recursive: true });
fs.writeFileSync('dist/index.js', `
const http = require('http');
http.createServer((req, res) => res.end('built by the build command')).listen(process.env.PORT || 8080, '0.0.0.0');
`);
