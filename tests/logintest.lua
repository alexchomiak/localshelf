-- In-memory filesystem, no device secrets or host filesystem access.
local dir="/var/local/koreader-localshelf"
local files={}
local mode="rw-------"
package.loaded["libs/libkoreader-lfs"]={symlinkattributes=function(p)
    if p==dir then return {uid=0,mode="directory",permissions="rwx------"} end
    if files[p] then return {uid=0,mode="file",permissions=mode} end
end}
package.loaded.shelfconfig={calibre="books.test"}
local login=require("shelflogin")
io.popen=function(cmd)
    assert(cmd:find("umask 077; mktemp",1,true))
    local tmp=dir.."/pending.fixture"
    files[tmp]=""
    return {read=function()return tmp end,close=function()end}
end
io.open=function(p)
    return {write=function(_,s)files[p]=s return true end,
        read=function()return files[p] end,close=function()return true end}
end
os.rename=function(a,b) files[b],files[a]=files[a],nil return true end
os.remove=function(a)files[a]=nil return true end
local key=string.rep("sample",5)
local client=login.discover("shelf.test")
assert(login.save("dGVzdA=="))
assert(not client.save("invalid"))
assert(client.save(key))
assert(login.discover("shelf.test").read()==key)
assert(not login.discover("other.test").read())
mode="rw-r--r--"
assert(not client.read())
mode="rw-------"
assert(client.forget() and not client.read())
assert(login.read()=="dGVzdA==")
print("Passed private key storage, host isolation, permissions and independent OPDS login")
