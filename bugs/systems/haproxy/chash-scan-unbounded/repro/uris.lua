-- one request per call, each with its own URI, so that "balance uri" spreads over the whole hash ring
request = function()
  return wrk.format("GET", "/k" .. math.random(1, 100000000))
end
