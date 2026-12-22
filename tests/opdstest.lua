local t=package.loaded
local files={}
local function attr(k) return files[k] end
t["libs/libkoreader-lfs"]={attributes=attr,mkdir=function(k)files[k]=true return true end}
local S={root="fake",free=function()return 3000000000 end,valid=function(k) return files[k]=="complete" end,save=function(k,v)files[k]=v end}
t.shelfsync=S
local C=require("shelfcatalog")
os.remove=function(k)files[k]=nil end
os.rename=function(x,y)files[y]=files[x] files[x]=nil return true end
for _,p in ipairs({"http://books.example.org/get/epub/2","https://books.example.org.bad/get/epub/2","//bad/get/epub/2","/get/../other","/opds/ab\ncd"}) do assert(not C.path(p)) end
local function entry(i)
    return {title="Title "..i,id="urn:uuid:"..string.rep(tostring(i),36),author={name="Writer"},link={
        {href="/get/pdf/"..i,rel="http://opds-spec.org/acquisition"},
        {href="https://books.example.org/get/epub/"..i,rel="http://opds-spec.org/acquisition"}}}
end
local start="/opds/navcatalog/4f6e6577657374"
local pages={["/opds"]={entry={{link={{href=start}}}}},[start]={entry={entry(1),entry(2)},link={{rel="next",href=start.."?offset=2"}}},[start.."?offset=2"]={entry={entry(2),entry(3)}}}
local function fetch(k)return pages[k]end
local books=C.scan(fetch)
assert(#books==3 and books[2].format=="epub" and books[3].url=="/get/epub/3")
local all=C.merge({{title="Title 1",author="Writer",path="old"},{uuid=books[2].uuid}},books)
assert(#all==3 and all[3].remote and all[1].path=="old")
pages[start].link[1].href=start
assert(not pcall(C.scan,fetch))
local function partial(_,k)files[k]="partial" end
assert(not pcall(C.acquire,books[3],partial))
files["fake/"..books[3].uuid..".offloaded"]=true
local dst=C.acquire(books[3],function(_,k)files[k]="complete" end)
assert(not files["fake/"..books[3].uuid..".offloaded"])
assert(files[dst]=="complete" and files[dst..".json"].title=="Title 3")
assert(not pcall(C.acquire,books[3],partial))
print("Passed origin, pagination, dedup, merge, loop, partial, retry and no overwrite")

assert(C.thumbnail("/get/thumb/4/lib",540,820)=="/get/thumb/4/lib?sz=540x820")
assert(C.thumbnail("/get/thumb/4?library_id=books&sz=60x80&fill=1&v=3",540,820)=="/get/thumb/4?library_id=books&v=3&sz=540x820")
print("Passed high-resolution thumbnail URL tests")
