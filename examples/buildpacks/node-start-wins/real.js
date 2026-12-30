const http = require('http');

http.createServer((req, res) => res.end('start command wins')).listen(process.env.PORT || 8080, '0.0.0.0');
