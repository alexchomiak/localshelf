-- Calibre OPDS 1. Only accept the configured HTTPS origin, even for pagination.
local C=require("shelfcore")
local S=require("shelfsync")
local lfs=require("libs/libkoreader-lfs")
local M={}
local origin="https://"..require("shelfconfig").calibre
local limit=268435456
local function path(url)
    if type(url)~="string" then return end
    if url:sub(1,#origin)==origin then url=url:sub(#origin+1) end
    if not url:match("^/[%a]") or url:find("[%c%s\\#]") or url:find("..",1,true) then return end
    if url=="/opds" or url:match("^/opds/") or url:match("^/get/") then return url end
end
M.path=path
local function read(file)
    local f=assert(io.open(file,"rb"))
    local data=f:read("*a")
    f:close()
    return data
end
local function q(s) return "'"..s:gsub("'","'\\''").."'" end
function M.request(dir,token,href,out,maxbytes)
    local url=origin..assert(path(href))
    local status=dir.."/status"
    -- Pass Basic header via a private stdin pipe, never argv, disk or logs.
    local cmd="umask 077; /usr/bin/curl -q -gs --proto '=https' --cacert /mnt/us/koreader/data/ca-bundle.crt"
        .." --connect-timeout 10 --max-time 100 --max-filesize "..maxbytes
        .." --config - -o "..q(out).." -w '%{http_code}' -- "..q(url).." >"..q(status).." && echo ok >>"..q(status)
    local p=assert(io.popen(cmd,"w"))
    if token then
        assert(token:match("^[A-Za-z0-9+/=]+$"))
        p:write('header = "Authorization: Basic '..token..'"\n')
    end
    p:close()
    local result=read(status)
    if result:match("^40[13]") then error("login",0) end
    if result:match("^3") then error("redirect",0) end
    if not result:match("^200ok") then error("network",0) end
    if (lfs.attributes(out,"size") or math.huge)>maxbytes then error("size",0) end
end
local function parse(input)
    local parser=dofile("plugins/opds.koplugin/opdsparser.lua")
    return assert(parser:parse(input).feed)
end
function M.feed(dir,token,href)
    local file=dir.."/feed"
    M.request(dir,token,href,file,4194304)
    local xml=read(file)
    os.remove(file)
    if not xml:find("</feed%s*>") then error("feed",0) end
    return parse(xml)
end
-- Calibre otherwise returns a 60 x 80 thumbnail. Preserve its library and cache keys.
function M.thumbnail(url,width,height)
    local base,query=url:match("^([^?]+)%??(.*)$")
    local args={}
    for pair in query:gmatch("[^&]+") do
        if not pair:match("^sz=") and not pair:match("^fill=") then args[#args+1]=pair end
    end
    args[#args+1]="sz="..width.."x"..height
    return base.."?"..table.concat(args,"&")
end
local function record(entry)
    local uuid=tostring(entry.id):match("^urn:uuid:([%x%-]+)$")
    if not uuid or #uuid~=36 or type(entry.title)~="string" then error("feed",0) end
    local authors,links={},{}
    local names=entry.author or {}
    if names.name then names={names} end
    for _,a in ipairs(names) do
        if type(a.name)=="string" then authors[#authors+1]=a.name end
    end
    local thumb
    for _,l in ipairs(entry.link or {}) do
        local u=path(l.href)
        local f=u and u:match("^/get/([%w_]+)/")
        if f and tostring(l.rel):find("/acquisition",1,true) then links[f:lower()]=u end
        if f=="thumb" then thumb=u end
    end
    local b={uuid=uuid:lower(),title=entry.title,author=table.concat(authors,", "),remote=true,
        format="other",thumb=thumb,stamp=entry.updated}
    for _,f in ipairs(C.formats) do
        if links[f] then b.format,b.url=f,links[f] break end
    end
    return b
end
function M.scan(fetch)
    local root=fetch("/opds")
    local url,alt
    for _,entry in ipairs(root.entry or {}) do
        for _,l in ipairs(entry.link or {}) do
            local u=path(l.href)
            local key=u and u:lower():match("^/opds/navcatalog/(%x+)")
            if key=="4f6e6577657374" then url=u end -- Onewest
            if key=="4f7469746c65" then alt=u end -- Otitle
        end
    end
    url=url or alt
    if not url then error("feed",0) end
    local seen,ids,books={},{},{}
    while url do
        if seen[url] or not url:match("^/opds/") then error("feed",0) end
        seen[url]=true
        local page=fetch(url)
        for _,e in ipairs(page.entry or {}) do
            local b=record(e)
            if not ids[b.uuid] then
                ids[b.uuid]=true
                b.time= -#books-1
                books[#books+1]=b
            end
        end
        url=nil
        for _,l in ipairs(page.link or {}) do
            if l.rel=="next" then
                url=path(l.href)
                if not url then error("redirect",0) end
            end
        end
    end
    return books
end
function M.merge(localbooks,remote)
    local byid,names,books={},{},{}
    local function key(b) return C.key(b.author,b.title) end
    for _,b in ipairs(localbooks) do
        books[#books+1]=b
        if b.uuid then byid[b.uuid]=true else names[key(b)]=true end
    end
    for _,b in ipairs(remote or {}) do
        if not byid[b.uuid] and not names[key(b)] then books[#books+1]=b end
    end
    return books
end
function M.acquire(b,fetch)
    assert(b.uuid:match("^[%x%-]+$") and #b.uuid==36 and b.url and b.format:match("^%w+$"))
    if not lfs.attributes(S.root) then assert(lfs.mkdir(S.root)) end
    if S.free()<=2147483648+limit then error("space",0) end
    local dst=S.root.."/"..b.uuid.."."..b.format
    if lfs.attributes(dst) or lfs.attributes(dst..".json") then error("exists",0) end
    local part=dst..".part"
    local ok,err=pcall(function()
        fetch(b.url,part,limit)
        local valid,reason=S.valid(part,b.format)
        if not valid then error(reason or "invalid",0) end
        assert(not lfs.attributes(dst))
        S.save(dst..".json",{title=b.title,author=b.author,format=b.format,uuid=b.uuid,stamp=b.stamp})
        if not os.rename(part,dst) then os.remove(dst..".json") error("space",0) end
    end)
    if not ok then os.remove(part) error(err,0) end
    os.remove(S.root.."/"..b.uuid..".offloaded")
    return dst
end
return M
