-- A Basic authorization value is password-equivalent. Never log it or send it
-- through argv. This is optional, device-local storage, not a secure enclave.
local lfs=require("libs/libkoreader-lfs")
local dir="/var/local/koreader-localshelf"
local function private(p,kind,mode)
    local a=lfs.symlinkattributes(p)
    return a and a.uid==0 and a.mode==kind and a.permissions==mode
end
local function ready()
    return private(dir,"directory","rwx------")
end
local function store(file,encode,decode)
    local M={}
    function M.exists()
        return ready() and private(file,"file","rw-------")
    end
    function M.read()
        if not M.exists() then return end
        local f=io.open(file,"rb")
        if not f then return end
        local value=f:read(8193)
        f:close()
        if value and #value<=8192 then return decode(value) end
    end
    function M.save(value)
        value=encode(value)
        if not value or #value>8192 then return false end
        if not lfs.symlinkattributes(dir) then
            os.execute("umask 077; mkdir -m 700 "..dir.." 2>/dev/null")
        end
        if not ready() then return false end
        local p=io.popen("umask 077; mktemp "..dir.."/pending.XXXXXXXX","r")
        if not p then return false end
        local tmp=p:read("*l")
        p:close()
        if not tmp or tmp:sub(1,#dir+1)~=dir.."/" or not private(tmp,"file","rw-------") then return false end
        local f=io.open(tmp,"wb")
        if f then
            local written=f:write(value)
            local closed=f:close()
            if written and closed and os.rename(tmp,file) then return true end
        end
        os.remove(tmp)
        return false
    end
    function M.forget()
        if not lfs.symlinkattributes(dir) then return true end
        if not ready() then return false end
        if not lfs.symlinkattributes(file) then return true end
        return os.remove(file)
    end
    return M
end
local function basic(value)
    if value and value:match("^[A-Za-z0-9+/=]+$") then return value end
end
local login=store(dir.."/"..require("shelfconfig").calibre..".basic",basic,basic)

-- Keep a single Discover key, separate from OPDS and bound to its exact host.
function login.discover(host)
    local function valid(key)
        return key and #key>=24 and #key<=128 and key:match("^[A-Za-z0-9_-]+$")
    end
    return store(dir.."/discover.key",function(key)
        if valid(key) then return host.."\n"..key end
    end,function(value)
        local origin,key=value:match("^([^\n]+)\n([^\n]+)$")
        if origin==host and valid(key) then return key end
    end)
end
return login
