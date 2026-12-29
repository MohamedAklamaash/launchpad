const http = require("http");

const port = Number(process.env.PORT || 8080);

http
  .createServer((req, res) => {
    res.writeHead(200, { "Content-Type": "text/plain" });
    res.end(`hello from node on ${port}\n`);
  })
  .listen(port, "0.0.0.0", () => console.log(`listening on ${port}`));
