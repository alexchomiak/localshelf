local t=package.loaded
local dialog,route,opened,query,release,retry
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
local foreground,delay
local scheduled={}
function ui:scheduleIn(seconds,fn) delay=seconds scheduled[#scheduled+1]=fn end
function ui:show(d)dialog=d end
function ui:close(widget)widget.closed=true end
t.shelfresults={new=function(_,o)
    o.refresh=function()end
    o.update=function(self,more)self.moreResults=more end
    return o
end}
local phase,percent,torrent="imported",nil,false
function ui:nextTick(fn)fn()end
function ui:new(d)d.addWidget=function(self,w) self.check=w end d.switchItemTable=function(self,title,rows)self.title=title self.item_table=rows end d.getInputText=function()return d.test end d.onShowKeyboard=function()end return d end
for _,name in ipairs({"ui/uimanager","ui/widget/infomessage","ui/widget/inputdialog","ui/widget/menu","ui/widget/confirmbox"})do t[name]=ui end
t.device={screen={getWidth=function()return 600 end}}
t.rapidjson={encode=function(a)
    foreground=a.foreground
    release,retry=a.id,a.retry_id
    query=a.query
    route=a.cursor and "second" or a.mode or a.id and "request" or "requests"
    return "{}" end,
    decode=function()
        if route=="books" then
            local items={{title="Search exact words",query=query}}
            if query~="Sample" then
                table.insert(items,1,{title="Test",author="Author",query="Test Author",cover_id="45"})
                table.insert(items,2,{title="The Multiplier Mindset",query="The Multiplier Mindset Author",cover_id="46"})
            end
            return {items=items}
        end
        if route=="options" then return {cursor="next",more=true,items={{source="Prowlarr",title="Test [PDF]",size=1048576,seeders=3,id="a"}}} end
        if route=="second" then return {items={{source="Z-Library",title="Test",filename="Test.epub",format="epub",size=0,id="b"}}} end
        if release=="a" and not retry then
            return {id="prev",status="review",retry_available=true,note="Transfer missing"}
        end
        if route=="request" then return {id="x",status="queued"} end
        return {items={{id="x",title="Test",status=phase,progress=percent,local_file=torrent and 0 or 1,note=""}}}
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
local view={refresh=function()end,account={syncImported=function(_,grid,_,done)
    assert(grid.step==4 and not grid.closed)
    opened=true
    done()
end,busy=function()return false end,work=function(_,_,task,cb)cb(task("/tmp/mock"))end,refresh=function()opened=true end}}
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
assert(dialog.title:find("Add Book"))
assert(D.settings(view)[3].text=="Sign out and forget key")
D.settings(view)[3].callback()
assert(not stored)
restart()
enter(true)
restart()
status="401ok"
D.settings(view)[1].callback()
assert(not stored)
status="200ok"
restart()
enter(true)
local function request(index)
    D.open(view)
    assert(dialog.title:find("Add Book"))
    dialog.test="The Multiplier Mindset"
    dialog.buttons[1][2].callback()
    assert(route=="books" and query=="The Multiplier Mindset")
    local titles=dialog
    assert(#titles.books==2 and titles.books[1].cover_id=="45" and titles.books[1].remote)
    if index then titles.choose(titles.books[index]) else titles.exact() end
    assert(query==(index==1 and "Test Author" or "The Multiplier Mindset"))
    local grid=dialog
    assert(route=="options" and grid.books[1].source=="Prowlarr")
    assert(grid.books[1].kind=="PDF" and grid.books[1].sizeText=="1.0 MiB")
    table.remove(scheduled,1)()
    assert(#grid.books==2 and grid.books[2].kind=="EPUB" and grid.books[2].sizeText=="Size unknown")
    grid.choose(grid.books[2])
    assert(dialog.ok_text=="Request" and dialog.text:find("Z%-Library") and dialog.text:find("Test.epub"))
    dialog.ok_callback()
    assert(route=="request" and grid.step==1 and not grid.closed)
    return grid,titles
end
local grid,titles=request(1)
for i,state in ipairs({"downloading","importing","imported"}) do
    phase=state
    assert(not opened)
    table.remove(scheduled,1)()
    assert(grid.step==i+1)
end
assert(opened and grid.closed and titles.closed)
opened=false
grid,titles=request(2)
grid.background()
assert(grid.closed and titles.closed)
table.remove(scheduled,1)()
table.remove(scheduled,1)()
assert(opened)
opened=false
grid,titles=request()
phase="review"
table.remove(scheduled,1)()
assert(not opened and grid.closed and dialog.text:find("review"))
phase="imported"
D.settings(view)[1].callback()
assert(dialog.item_table[1].text:find("[File]",1,true))
dialog.item_table[1].callback()
assert(route=="requests" and opened)
D.open(view)
dialog.test="Sample"
dialog.buttons[1][2].callback()
assert(route=="options" and query=="Sample")
local results=dialog
table.remove(scheduled,1)()
results.choose(results.books[1])
dialog.ok_callback()
assert(dialog.ok_text=="Retry missing transfer" and dialog.text:find("Transfer missing") and not results.closed)
dialog.ok_callback()
assert(release=="a" and retry=="prev" and results.torrent and not results.closed)
assert(results.transferStatus=="queued")
opened=false
torrent=true
local function poll(state,value)
    phase,percent=state,value
    table.remove(scheduled,1)()
end
poll("submitting")
assert(results.step==1 and results.transferStatus=="submitting")
poll("queued")
assert(results.step==1 and results.transferStatus=="queued")
poll("downloading",0)
assert(results.step==2 and results.percent==0)
poll("downloading",47)
assert(results.percent==47 and not opened and foreground and delay==5)
results.background()
assert(results.closed)
table.remove(scheduled,1)()
D.settings(view)[1].callback()
dialog.item_table[1].callback()
results=dialog
assert(results.torrent and results.percent==47)
table.remove(scheduled,1)()
poll("downloading",83)
assert(results.percent==83)
poll("importing",100)
assert(results.step==3 and not results.percent)
poll("imported",100)
assert(results.closed and opened)
D.settings(view)[2].callback()
dialog.test="new.test"
dialog.buttons[1][2].callback()
assert(not stored and saved=="new.test" and dialog.text_type=="password")
print("Passed Add Book, streaming, retry, torrent progress, five-second polling, resume, import and sign-out")
