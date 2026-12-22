local t=package.loaded
local pending,shown,scans,failed=nil,nil,0,false
local ui={}
function ui:show(w)shown=w end
function ui:close(w)assert(w==shown) shown=nil end
function ui:tickAfterNext(fn)pending=fn end
t["ui/uimanager"]=ui
t["ui/widget/infomessage"]={new=function(_,opt)return opt end}
t["ui/widget/container/widgetcontainer"]={extend=function(_,p)return p end}
for _,m in ipairs({"ui/widget/menu","device","ffi/util","ui/network/manager","shelfcore","shelfsync","libs/libkoreader-lfs"})do t[m]={}end
t.shelfaccount={view=function()
    assert(shown.text=="Loading library…")
    scans=scans+1
    if failed then error("simulated error") end
    return {shelf=true}
end}
local P=dofile("main.lua")
P:shelf()
P:shelf()
assert(shown.text=="Loading library…" and scans==0)
pending()
assert(shown.shelf and scans==1 and not P.opening)
failed=true
P:shelf()
pending()
assert(not P.opening and shown.text:find("could not open"))
print("Passed loading before scan, duplicate taps and recovery")
