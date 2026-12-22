local UI=require("ui/uimanager")
local Info=require("ui/widget/infomessage")
local util=require("ffi/util")
local S=require("shelfsync")
local Cache=require("shelfcache")
local Catalog=require("shelfcatalog")
local Login=require("shelflogin")
local A={}
local token,library,job
local showall=false
local errors={
    login="Login rejected by Calibre. Check the username and password.",
    network="Transfer failed. Check Wi-Fi, HTTPS and server availability.",
    redirect="Unsafe or redirected catalog link. No redirect followed.",
    feed="Expected a Calibre OPDS catalog. Check the server and library.",
    space="Not enough free space. The library keeps a 2 GiB reserve.",
    size="File exceeds the size limit.",invalid="Incomplete or invalid book. Nothing was opened.",
    notzip="Calibre returned a response without a ZIP header. Check the selected format.",
    archive="The downloaded archive could not be read completely. Try downloading again.",
    epub="The downloaded EPUB is missing its type marker or container information.",
    validator="The archive reader is unavailable. Check the KOReader installation.",
    exists="This file already exists. Reopen the library to refresh.",
}
local function info(s) UI:show(Info:new{text=s}) end
function A.saved() return Login.exists() end
function A.signed() return token~=nil end
function A.busy() return job~=nil end
local function clean(dir)
    for _,f in ipairs({"feed","status","reply","reply.tmp"}) do os.remove(dir.."/"..f) end
    os.remove(dir)
end
function A.cancel()
    local j=job
    if not j then return end
    job=nil
    util.terminateSubProcess(j.pid)
    clean(j.dir)
    if not j.view.closed then j.view.busy=nil j.view:refresh() end
end
local function workspace()
    local proc=io.popen("mktemp -d /tmp/localshelf.XXXXXXXX","r")
    local dir=proc and proc:read("*l")
    if proc then proc:close() end
    if not dir or not dir:match("^/tmp/localshelf%.%w+$") then return end
    return dir
end
function A.dropCovers(view)
    local c=view.coverJob
    if not c then return end
    view.coverJob=nil
    if c.pid then util.terminateSubProcess(c.pid) end
    for _,b in ipairs(c.list) do
        os.remove(c.dir.."/"..b.uuid..".jpg")
        os.remove(c.dir.."/"..b.uuid..".jpg.part")
        b.picture=nil
    end
    clean(c.dir)
end
local function publicCover(id,file)
    -- No account headers or configurable hosts on the public cover request.
    assert(id:match("^[1-9]%d*$") and #id<=12)
    local cmd="/usr/bin/curl -q -fsL --proto '=https' --proto-redir '=https' --max-redirs 3"
        .." --cacert /mnt/us/koreader/data/ca-bundle.crt --connect-timeout 4 --max-time 10"
        .." --max-filesize 524288 -o "..file.." -- 'https://covers.openlibrary.org/b/id/"..id.."-M.jpg?default=false'"
    local code=os.execute(cmd)
    assert(code==0 or code==true)
    assert((require("libs/libkoreader-lfs").attributes(file,"size") or math.huge)<=524288)
end
function A.covers(view)
    A.dropCovers(view)
    if view.closed or job or view.match then return end
    if not view.results and (not token or not view.all) then return end
    local list={}
    for i=(view.page-1)*view.per+1,math.min(view.page*view.per,#view.selected) do
        local b=view.selected[i]
        if b.remote and (view.results and b.cover_id or b.thumb) then
            if not view.results then
                local ok,file=pcall(Cache.lookup,b)
                b.picture=ok and file or nil
                b.cached=b.picture~=nil
            end
            if not b.picture then list[#list+1]=b end
        end
    end
    if #list==0 then return end
    local dir=workspace()
    if not dir then return end
    -- Request a modest supersample of each visible tile, capped for Kindle RAM.
    local width=math.min(768,math.ceil(1.5*view.w/(view.cols==1 and 5 or view.cols)))
    local height=math.min(1152,math.ceil(1.5*view.h/view.rows))
    local c={dir=dir,list=list}
    view.coverJob=c
    c.pid=util.runInSubProcess(function()
        for _,b in ipairs(list) do
            local file=dir.."/"..b.uuid..".jpg"
            local ok,err
            if view.results then
                ok,err=pcall(publicCover,b.cover_id,file..".part")
            else
                local url=Catalog.thumbnail(b.thumb,width,height)
                ok,err=pcall(Catalog.request,dir,token,url,file..".part",1048576)
            end
            if ok then os.rename(file..".part",file) else
                os.remove(file..".part")
                if err=="login" then break end
            end
        end
    end)
    if not c.pid then return A.dropCovers(view) end
    local function poll()
        if view.coverJob~=c then return end
        local done=util.isSubProcessDone(c.pid)
        if done then c.pid=nil end
        local changed=false
        for _,b in ipairs(list) do
            local file=dir.."/"..b.uuid..".jpg"
            local f=not b.picture and io.open(file,"rb")
            if f then
                if f:read(2)==string.char(255,216) then b.picture=file changed=true end
                f:close()
            end
        end
        if changed then UI:setDirty(view,"ui",view.dimen) end
        if not done then UI:scheduleIn(0.4,poll) end
    end
    UI:scheduleIn(0.4,poll)
end
local function work(view,label,task,success,background,failed)
    if not background and job then return info("A catalog request is already running.") end
    if not background then A.dropCovers(view) end
    local dir=workspace()
    if not dir and failed then return failed() end
    if not dir then return info("Cannot create a temporary workspace.") end
    local j={dir=dir,view=view}
    j.pid=util.runInSubProcess(function()
        local ok,value=pcall(task,dir)
        if not ok and not errors[value] then value="feed" end
        S.save(dir.."/reply",{ok=ok,value=value})
    end)
    if not j.pid then clean(dir) if failed then return failed() end return info("Unable to start catalog worker.") end
    if not background then
        job=j
        view.busy=label
        view:refresh()
    end
    local function poll()
        if not background and job~=j then return end
        if not util.isSubProcessDone(j.pid) then UI:scheduleIn(0.35,poll) return end
        if not background then job=nil end
        local ok,r=pcall(S.load,dir.."/reply")
        clean(dir)
        if view.closed then return end
        if not background then view.busy=nil view:refresh() end
        if failed and (not ok or not r or not r.ok) then return failed() end
        if not ok or not r then return info("Transfer interrupted. Please retry.") end
        if not r.ok then return info(errors[r.value] or errors.feed) end
        success(r.value)
    end
    UI:scheduleIn(0.35,poll)
end
function A.reloadLocal(view)
    view:release()
    view.books=Catalog.merge(S.books(),view.all and library or nil)
    view:recentBooks()
    view:updateStorage()
    view:selectBooks()
    view:refresh()
end
function A.apply(view,all)
    showall=all and library~=nil
    view.all=showall
    view.books=Catalog.merge(S.books(),showall and library or nil)
    view:recentBooks()
    view.filter,view.query="All books",""
    view:refresh(true)
end
function A.logout(view)
    A.cancel()
    token,library=nil,nil
    pcall(Cache.clearRemote)
    if not Login.forget() then info("Could not delete the saved login.") end
    A.apply(view,false)
end
function A.remember()
    if not token then return end
    UI:show(require("ui/widget/confirmbox"):new{
        text="Remember your Calibre login on this Kindle? It will be stored outside USB storage, unencrypted. Anyone with root access, including passwordless SSH, can read it. Use a read-only account.",
        ok_text="Remember me",cancel_text="Session only",
        ok_callback=function()
            if token then
                if Login.save(token) then info("Login saved. Choose All after a restart.")
                else info("Private storage unavailable. Signed in for this session only.") end
            end
        end})
end
local function refresh(view,auth,remember,replace)
    work(view,"Loading catalog…",function(dir)
        return Catalog.scan(function(url) return Catalog.feed(dir,auth,url) end)
    end,function(result)
        if replace then pcall(Cache.clearRemote) end
        token,library=auth,result
        A.apply(view,true)
        if replace and not Login.forget() then info("Could not remove the previous login.") end
        if remember then A.remember()
        elseif #library==0 then info("This catalog contains no books.") end
    end)
end
function A.login(view)
    local dlg,check
    local function submit()
        local f=dlg:getFields()
        if not f[1] or f[1]=="" or f[1]:find("[:%c]") or not f[2] or f[2]=="" then
            return info("Enter your Calibre username and password.")
        end
        local auth=require("mime").b64(f[1]..":"..f[2])
        local remember=check.checked
        UI:close(dlg)
        dlg=nil
        refresh(view,auth,remember,true)
    end
    dlg=require("ui/widget/multiinputdialog"):new{
        title="Sign in to "..require("shelfconfig").calibre,
        fields={{hint="Calibre username"},{hint="Password",text_type="password"}},
        buttons={{{text="Cancel",callback=function() UI:close(dlg) end},
            {text="Sign in",is_enter_default=true,callback=submit}}}}
    check=require("ui/widget/checkbutton"):new{text="Remember me on this Kindle",checked=false,parent=dlg}
    dlg:addWidget(check)
    UI:show(dlg)
    dlg:onShowKeyboard()
end
function A.switch(view,all)
    if all and not token then A.refresh(view) else A.apply(view,all) end
end
function A.refresh(view)
    local auth=token or Login.read()
    if auth then refresh(view,auth) else A.login(view) end
end
-- Keep the last good catalog until the import is visible in a complete OPDS scan.
function A.syncImported(view,grid,book,done,failed)
    local auth=token or Login.read()
    if not auth then
        done()
        return A.login(view)
    end
    local id=type(book.calibre_id)=="string" and book.calibre_id:match("^%d+$")
    local attempts=0
    local function scan()
        if grid.closed or view.closed then return end
        attempts=attempts+1
        work(grid,"Updating library…",function(dir)
            return Catalog.scan(function(url) return Catalog.feed(dir,auth,url) end)
        end,function(result)
            if grid.closed or view.closed then return end
            local found
            if id then
                for _,b in ipairs(result) do
                    if b.url and b.url:match("^/get/[%w_]+/(%d+)")==id then found=b break end
                end
                if not found then
                    if attempts<3 then return UI:scheduleIn(3*attempts,scan) end
                    return failed("Imported into Calibre, but not yet visible in All. Refresh from My Requests.")
                end
            end
            token,library=auth,result
            A.apply(view,true)
            if found then
                for i,b in ipairs(view.selected) do
                    if b.uuid==found.uuid then
                        view:move(math.ceil(i/view.per)-view.page)
                        break
                    end
                end
            end
            done()
        end,true,function()
            if not grid.closed then failed("Calibre has the book. Refresh All to retry the catalog sync.") end
        end)
    end
    scan()
end
function A.download(view,b)
    if not token then return A.login(view) end
    if not b.url then return info("No supported book format is available.") end
    UI:show(require("ui/widget/confirmbox"):new{
        text=b.title.."\n"..b.author.."\n\nDownload "..b.format:upper().." and open?",
        ok_text="Download & open",
        ok_callback=function()
            work(view,"Downloading…",function(dir)
                return Catalog.acquire(b,function(url,file,limit) Catalog.request(dir,token,url,file,limit) end)
            end,function(file) view:open({path=file}) end)
        end})
end
function A.view(owner,more)
    local view
    view=require("shelfview"):new{owner=owner,books=Catalog.merge(S.books(),showall and library or nil),
        all=showall,account=A,more=function() more(view) end}
    local discover=package.loaded.shelfdiscover
    if discover and discover.resume then discover.resume(view) end
    return view
end
A.work=work
return A
