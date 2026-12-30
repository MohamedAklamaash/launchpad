const http = require('http');

http.createServer((req, res) => res.end('WRONG: the package.json start script ran')).listen(process.env.PORT || 8080, '0.0.0.0');
