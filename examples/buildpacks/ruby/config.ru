run lambda { |_env|
  [200, { "content-type" => "text/plain" }, ["hello from ruby on #{ENV.fetch('PORT', '8080')}\n"]]
}
