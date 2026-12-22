local t=package.loaded
local dialog,route,opened
local ui={}
t["ui/widget/checkbutton"]=ui
local status="200ok"
local stored,origin
t.shelflogin={discover=function(host)
    return {
        read=function() if origin==host then return stored end end,
        save=function(value) stored,origin=value,host return true end,
        forget=function() stored,origin=nil,nil return true end,
    }
end}
local scheduled={}
function ui:scheduleIn(_,fn) scheduled[#scheduled+1]=fn end
function ui:show(d)dialog=d end
function ui:close()end
function ui:nextTick(fn)fn()end
function ui:new(d)d.addWidget=function(self,w) self.check=w end d.switchItemTable=function(self,title,rows)self.title=title self.item_table=rows end d.getInputText=function()return d.test end d.onShowKeyboard=function()end return d end
for _,name in ipairs({"ui/uimanager","ui/widget/infomessage","ui/widget/inputdialog","ui/widget/menu","ui/widget/confirmbox"})do t[name]=ui end
t.device={screen={getWidth=function()return 600 end}}
t.rapidjson={encode=function(a)
    route=a.cursor and "second" or a.mode or a.id and "request" or "requests"
    return "{}" end,
    decode=function()
        if route=="books" then return {items={{title="Test",author="Author",query="Test Author"}}} end
        if route=="options" then return {cursor="next",more=true,items={{source="Prowlarr",title="Test",size=1048576,seeders=3,id="a"}}} end
        if route=="second" then return {items={{source="Z-Library",title="Test",filename="Test.epub",format="epub",size=0,id="b"}}} end
        if route=="request" then return {id="x",status="queued"} end
        return {items={{id="x",title="Test",status="imported",local_file=1,note=""}}}
    end}
io.popen=function(cmd)
    assert(cmd:find("https://shelf.test/discover/api/",1,true) and not cmd:find("fakefake",1,true))
    return {write=function()end,close=function()end}
end
io.open=function()return {read=function()return status end,close=function()end}end
local saved
G_reader_settings={readSetting=function() return saved end,saveSetting=function(_,_,s) saved=s end}
t.shelfconfig={discover="discover.example.org"}
local D=require("shelfdiscover")
local view={account={busy=function()return false end,work=function(_,_,task,cb)cb(task("/tmp/mock"))end,refresh=function()opened=true end}}
D.open(view)
dialog.test="http://shelf.test/foo"
dialog.buttons[1][2].callback()
assert(not saved)
D.open(view)
dialog.test="shelf.test"
dialog.buttons[1][2].callback()
assert(saved=="shelf.test")
local function enter(remember)
    assert(dialog.text_type=="password" and not dialog.check.checked)
    dialog.check.checked=remember
    dialog.test=string.rep("fake",8)
    dialog.buttons[1][2].callback()
end
local function restart()
    t.shelfdiscover=nil
    D=require("shelfdiscover")
    D.open(view)
end
status="401ok"
enter(true)
assert(not stored and dialog.text:find("rejected"))
status="200ok"
restart()
enter(false)
assert(not stored)
restart()
enter(true)
assert(stored and origin=="shelf.test")
restart()
assert(dialog.item_table[4].text=="Sign out and forget key")
dialog.item_table[4].callback()
assert(not stored)
restart()
enter(true)
restart()
status="401ok"
dialog.item_table[2].callback()
assert(not stored)
status="200ok"
restart()
enter(true)
restart()
dialog.item_table[1].callback()
dialog.test="Sample"
dialog.buttons[1][2].callback()
dialog.item_table[1].callback()
assert(route=="options" and dialog.item_table[1].text:find("Prowlarr"))
table.remove(scheduled,1)()
assert(#dialog.item_table==2 and dialog.item_table[2].text:find("Test.epub"))
dialog.item_table[2].callback()
assert(dialog.ok_text=="Request" and dialog.text:find("Z%-Library"))
dialog.ok_callback()
assert(route=="request" and dialog.text:find("queued"))
assert(not opened)
table.remove(scheduled,1)()
assert(opened)
opened=false
D.open(view)
dialog.item_table[2].callback()
assert(dialog.item_table[1].text:find("[File]",1,true))
dialog.item_table[1].callback()
assert(route=="requests" and opened)
D.open(view)
dialog.item_table[3].callback()
dialog.test="new.test"
dialog.buttons[1][2].callback()
assert(not stored and saved=="new.test" and dialog.text_type=="password")
print("Passed Discover session, search, explicit confirmation and import refresh")
