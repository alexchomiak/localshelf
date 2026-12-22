local t=package.loaded
t.shelfcache={forget=function()end,clearRemote=function()end}
local opened,dialog,closed
local noop=function()end
local w,h=600,800
local obj={new=function(self,o) o.key_events={} setmetatable(o,{__index=self}) if o.init then o:init() end return o end,
 extend=function(self,o)return setmetatable(o,{__index=self}) end,getWidth=function()return w end,getHeight=function()return h end,
 getFace=noop,paintTo=noop,free=noop,getSize=function()return {w=65,h=20}end,paintRect=noop,paintBorder=noop,onShowKeyboard=noop,
 close=function(_,widget) if widget~=dialog then closed=true end end,setDirty=noop,nextTick=function(_,fn)fn()end,showReader=function(_,p)opened=p end,show=function(_,d)dialog=d end}
for _,id in ipairs({"ui/uimanager","ui/widget/container/inputcontainer","ui/geometry","ui/gesturerange","ui/widget/textwidget","ui/font","ui/widget/imagewidget","ffi/blitbuffer","apps/reader/readerui","ui/widget/inputdialog"})do t[id]=obj end
t.device={screen=obj}
t["ui/widget/booklist"]={getBookInfo=function(p) return {status=p==2 and "complete" or "reading",percent_finished=0.57} end}
t.readhistory={hist={{file=2,time=500}}}
t["apps/filemanager/filemanagerbookinfo"]={getCoverImage=function(_,_,p) if p~=1 then return obj end end}
local tasks={}
obj.scheduleIn=function(_,delay,fn)tasks[#tasks+1]=fn end
local held
t["ffi/util"]={df=function()return 32000000000,28960000000 end}
t.shelfactions={show=function(_,b)held=b end}
local V=require("shelfview")
local books={}
for i=1,13 do books[i]={title="Title "..i,author="A"..i,path=i,format="epub",time=i} end
local v=V:new{owner={},books=books,more=noop}
local function paint() v:paintTo(obj) end
local function tap(x,y) v:onShelfTap(nil,{pos={x=x,y=y}}) paint() end
paint()
assert(v.storage=="3.04 / 32.00 GB" and v.ges_events.ShelfHold)
v:onShelfHold(nil,{pos={x=1,y=200}})
assert(not held)
v:onShelfHold(nil,{pos={x=92,y=204}})
assert(held==books[2] and not opened)
held=nil
assert(#tasks==1 and not next(v.images))
table.remove(tasks,1)()
assert(v.images[2] and not v.images[13])
paint()
assert(#tasks==1)
assert(v.pages==3 and v.selected[1].path==2 and books[2].badge=="Read" and books[13].badge=="57%")
-- Grid gutters, outer margins, whitespace and casual downward drags stay inert.
for _,point in ipairs({{1,180},{201,244},{90,434},{590,235},{80,37},{290,780},{200,125}}) do
    tap(point[1],point[2])
    assert(not opened and not closed)
end
v:onShelfSwipe(nil,{direction="south"})
v:onBack()
assert(not closed)
tap(555,90) tap(10,335)
assert(not closed and not opened and not v.popup)
v:onShelfSwipe(nil,{direction="west"}) paint() assert(v.page==2)
tap(415,91) tap(350,310) assert(#v.selected==1 and v.page==1)
tap(85,91) assert(#v.selected==13)
tap(555,90) tap(480,200) assert(v.cols==1 and v.per==5)
v:onShelfHold(nil,{pos={x=340,y=172}})
assert(held==v.selected[1])
tap(550,91) tap(480,149) assert(v.cols==3)
tap(460,35) dialog.getInputText=function()return "Title 13" end dialog.buttons[1][2].callback() paint()
assert(#v.selected==1)
tap(400,400) assert(not opened and not closed)
tap(90,202) assert(opened==13 and closed)
closed=false
tap(24,33) assert(closed)
w,h=800,600 v:onScreenResize() paint() assert(v.cols==4)
v:onCloseWidget()
for _,fn in ipairs(tasks) do fn() end
assert(not next(v.images))
print("Passed grid, fallback, progress, recent, paging, filter, list, search, open and rotation")

local account={covers=noop,dropCovers=noop}
local Grid=require("shelfresults")
local picked
w,h=600,800
local rows={}
for i=1,8 do
    rows[i]={kind="EPUB",sizeText="512 KiB",name="Long name "..i,source="Z-Library",seeds="",detail="Author"}
end
rows[1].source="Prowlarr"
v=Grid:new{match={title="Sample"},books=rows,choose=function(b)picked=b end,account=account}
paint()
assert(v.cols==2 and v.pages==2)
tap(510,116)
assert(v.source=="Prowlarr" and #v.selected==1 and v.pages==1)
tap(300,119)
assert(v.source=="Z-Library" and #v.selected==7)
rows[9]=rows[1]
rows[10]=rows[2]
v:update(true)
assert(#v.selected==8 and v.selected[1]==rows[2])
tap(100,116)
assert(v.source=="Both" and #v.selected==10)
tap(300,170)
assert(not picked)
tap(425,165)
assert(picked==rows[2])
v:onShelfSwipe(nil,{direction="west"})
rows[11]=rows[1]
v:update(false,"Unavailable")
paint()
assert(v.page==2)
tap(100,180)
assert(picked==rows[7])
v.waiting,v.step,v.background="Sample",3,function() opened="background" end
paint()
tap(300,665)
assert(opened=="background")
v.torrent,v.step,v.transferStatus=true,2,"downloading"
for _,pct in ipairs({0,47,100}) do v.percent=pct paint() end
w,h=800,600
v:onScreenResize()
paint()
v.waiting=nil
w,h=800,600
v:onScreenResize()
paint()
assert(v.cols==3 and v.per==6)
v=Grid:new{books={{title="First",author="A",uuid="result1",remote=true}},term="First",
    account=account,choose=function(b)picked=b end,exact=function()opened="exact" end}
paint()
tap(100,180)
assert(picked.title=="First")
tap(720,40)
assert(opened=="exact")
print("Passed search grid hit testing, paging, streaming, rotation and progress")
