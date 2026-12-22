local t=package.loaded
local dialog,route,opened
local ui={}
function ui:show(d)dialog=d end
function ui:close()end
function ui:nextTick(fn)fn()end
function ui:new(d)d.getInputText=function()return d.test end d.onShowKeyboard=function()end return d end
for _,name in ipairs({"ui/uimanager","ui/widget/infomessage","ui/widget/inputdialog","ui/widget/menu","ui/widget/confirmbox"})do t[name]=ui end
t.device={screen={getWidth=function()return 600 end}}
t.rapidjson={encode=function(a)route=a.query and "search" or a.id and "request" or "requests" return "{}" end,
    decode=function()return route=="request" and {status="queued"} or {items={{id="x",title="Test",size=1048576,seeders=3,status="imported",note=""}}}end}
io.popen=function(cmd)
    assert(cmd:find("https://shelf.test/discover/api/",1,true) and not cmd:find("fakefake",1,true))
    return {write=function()end,close=function()end}
end
io.open=function()return {read=function()return "200ok" end,close=function()end}end
local saved
G_reader_settings={readSetting=function() return saved end,saveSetting=function(_,_,s) saved=s end}
t.shelfconfig={discover="discover.example.org"}
local D=require("shelfdiscover")
local view={account={work=function(_,_,task,cb)cb(task("/tmp/mock"))end,refresh=function()opened=true end}}
D.open(view)
dialog.test="http://shelf.test/foo"
dialog.buttons[1][2].callback()
assert(not saved)
D.open(view)
dialog.test="shelf.test"
dialog.buttons[1][2].callback()
assert(saved=="shelf.test")
assert(dialog.text_type=="password")
dialog.test=string.rep("fake",8)
dialog.buttons[1][2].callback()
dialog.item_table[1].callback()
dialog.test="Sample"
dialog.buttons[1][2].callback()
dialog.item_table[1].callback()
assert(route=="search" and dialog.ok_text=="Request")
dialog.ok_callback()
assert(route=="request" and dialog.text:find("queued"))
D.open(view)
dialog.item_table[2].callback()
dialog.item_table[1].callback()
assert(route=="requests" and opened)
D.open(view)
dialog.item_table[3].callback()
dialog.test="new.test"
dialog.buttons[1][2].callback()
assert(saved=="new.test" and dialog.text_type=="password")
print("Passed Discover session, search, explicit confirmation and import refresh")
