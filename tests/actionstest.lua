local t=package.loaded
t.shelfcache={forget=function()end,clearRemote=function()end}
local dialog,updated,flushed
local ui={new=function(_,o)return o end,show=function(_,d)dialog=d end,close=function()dialog=nil end}
for _,k in ipairs({"ui/uimanager","ui/widget/buttondialog","ui/widget/infomessage","ui/widget/confirmbox"}) do t[k]=ui end
local id=string.rep("a",36)
local path="managed/"..id..".epub"
local files={[path]="book",[path..".json"]="metadata",[path..".sdr"]="annotations"}
t.shelfsync={root="managed",existing="existing"}
t["libs/libkoreader-lfs"]={attributes=function(p) return files[p] and "file" end}
t["ffi/util"]={realpath=function(p) return p end}
local data={summary={status="complete",note="review"},last_xpointer="page",last_percent=70,last_page=4,
    annotations={"notes"},bookmarks={"one"},percent_finished=1}
local settings={delSetting=function(_,k)data[k]=nil end,saveSetting=function(_,k,v)data[k]=v end,
    readSetting=function(_,k)return data[k] end,flush=function()flushed=true return "dir" end}
t.docsettings={hasSidecarFile=function()return true end}
t["ui/widget/booklist"]={getDocSettings=function()return settings end,resetBookInfoCache=function()end}
local fail=false
os.remove=function(p) assert(p==path) if fail then return nil end files[p]=nil return true end
os.rename=function(a,b) assert(files[a] and not files[b]) files[b]=files[a] files[a]=nil return true end
local actions=require("shelfactions")
local b={title="Sample",path=path}
local view={owner={},account={reloadLocal=function()updated=true end},selectBooks=function()end,refresh=function()end}
local function choose(n)
    actions.show(view,b)
    dialog.buttons[n][1].callback()
end
choose(3)
assert(not dialog and not flushed and files[path])
choose(1)
assert(dialog.ok_text=="Clear progress" and not flushed)
dialog.ok_callback()
assert(flushed and not data.last_xpointer and not data.last_percent and not data.last_page and data.percent_finished==0)
assert(data.annotations[1]=="notes" and data.bookmarks[1]=="one" and data.summary.note=="review")
choose(2)
assert(dialog.ok_text=="Offload" and files[path])
view.owner.document={file=path}
dialog.ok_callback()
assert(files[path] and not updated)
view.owner.document=nil
fail=true
choose(2)
dialog.ok_callback()
assert(files[path] and files[path..".json"] and not updated)
fail=false
choose(2)
dialog.ok_callback()
assert(updated and not files[path] and files[path..".sdr"] and files["managed/"..id..".offloaded"])
actions.show(view,{path="managed/../other.epub"})
assert(not dialog.buttons)
print("Passed confirmations, progress reset, annotation preservation, open book guard and offloading")
