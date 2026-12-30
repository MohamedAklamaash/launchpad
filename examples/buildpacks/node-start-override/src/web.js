const http = require('http');

const port = process.env.PORT || 8080;
http.createServer((req, res) => res.end('node start override ok')).listen(port, '0.0.0.0');
