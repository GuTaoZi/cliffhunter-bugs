-- every EVERY-th request carries a Range header of RANGES one-byte ranges (0-0,2-2,4-4,...); the rest are plain GETs
dofile(os.getenv("WRK_REPORT"))
local n = tonumber(os.getenv("RANGES") or "700")
local every = tonumber(os.getenv("EVERY") or "10")
local parts = {}
for i = 0, n - 1 do parts[#parts + 1] = string.format("%d-%d", 2 * i, 2 * i) end
local longrange = "bytes=" .. table.concat(parts, ",")
local count = 0
request = function()
  count = count + 1
  if count % every == 0 then return wrk.format("GET", "/file.bin", {["Range"] = longrange}) end
  return wrk.format("GET", "/file.bin")
end
