-- Keep credentials and real hostnames out of the repository.
local ok,config=pcall(require,"localshelf_hosts")
if not ok then config={calibre="books.example.org",discover="discover.example.org"} end
local function host(value)
    assert(type(value)=="string" and value:match("^[%w.-]+$") and not value:find("..",1,true),
        "Use DNS hostnames without scheme, port or path")
    return value
end
return {calibre=host(config.calibre),discover=host(config.discover)}
