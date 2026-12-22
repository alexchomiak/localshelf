local cache,files={},{}
local function attr(p,k)
 if p=="test" or p=="old" then return "directory" end
 if files[p] then return k=="modification" and 1 or "file" end
end
package.loaded["libs/libkoreader-lfs"]={attributes=attr,dir=function(p)
 local l={}
 for name in pairs(files) do if name:sub(1,#p+1)==p.."/" then table.insert(l,name:sub(#p+2)) end end
 local i=0 return function() i=i+1 return l[i] end
end}
package.loaded.rapidjson={encode=function(t) cache[#cache+1]=t return tostring(#cache) end,decode=function(s)return cache[tonumber(s)] end}
io.open=function(p,m)
 if m=="rb" and not files[p] then return end
 return {read=function()return files[p] end,write=function(_,s)files[p]=s return true end,close=function()return true end}
end
os.rename=function(a,b) files[b]=files[a] files[a]=nil return true end
os.remove=function(a) files[a]=nil end
local s=require("shelfsync")
s.root="test" s.existing="old"
files["old/Sample Writer - Test Orchard.epub"]="original"
local calls=0
local function fetch(url,p)
 if url=="/ajax/library-info" then s.save(p,{default_library="L"})
 elseif url:find("/ajax/search") then
 local i=url:find("offset=0") and 1 or 2
 s.save(p,{book_ids={i},total_num=2})
 elseif url:find("/ajax/books") then
 local id=url:sub(-1)
 s.save(p,{[id]={authors={"Sample Writer"},title=id=="1" and "Test Orchard" or "Second",uuid=string.rep(id,36),main_format={epub="/get/epub"},format_metadata={epub={size=21,mtime=1}}}})
 else calls=calls+1 files[p]="payload" end
end
local function batch(valid) return s.batch(fetch,function()return 1e10 end,function()return valid end) end
local msg,done=batch(true)
assert(not done and calls==0 and #s.books()==1)
assert(not pcall(batch,false) and #s.books()==1)
msg,done=batch(true)
assert(done and #s.books()==2 and calls==2)
batch(true) batch(true)
assert(calls==2 and #s.books()==2)
assert(not pcall(s.batch,fetch,function()return 50 end))
assert(files["old/Sample Writer - Test Orchard.epub"]=="original")
print("Passed two pages, duplicate, invalid payload, retry, repeat, storage and original preservation")

local base="test/"..string.rep("2",36)
files[base..".epub"]=nil
files[base..".offloaded"]=true
batch(true) batch(true)
assert(calls==2 and #s.books()==1)
