local t=package.loaded
t.shelfcache={forget=function()end,clearRemote=function()end}
local opened,dialog,closed
local noop=function()end
local w,h=600,800
local obj={new=function(self,o) o.key_events={} setmetatable(o,{__index=self}) if o.init then o:init() end return o end,
 extend=function(self,o)return setmetatable(o,{__index=self}) end,getWidth=function()return w end,getHeight=function()return h end,
 getFace=noop,paintTo=noop,free=noop,getSize=function()return {w=65,h=20}end,paintRect=noop,paintBorder=noop,onShowKeyboard=noop,
 close=function()closed=true end,setDirty=noop,nextTick=function(_,fn)fn()end,showReader=function(_,p)opened=p end,show=function(_,d)dialog=d end}
for _,id in ipairs({"ui/uimanager","ui/widget/container/inputcontainer","ui/geometry","ui/gesturerange","ui/widget/textwidget","ui/font","ui/widget/imagewidget","ffi/blitbuffer","apps/reader/readerui","ui/widget/inputdialog"})do t[id]=obj end
t.device={screen=obj}
t["ui/widget/booklist"]={getBookInfo=function(p) return {status=p==2 and "complete" or "reading",percent_finished=0.57} end}
t.readhistory={hist={{file=2,time=500}}}
t["apps/filemanager/filemanagerbookinfo"]={getCoverImage=function(_,_,p) if p~=1 then return obj end end}

local cred=false
obj.getFields=function()return {"dummy","dummy"}end
obj.runInSubProcess=function(fn)fn()return 1 end
obj.isSubProcessDone=function()return true end
obj.scheduleIn=function(_,n,fn)fn()end
local saved
t.shelflogin={exists=function()return saved~=nil end,read=function()return saved end,save=function(s)saved=s return true end,forget=function()saved=nil return true end}
t["ui/widget/checkbutton"]=obj
obj.addWidget=function(self,c)self.check=c end
t["ui/widget/infomessage"]=obj
t["ui/widget/confirmbox"]=obj
t["ui/widget/multiinputdialog"]=obj
t["ffi/util"]=obj
t.mime={b64=function()return "fake" end}
local result
t.shelfsync={save=function(_,r)result=r end,load=function()return result end,books=function()return {{title="Owned",author="A",path=1,format="epub"}}end}
io.popen=function()return {read=function()return "/tmp/localshelf.sample"end,close=noop} end
os.remove=noop
t.shelfcatalog={scan=function()if not cred then error("login",0) end return {{remote=true,title="Remote",author="B",uuid="r",format="epub",url="/get/epub/12"}}end,merge=function(b,r)if r then b[2]=r[1] end return b end,acquire=function()return "success.epub" end}
local A=require("shelfaccount")
local v=A.view({},noop)
local function tap(x,y) v:paintTo(obj) v:onShelfTap(nil,{pos={x=x,y=y}}) end
tap(38,90) assert(dialog.fields[2].text_type=="password")
dialog.buttons[1][2].callback()
assert(not A.signed() and #v.selected==1 and dialog.text:match("Login rejected"))
cred=true
tap(38,90) assert(not dialog.check.checked) dialog.check.checked=true dialog.buttons[1][2].callback()
assert(not saved and dialog.ok_text=="Remember me")
dialog.ok_callback()
assert(saved=="fake")
package.loaded.shelfaccount=nil
A=require("shelfaccount")
v=A.view({},noop)
assert(not A.signed() and A.saved() and #v.selected==1)
tap(38,90)
assert(A.signed() and #v.selected==2)
tap(122,90) assert(#v.selected==1)
tap(38,90) assert(#v.selected==2)
tap(260,266) assert(dialog.ok_text=="Download & open")
dialog.ok_callback()
assert(opened=="success.epub")
local scans,finished=0,false
t.shelfcatalog.scan=function()
    scans=scans+1
    return {{uuid="r",title="Remote",author="B",remote=true,format="epub",url=scans<2 and "/get/epub/120" or "/get/epub/12/library"}}
end
A.syncImported(v,{}, {calibre_id="12"},function()finished=true end,error)
assert(scans==2 and finished and v.all)
A.logout(v)
assert(not A.signed() and not saved and #v.selected==1)
print("Passed masked login, failed login, All / Downloaded, confirmation, automatic open and sign-out")
