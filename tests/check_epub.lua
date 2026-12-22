package.loaded["libs/libkoreader-lfs"]={}
package.loaded.rapidjson={}
package.loaded.shelfconfig={calibre="books.example.org"}
local S=require("shelfsync")
local failed=false
for _,name in ipairs({"standard","compressed","reordered","unicode","wrong","missing","truncated","corrupt","html"}) do
    local ok,reason=S.valid(arg[1].."/"..name..".part","epub")
    local expected=name=="standard" or name=="compressed" or name=="reordered" or name=="unicode"
    if ok~=expected then print("Unexpected validation result",name,ok,reason) failed=true end
end
assert(not failed)
print("Passed Kindle EPUB validation")
