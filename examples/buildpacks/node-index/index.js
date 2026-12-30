const http = require('http');

http
  .createServer((_req, res) => res.end('launchpad-node-index'))
  .listen(process.env.PORT || 8080, '0.0.0.0');
