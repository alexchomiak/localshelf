local C=require("shelfcore")
local lfs=require("libs/libkoreader-lfs")
local json=require("rapidjson")
local M={root="/mnt/us/CalibreShelf",existing="/mnt/us/calibre"}
local origin="https://"..require("shelfconfig").calibre
local function quote(s) return "'"..s:gsub("'","'\\''").."'" end
local function read(p)
    local f=io.open(p,"rb")
    if not f then return end
    local s=f:read("*a")
    f:close()
    return s
end
local function save(p,t)
    local f=assert(io.open(p..".tmp","wb"))
    assert(f:write(json.encode(t)))
    assert(f:close())
    assert(os.rename(p..".tmp",p))
end
local function load(p)
    local s=read(p)
    if s then return json.decode(s) end
end
function M.books()
    local out={}
    for _,dir in ipairs({M.existing,M.root}) do
        if lfs.attributes(dir,"mode")=="directory" then
            for name in lfs.dir(dir) do
                local b=C.parse(name)
                if b then
                    local p=dir.."/"..name
                    if lfs.attributes(p,"mode")=="file" then
                        if dir==M.root then
                            local ok,m=pcall(load,p..".json")
                            if ok and type(m)=="table" then b=m end
                        end
                        b.path=p
                        b.time=lfs.attributes(p,"modification") or 0
                        out[#out+1]=b
                    end
                end
            end
        end
    end
    return out
end
local function http(path,target,limit,auth)
    assert(path:sub(1,1)=="/")
    local cmd="/usr/bin/curl -q -s --proto '=https' --cacert /mnt/us/koreader/data/ca-bundle.crt --connect-timeout 10 --max-time 120 --max-filesize "..limit
    if auth then cmd=cmd.." --netrc-file /mnt/us/koreader/settings/localshelf.netrc" end
    local pipe=assert(io.popen(cmd.." -o "..quote(target or "/dev/null").." -w '%{http_code}' -- "..quote(origin..path).." && echo ok"))
    local r=pipe:read("*a")
    pipe:close()
    if r:match("^401") or r:match("^403") then error("Login required. Sync stopped.",0) end
    if not r:match("^200ok") then error("HTTPS request failed. Check Wi-Fi, TLS and server.",0) end
end
function M.probe() http("/ajax/library-info",nil,65536,false) end
local function free()
    local p=assert(io.popen("df -k /mnt/us"))
    p:read("*l")
    local n=tonumber((p:read("*l") or ""):match("^%S+%s+%d+%s+%d+%s+(%d+)"))
    p:close()
    return assert(n)*1024
end
local function mimeOK(value)
    return value and #value<=128 and value:match("^%s*application/epub%+zip%s*$")~=nil
end

-- KOReader bundles libarchive. Read each entry to EOF for CRC validation,
-- without extracting paths to disk or loading entire chapters into RAM.
local function checkZip(path,epub)
    local ffi=require("ffi")
    require("ffi/libarchive_h")
    ffi.cdef[[int archive_read_support_format_zip_seekable(struct archive *);]]
    local lib=ffi.loadlib("archive","13")
    local archive=ffi.gc(lib.archive_read_new(),lib.archive_free)
    local entry=ffi.gc(lib.archive_entry_new(),lib.archive_entry_free)
    if archive==nil or entry==nil then error("validator",0) end
    local function scan()
        if lib.archive_read_support_format_zip_seekable(archive)~=0 then error("validator",0) end
        if lib.archive_read_open_filename(archive,path,65536)~=0 then return false,"archive" end
        local buf=ffi.new("char[65536]")
        local total,count,mime,container=0,0,false,false
        while true do
            local status=lib.archive_read_next_header2(archive,entry)
            if status==lib.ARCHIVE_EOF then break end
            if status~=lib.ARCHIVE_OK then return false,"archive" end
            count=count+1
            if count>65536 then return false,"size" end
            local name=lib.archive_entry_pathname(entry)
            if name==nil then return false,"archive" end
            name=ffi.string(name)
            local value,bytes="",0
            while true do
                local n=tonumber(lib.archive_read_data(archive,buf,65536))
                if n<0 then return false,"archive" end
                if n==0 then break end
                total,bytes=total+n,bytes+n
                if total>805306368 then return false,"size" end
                if epub and name=="mimetype" then
                    if bytes>128 then return false,"epub" end
                    value=value..ffi.string(buf,n)
                end
            end
            if bytes~=tonumber(lib.archive_entry_size(entry)) then return false,"archive" end
            if name=="mimetype" then mime=mimeOK(value) end
            if name=="META-INF/container.xml" then container=bytes>0 end
        end
        if count==0 then return false,"archive" end
        if epub and not (mime and container) then return false,"epub" end
        return true
    end
    local ok,reason=scan()
    lib.archive_entry_free(ffi.gc(entry,nil))
    lib.archive_free(ffi.gc(archive,nil))
    return ok,reason
end

local function valid(path,fmt)
    local f=assert(io.open(path,"rb"))
    local h=f:read(100) or ""
    f:close()
    if fmt=="epub" or fmt=="cbz" then
        if h:sub(1,4)~="PK\003\004" then return false,"notzip" end
        local ran,ok,reason=pcall(checkZip,path,fmt=="epub")
        if not ran then return false,"validator" end
        return ok,reason
    elseif fmt=="pdf" then return h:sub(1,5)=="%PDF-"
    elseif fmt=="azw3" or fmt=="mobi" then return h:sub(61,68)=="BOOKMOBI"
    elseif fmt=="fb2" then return h:find("<%?xml") or h:find("<FictionBook")
    else return #h>0 and not h:lower():find("<html") end
end
function M.batch(fetch,space,check)
    fetch,space,check=fetch or http,space or free,check or valid
    local d=M.root.."/"
    assert(space()>2147483648,"Storage reserve reached")
    if not lfs.attributes(M.root) then assert(lfs.mkdir(M.root)) end
    local function api(path)
        fetch(path,d..".page",4194304,true)
        local obj=load(d..".page")
        os.remove(d..".page")
        return assert(obj)
    end
    local lib=api("/ajax/library-info").default_library
    assert(type(lib)=="string" and lib:match("^[%w_%-]+$"))
    local state=load(d..".state") or {lib=lib,offset=0,added=0,review=0}
    assert(lib==state.lib,"Library changed")
    local page=api("/ajax/search/"..lib.."?sort=id&sort_order=asc&num=12&offset="..state.offset)
    local ids=page.book_ids
    assert(type(ids)=="table" and type(page.total_num)=="number")
    local known,existing={},{}
    for _,b in ipairs(M.books()) do
        if b.uuid then known[b.uuid]=b else existing[C.key(b.author,b.title)]=true end
    end
    if #ids>0 then
        for _,id in ipairs(ids) do assert(tostring(id):match("^%d+$")) end
        local books=api("/ajax/books/"..lib.."?category_urls=false&ids="..table.concat(ids,","))
        for _,id in ipairs(ids) do
            local b=assert(books[tostring(id)])
            local uuid=b.uuid
            assert(type(uuid)=="string" and #uuid==36 and uuid:match("^[%x%-]+$"))
            local fmt,url=C.choose(b)
            local author=table.concat(b.authors,", ")
            local prior=known[uuid]
            local meta=fmt and b.format_metadata[fmt]
            local stamp=meta and tostring(meta.mtime).."/"..tostring(meta.size)
            if prior then
                if prior.stamp~=stamp or prior.title~=b.title or prior.author~=author then state.review=state.review+1 end
            elseif lfs.attributes(d..uuid..".offloaded") then
                -- Keep intentionally offloaded books remote until a manual download.
            elseif not fmt or existing[C.key(author,b.title)] or not meta or not tonumber(meta.size) or tonumber(meta.size)>268435456 then
                state.review=state.review+1
            else
                local dst=d..uuid.."."..fmt
                assert(not lfs.attributes(dst) and space()>2415919104,"Conflict or low storage")
                local part=d..".book.part"
                fetch(url,part,268435456,true)
                assert(check(part,fmt),"Invalid book")
                local record={title=b.title,author=author,uuid=uuid,format=fmt,stamp=stamp}
                save(dst..".json",record)
                assert(not lfs.attributes(dst) and os.rename(part,dst))
                known[uuid]=record
                state.added=state.added+1
            end
        end
    end
    state.offset=state.offset+#ids
    local done=state.offset>=page.total_num
    assert(done or #ids>0)
    local msg=string.format("%d/%d scanned, %d added, %d to review",state.offset,page.total_num,state.added,state.review)
    if done then state.offset,state.added,state.review=0,0,0 end
    save(d..".state",state)
    return msg,done
end
M.free=free
M.valid=valid
M.save=save
M.load=load
return M
