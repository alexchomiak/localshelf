-- Persistent, bounded JPEG thumbnails. Only a visible page is decoded in RAM.
local lfs=require("libs/libkoreader-lfs")
local util=require("ffi/util")
local hash=require("ffi/sha2").sha256
local root=require("datastorage"):getDataDir().."/cache/localshelf"
local setting="localshelf_cache_all"
local limit=512*1024*1024
local index,used
local M={}
function M.enabled()
    return G_reader_settings:readSetting(setting)==true
end
local function key(b)
    if b.remote then
        if not b.thumb or not M.enabled() then return end
        return "r"..hash(table.concat({require("shelfconfig").calibre,b.uuid,b.thumb,b.stamp or ""},"\0"))
    end
    if not b.path then return end
    local attr=lfs.attributes(b.path)
    if not attr then return end
    return "l"..hash(table.concat({b.path,attr.modification,attr.size},"\0"))
end
local function path(id) return root.."/"..id..".jpg" end
local function scan()
    if index then return end
    if not lfs.attributes(root) and not lfs.mkdir(root) then return end
    local files,total={},0
    for name in lfs.dir(root) do
        local id=name:match("^([lr]%x+)%.jpg$")
        if id then
            local a=lfs.attributes(path(id))
            if a and a.mode=="file" then
                files[id]={size=a.size,time=a.modification}
                total=total+a.size
            end
        end
    end
    index,used=files,total
end
local function remove(id)
    if id and os.remove(path(id)) and index and index[id] then
        used=used-index[id].size
        index[id]=nil
    end
end
function M.forget(b) remove(key(b)) end
function M.setEnabled(enabled)
    G_reader_settings:saveSetting(setting,enabled)
    if not enabled then M.clearRemote() end
end
function M.clearRemote()
    if not lfs.attributes(root) then return end
    scan()
    for id in pairs(index or {}) do
        if id:sub(1,1)=="r" then remove(id) end
    end
end
function M.lookup(b)
    local id=key(b)
    if not id then return end
    local size=lfs.attributes(path(id),"size")
    if size and size>0 and size<=1048576 then return path(id) end
end
function M.store(b,cover)
    local id=key(b)
    if not id then return end
    local _,free=util.df("/mnt/us")
    if not free or free<2148532224 then return end
    scan()
    if not index or index[id] then return end
    local w,h=cover:getWidth(),cover:getHeight()
    local ratio=math.min(1,600/w,900/h)
    local small=require("ui/renderimage"):scaleBlitBuffer(cover,math.max(1,w*ratio),math.max(1,h*ratio),false)
    local tmp=root.."/pending.jpg"
    os.remove(tmp)
    local ok=small:writeToFile(tmp,"jpg",88)
    if small~=cover then small:free() end
    local size=lfs.attributes(tmp,"size")
    if not ok or not size or size<1 or size>1048576 then os.remove(tmp) return end
    while used+size>limit do
        local oldest
        for k,v in pairs(index) do
            if not oldest or v.time<index[oldest].time then oldest=k end
        end
        remove(oldest)
        if index[oldest] then os.remove(tmp) return end
    end
    if os.rename(tmp,path(id)) then
        index[id]={size=size,time=os.time()}
        used=used+size
    end
end
return M
